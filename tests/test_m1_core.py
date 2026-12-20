import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.agent import AgentRunResult, execute_agent, run_agent, trim_history_safely
from app.database import (
    append_message,
    create_session,
    delete_session,
    get_connection,
    get_session,
    get_session_messages,
    initialize_database,
    list_sessions,
    open_connection,
    run_migrations,
    update_session_title,
)
from app.import_trades import import_csv
from app.tools import (
    ConfirmationRequiredError,
    ToolRegistry,
    ToolSpec,
    calculate_win_rate,
    create_default_registry,
    get_trade_statistics,
)


class TestWinRateTool(unittest.TestCase):
    def test_valid_win_rate(self):
        self.assertEqual(
            calculate_win_rate(12, 20),
            {"wins": 12, "total": 20, "win_rate": 60.0},
        )
        self.assertEqual(
            calculate_win_rate(0, 5),
            {"wins": 0, "total": 5, "win_rate": 0.0},
        )
        self.assertEqual(
            calculate_win_rate(7, 7),
            {"wins": 7, "total": 7, "win_rate": 100.0},
        )

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            calculate_win_rate(True, 10)
        with self.assertRaises(ValueError):
            calculate_win_rate(5, False)
        with self.assertRaises(ValueError):
            calculate_win_rate(5.0, 10)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            calculate_win_rate(0, 0)
        with self.assertRaises(ValueError):
            calculate_win_rate(15, 10)
        with self.assertRaises(ValueError):
            calculate_win_rate(-1, 10)


