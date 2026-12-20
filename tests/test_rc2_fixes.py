import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.agent import execute_agent
from app.database import create_session, initialize_database
from app.router import route_intent
from app.services.backtest_engine import run_fvg_backtest
from app.services.monitor_service import create_alert_rule
from app.services.ohlcv_service import import_ohlcv_csv
from app.services.trade_service import import_csv_content
from app.tools import create_default_registry
from app.tools.journal_tools import prepare_trade_journal
from app.tools.market_tools import run_fvg_research as tool_run_fvg_research
from app.tools.strategy_tools import prepare_strategy_note
from app.web.app import create_app


class TestRC2Fixes(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "rc2_test.db"
        initialize_database(self.db_path, quiet=True)
        self.orig_db = os.environ.get("TRADELAB_DB_PATH")
        self.orig_auto = os.environ.get("TRADELAB_AUTO_START_MONITOR")
        os.environ["TRADELAB_DB_PATH"] = str(self.db_path)
        os.environ["TRADELAB_AUTO_START_MONITOR"] = "false"

    def tearDown(self):
        if self.orig_db is None:
            os.environ.pop("TRADELAB_DB_PATH", None)
        else:
            os.environ["TRADELAB_DB_PATH"] = self.orig_db
        if self.orig_auto is None:
            os.environ.pop("TRADELAB_AUTO_START_MONITOR", None)
        else:
            os.environ["TRADELAB_AUTO_START_MONITOR"] = self.orig_auto
        self.temp_dir.cleanup()

    def test_a1_empty_response_recovery_and_error(self):
        calls = 0

        def mock_recover(messages, tools):
            nonlocal calls
            calls += 1
            if calls == 1:
                return {"message": {"role": "assistant", "content": ""}}
            return {"message": {"role": "assistant", "content": "已恢復並回答。"}}

        res = execute_agent(
            "你好",
            registry=create_default_registry(),
            chat_fn=mock_recover,
            max_steps=5,
        )
        self.assertEqual(res.answer, "已恢復並回答。")
        self.assertEqual(res.recovery_events[0]["type"], "empty_response_retry")

        def mock_always_empty(messages, tools):
            return {"message": {"role": "assistant", "content": "   "}}

        with self.assertRaises(RuntimeError):
            execute_agent(
                "你好",
                registry=create_default_registry(),
                chat_fn=mock_always_empty,
                max_steps=5,
            )

    def test_a2_router_strategy_diagnosis_separation(self):
        r_strat_create = route_intent(
            "幫我記錄一個尚未驗證的策略假設：MNQ 15 分鐘級別出現多頭 FVG 後，等待價格回補到 50% 再做多。"
        )
        self.assertEqual(r_strat_create.intents, ["strategy"])
        self.assertIn("prepare_strategy_note", r_strat_create.selected_tools)
        self.assertNotIn("prepare_trade_journal", r_strat_create.selected_tools)

        r_strat_query = route_intent(
            "我目前有哪些尚未驗證的策略假設？請列出策略內容、商品、時間級別與研究狀態。"
        )
        self.assertEqual(r_strat_query.intents, ["strategy"])
        self.assertIn("query_strategy_notes", r_strat_query.selected_tools)

        r_diag = route_intent(
            "結合我的全部交易紀錄和交易日誌，分析我的交易表現、紀律問題，以及目前有證據支持的改進方向。"
        )
        self.assertIn("diagnosis", r_diag.intents)
        self.assertIn("diagnose_trading_issues", r_diag.selected_tools)

    def test_a3_false_confirmation_guard_blocks_hallucinated_save(self):
        s = create_session("A17_Guard", db_path=self.db_path)

        def mock_hallucinate(messages, tools):
            return {"message": {"role": "assistant", "content": "已確認儲存剛剛的草稿。"}}

        res = execute_agent(
            "把剛剛那個草稿確認儲存。",
            session_id=s["id"],
            db_path=self.db_path,
            registry=create_default_registry(),
            chat_fn=mock_hallucinate,
        )
        self.assertIn("沒有任何待確認的草稿", res.answer)
        self.assertEqual(res.recovery_events[0]["type"], "false_confirmation_guard")

    def test_a4_chat_response_preserves_routing_and_recovery(self):
        s = create_session("TraceCheck", db_path=self.db_path)
        app = create_app()
        with TestClient(app) as client:
            from unittest.mock import patch

            fake_resp = {"message": {"role": "assistant", "content": "你好！我是 TradeLab。"}}
            with patch("app.agent.call_ollama", return_value=fake_resp):
                r = client.post(
                    f"/api/sessions/{s['id']}/chat",
                    json={"message": "你好"},
                )
            self.assertEqual(r.status_code, 200)
            body = r.json()
            self.assertIsNotNone(body["routing"])
            self.assertEqual(body["routing"]["intents"], ["general_chat"])
            self.assertIsNotNone(body["steps"][0]["routing"])

    def test_b1_journal_extraction_and_unique_suggested_link(self):
        import_csv_content(
            "symbol,side,entry_time,exit_time,quantity,entry_price,exit_price,net_pnl,notes\n"
            "MNQ,LONG,2026-12-03 09:00:00,2026-12-03 09:15:00,1,21000,21060,120,A\n"
            "MNQ,SHORT,2026-12-03 10:00:00,2026-12-03 10:15:00,1,21000,21040,-80,B\n",
            db_path=self.db_path,
        )
        s = create_session("JLink", db_path=self.db_path)
        res = prepare_trade_journal(
            raw_text="我在 2026 年 12 月 3 日上午 10 點做空 MNQ，因為 FOMO 提前進場，最後虧損 80。請關聯這筆交易。",
            symbol="MNQ",
            followed_rules="no",
            _context={
                "session_id": s["id"],
                "db_path": self.db_path,
                "raw_user_input": "我在 2026 年 12 月 3 日上午 10 點做空 MNQ，因為 FOMO 提前進場，最後虧損 80。請關聯這筆交易。",
            },
        )
        self.assertEqual(res["draft"]["journal_date"], "2026-12-03")
        self.assertEqual(res["draft"]["emotion_state"], "FOMO")
        self.assertEqual(res["draft"]["trade_ids"], [2])

        res_nolink = prepare_trade_journal(
            raw_text="反思記錄，不要關聯任何交易。",
            trade_ids=[2],
            _context={
                "session_id": s["id"],
                "db_path": self.db_path,
                "raw_user_input": "反思記錄，不要關聯任何交易。",
            },
        )
        self.assertEqual(res_nolink["draft"]["trade_ids"], [])

    def test_b3_strategy_timeframe_and_unknown_param_validation(self):
        s = create_session("StratTF", db_path=self.db_path)
        res = prepare_strategy_note(
            raw_text="MNQ 15 分鐘多頭 FVG 回踩 50%",
            note_type="hypothesis",
            symbol="MNQ",
            timeframe="15m",
            status="pending_validation",
            _context={"session_id": s["id"], "db_path": self.db_path},
        )
        self.assertIn("時間級別: 15m", res["draft"]["market_conditions"])
        self.assertIn("15m", res["draft"]["tags"])

        reg = create_default_registry()
        with self.assertRaises(ValueError):
            reg.execute(
                "prepare_strategy_note",
                {"raw_text": "test", "bogus_param": 123},
                context={"session_id": s["id"], "db_path": self.db_path},
            )

    def test_c1_c2_research_markdown_no_none_pct_and_skipped_counts(self):
        ds1 = import_ohlcv_csv(
            "timestamp,open,high,low,close,volume\n"
            "2026-12-05 09:00:00,198,200,196,199,100\n"
            "2026-12-05 09:15:00,199,209,198,208,100\n"
            "2026-12-05 09:30:00,208,212,204,210,100\n"
            "2026-12-05 09:45:00,210,211,201,205,100\n"
            "2026-12-05 10:00:00,205,210,204,209,100\n"
            "2026-12-05 10:15:00,209,214,208,213,100\n",
            symbol="MNQ",
            timeframe="15m",
            name="C1Censored",
            db_path=self.db_path,
        )
        res = tool_run_fvg_research(dataset_id=ds1["dataset"]["id"], lookahead_bars=10)
        self.assertNotIn("None%", res["verified_research_markdown"])
        self.assertIn("未定義", res["verified_research_markdown"])

        ds2 = import_ohlcv_csv(
            "timestamp,open,high,low,close,volume\n"
            "2026-12-05 09:00:00,198,200,196,199,100\n"
            "2026-12-05 09:15:00,199,209,198,208,100\n"
            "2026-12-05 09:30:00,208,212,204,210,100\n"
            "2026-12-05 09:45:00,210,211,200,205,100\n"
            "2026-12-05 10:00:00,205,210,204,209,100\n",
            symbol="MNQ",
            timeframe="15m",
            name="C2ZeroRisk",
            db_path=self.db_path,
        )
        bt = run_fvg_backtest(
            ds2["dataset"]["id"],
            direction="LONG",
            entry_level="far",
            stop_buffer_ticks=0,
            save_run=False,
            db_path=self.db_path,
        )
        self.assertEqual(bt["summary"]["skipped_zero_risk_count"], 1)
        self.assertEqual(len(bt["trades"]), 0)

    def test_d1_invalid_replay_dataset_rejected_at_rule_creation(self):
        with self.assertRaises(ValueError):
            create_alert_rule(
                name="Bad Replay",
                symbol="MNQ",
                timeframe="15m",
                feed_type="replay",
                source_ref="999999",
                db_path=self.db_path,
            )
        app = create_app()
        with TestClient(app) as client:
            r = client.post(
                "/api/monitor/rules",
                json={
                    "name": "Bad Replay API",
                    "symbol": "MNQ",
                    "timeframe": "15m",
                    "feed_type": "replay",
                    "source_ref": "999999",
                },
            )
            self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()