class TestDatabaseAndMigration(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test.db"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_idempotent_migrations(self):
        applied_first = run_migrations(self.db_path)
        self.assertEqual(applied_first, [1, 2, 3, 4, 5, 6, 7, 8])

        applied_second = run_migrations(self.db_path)
        self.assertEqual(applied_second, [])

        with open_connection(self.db_path) as conn:
            tables = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
        self.assertTrue(
            {
                "trades",
                "trade_import_keys",
                "schema_migrations",
                "chat_sessions",
                "chat_messages",
            }.issubset(tables)
        )

    def test_non_destructive_migration_preserves_existing_trades(self):
        # Simulate legacy v0.3.1 database without schema_migrations
        conn = sqlite3.connect(self.db_path)
        conn.execute("""
            CREATE TABLE trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL CHECK (side IN ('LONG', 'SHORT')),
                entry_time TEXT NOT NULL,
                exit_time TEXT NOT NULL,
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                entry_price REAL NOT NULL,
                exit_price REAL NOT NULL,
                net_pnl REAL NOT NULL,
                notes TEXT DEFAULT ''
            )
        """)
        conn.execute("""
            INSERT INTO trades (
                symbol, side, entry_time, exit_time,
                quantity, entry_price, exit_price, net_pnl, notes
            ) VALUES (
                'MNQ', 'LONG', '2026-11-20 21:30:00',
                '2026-11-20 21:45:00', 2, 25000, 25025, 95, 'legacy'
            )
        """)
        conn.execute("""
            CREATE TABLE trade_import_keys (
                fingerprint TEXT PRIMARY KEY,
                trade_id INTEGER NOT NULL UNIQUE,
                FOREIGN KEY (trade_id) REFERENCES trades(id)
            )
        """)
        conn.execute("""
            INSERT INTO trade_import_keys (fingerprint, trade_id)
            VALUES ('abc123', 1)
        """)
        conn.commit()
        conn.close()

        applied = run_migrations(self.db_path)
        self.assertEqual(applied, [1, 2, 3, 4, 5, 6, 7, 8])

        with open_connection(self.db_path) as verify_conn:
            rows = verify_conn.execute("SELECT * FROM trades").fetchall()
            fk_rows = verify_conn.execute(
                "PRAGMA foreign_key_list('trade_import_keys')"
            ).fetchall()
            key_rows = verify_conn.execute(
                "SELECT * FROM trade_import_keys"
            ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["symbol"], "MNQ")
        self.assertEqual(rows[0]["net_pnl"], 95.0)
        self.assertEqual(len(key_rows), 1)
        self.assertEqual(fk_rows[0]["on_delete"].upper(), "CASCADE")

        # Verify ON DELETE CASCADE actually works after migration
        with open_connection(self.db_path) as del_conn:
            del_conn.execute("DELETE FROM trades WHERE id = 1")
            remaining_keys = del_conn.execute(
                "SELECT * FROM trade_import_keys"
            ).fetchall()
        self.assertEqual(len(remaining_keys), 0)

    def test_chat_session_and_message_persistence_with_cascade(self):
        session = create_session("測試對話", db_path=self.db_path)
        sid = session["id"]

        self.assertIsNotNone(get_session(sid, db_path=self.db_path))
        self.assertEqual(len(list_sessions(db_path=self.db_path)), 1)

        self.assertTrue(
            update_session_title(sid, "更新標題", db_path=self.db_path)
        )
        self.assertEqual(
            get_session(sid, db_path=self.db_path)["title"],
            "更新標題",
        )

        append_message(sid, "user", "你好", db_path=self.db_path)
        append_message(
            sid,
            "assistant",
            "您好！",
            trace=[{"step": 1, "tool_calls": [], "assistant_content": "您好！"}],
            db_path=self.db_path,
        )
        append_message(sid, "user", "第二題", db_path=self.db_path)

        all_msgs = get_session_messages(sid, db_path=self.db_path)
        self.assertEqual(len(all_msgs), 3)
        self.assertEqual([m["content"] for m in all_msgs], ["你好", "您好！", "第二題"])
        self.assertEqual(all_msgs[1]["trace"][0]["step"], 1)

        limited = get_session_messages(sid, limit=2, db_path=self.db_path)
        self.assertEqual([m["content"] for m in limited], ["您好！", "第二題"])

        self.assertTrue(delete_session(sid, db_path=self.db_path))
        self.assertIsNone(get_session(sid, db_path=self.db_path))
        self.assertEqual(get_session_messages(sid, db_path=self.db_path), [])


class TestTradeStatistics(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "trades.db"
        self.env_patch = patch.dict(
            os.environ,
            {"TRADELAB_DB_PATH": str(self.db_path)},
        )
        self.env_patch.start()

    def tearDown(self):
        self.env_patch.stop()
        self.temp_dir.cleanup()

    def test_statistics_with_imported_experiment_csv(self):
        csv_path = Path(__file__).resolve().parent.parent / "data" / "experiment_trades.csv"
        import_result = import_csv(csv_path)
        self.assertEqual(import_result["inserted"], 8)

        all_stats = get_trade_statistics()
        self.assertTrue(all_stats["has_data"])
        self.assertEqual(all_stats["total"], 8)
        self.assertEqual(all_stats["net_pnl"], 283.0)
        self.assertEqual(all_stats["win_rate"], 62.5)

        mnq_stats = get_trade_statistics(symbol="mnq")
        self.assertEqual(mnq_stats["symbol"], "MNQ")
        self.assertEqual(mnq_stats["total"], 4)
        self.assertEqual(mnq_stats["net_pnl"], 195.0)
        self.assertEqual(mnq_stats["win_rate"], 75.0)

        date_stats = get_trade_statistics(date="2026-11-21")
        self.assertEqual(date_stats["total"], 3)
        self.assertEqual(date_stats["net_pnl"], 50.0)
        self.assertEqual(date_stats["win_rate"], 33.33)

        combo_stats = get_trade_statistics(symbol="MNQ", date="2026-11-21")
        self.assertEqual(combo_stats["total"], 2)
        self.assertEqual(combo_stats["net_pnl"], 70.0)
        self.assertEqual(combo_stats["win_rate"], 50.0)

        empty_stats = get_trade_statistics(symbol="ES")
        self.assertFalse(empty_stats["has_data"])
        self.assertEqual(empty_stats["total"], 0)
        self.assertIsNone(empty_stats["win_rate"])

    def test_empty_table_and_missing_db_errors(self):
        initialize_database(self.db_path, quiet=True)
        empty = get_trade_statistics()
        self.assertFalse(empty["has_data"])
        self.assertEqual(empty["total"], 0)

        with self.assertRaises(ValueError):
            get_trade_statistics(symbol="   ")
        with self.assertRaises(ValueError):
            get_trade_statistics(date="2026/11/21")

        self.db_path.unlink()
        with self.assertRaises(ValueError):
            get_trade_statistics()


class TestToolRegistryAndAgent(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "agent.db"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_registry_dispatch_and_confirmation_guardrail(self):
        registry = create_default_registry()
        self.assertTrue(
            {"calculate_win_rate", "get_trade_statistics"}.issubset(
                set(registry.list_names())
            )
        )
        self.assertEqual(
            registry.execute("calculate_win_rate", {"wins": 3, "total": 5}),
            {"wins": 3, "total": 5, "win_rate": 60.0},
        )

        with self.assertRaises(ValueError):
            registry.execute("non_existent_tool", {})
        with self.assertRaises(ValueError):
            registry.execute("calculate_win_rate", {"wins": 3})
        with self.assertRaises(ValueError):
            registry.execute(
                "calculate_win_rate",
                {"wins": 3, "total": 5, "extra": 1},
            )

        # Mutating tool requires explicit backend confirmation
        write_calls = []
        registry.register(
            ToolSpec(
                name="write_journal",
                description="Write journal entry",
                parameters={
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                },
                handler=lambda text: write_calls.append(text) or {"saved": True},
                requires_confirmation=True,
            )
        )

        with self.assertRaises(ConfirmationRequiredError):
            registry.execute("write_journal", {"text": "過度交易"}, confirmed=False)
        with self.assertRaises(ConfirmationRequiredError):
            registry.execute(
                "write_journal",
                {"text": "過度交易", "confirmed": True},
                confirmed=False,
            )
        self.assertEqual(write_calls, [])

        result = registry.execute(
            "write_journal",
            {"text": "過度交易"},
            confirmed=True,
        )
        self.assertEqual(result, {"saved": True})
        self.assertEqual(write_calls, ["過度交易"])

    def test_execute_agent_tool_call_and_error_observation(self):
        responses = [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "function": {
                                "name": "calculate_win_rate",
                                "arguments": json.dumps({"wins": 12, "total": 20}),
                            }
                        },
                        {
                            "function": {
                                "name": "unknown_tool",
                                "arguments": {},
                            }
                        },
                    ],
                }
            },
            {
                "message": {
                    "role": "assistant",
                    "content": "勝率為 60%。",
                }
            },
        ]
        call_index = 0

        def mock_chat(messages, tools):
            nonlocal call_index
            resp = responses[call_index]
            call_index += 1
            return resp

        result = execute_agent(
            "我交易了20筆，其中12筆獲利，請計算勝率。",
            chat_fn=mock_chat,
        )
        self.assertIsInstance(result, AgentRunResult)
        self.assertEqual(result.answer, "勝率為 60%。")
        self.assertEqual(result.llm_calls, 2)
        self.assertEqual(result.tool_calls, ["calculate_win_rate", "unknown_tool"])
        self.assertEqual(
            result.steps[0].tool_calls[0].observation,
            {"wins": 12, "total": 20, "win_rate": 60.0},
        )
        self.assertIn("error", result.steps[0].tool_calls[1].observation)

    def test_execute_agent_max_steps_limit(self):
        def infinite_tool_chat(messages, tools):
            return {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "function": {
                                "name": "calculate_win_rate",
                                "arguments": {"wins": 1, "total": 2},
                            }
                        }
                    ],
                }
            }

        with self.assertRaises(RuntimeError):
            execute_agent("test", chat_fn=infinite_tool_chat, max_steps=3)

    def test_multi_turn_history_and_sqlite_session_persistence(self):
        session = create_session("多輪測試", db_path=self.db_path)
        sid = session["id"]
        seen_histories = []

        def mock_chat(messages, tools):
            seen_histories.append([m["role"] for m in messages])
            last_user = [m["content"] for m in messages if m["role"] == "user"][-1]
            return {
                "message": {
                    "role": "assistant",
                    "content": f"收到：{last_user}",
                }
            }

        r1 = execute_agent(
            "第一句話",
            session_id=sid,
            db_path=self.db_path,
            chat_fn=mock_chat,
        )
        self.assertEqual(r1.answer, "收到：第一句話")

        r2 = execute_agent(
            "第二句話",
            session_id=sid,
            db_path=self.db_path,
            chat_fn=mock_chat,
        )
        self.assertEqual(r2.answer, "收到：第二句話")
        self.assertEqual(seen_histories[0], ["system", "user"])
        self.assertEqual(
            seen_histories[1],
            ["system", "user", "assistant", "user"],
        )

        persisted = get_session_messages(sid, db_path=self.db_path)
        self.assertEqual(len(persisted), 4)

    def test_run_agent_backward_compatible_wrapper(self):
        def mock_chat(messages, tools):
            return {"message": {"role": "assistant", "content": "OK"}}

        answer = run_agent("測試", verbose=False, chat_fn=mock_chat)
        self.assertEqual(answer, "OK")

    def test_history_trim_never_orphans_tool_messages(self):
        history = [
            {"role": "user", "content": "Q1"},
            {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "t"}}]},
            {"role": "tool", "tool_name": "t", "content": "{}"},
            {"role": "assistant", "content": "A1"},
            {"role": "user", "content": "Q2"},
            {"role": "assistant", "content": "A2"},
        ]
        # Limit=4 would land on index 2 ('tool'); safe trim must advance to index 4 ('user')
        trimmed = trim_history_safely(history, limit=4)
        self.assertEqual(
            [m["role"] for m in trimmed],
            ["user", "assistant"],
        )
        self.assertEqual(trimmed[0]["content"], "Q2")


if __name__ == "__main__":
    unittest.main()
