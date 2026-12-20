import json
import tempfile
import unittest
from pathlib import Path

from app.agent import execute_agent
from app.database import create_session, initialize_database
from app.services.trade_service import import_csv_content
from app.router import route_intent
from app.tools.analytics_tools import diagnose_trading_issues
from app.services.journal_service import confirm_journal_draft, create_journal
from app.services.ohlcv_service import import_ohlcv_csv
from app.services.strategy_service import confirm_strategy_draft
from app.tools import ToolParameterValidationError, create_default_registry


class TestRC3Fixes(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "rc3_test.db"
        initialize_database(db_path=self.db_path, quiet=True)
        self.session = create_session("RC3 Test Session", db_path=self.db_path)

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_a1_tool_call_recovery_bounded_and_traced(self) -> None:
        calls = 0

        def fake_chat(messages, tools):
            nonlocal calls
            calls += 1
            if calls == 1:
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "query_strategy_notes",
                                    "arguments": {"note_type": "invalid_enum_val", "bad_arg": 1},
                                }
                            }
                        ],
                    }
                }
            if calls == 2:
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "query_strategy_notes",
                                    "arguments": {"note_type": "hypothesis"},
                                }
                            }
                        ],
                    }
                }
            return {
                "message": {
                    "role": "assistant",
                    "content": "目前沒有符合條件的策略假設。",
                    "tool_calls": [],
                }
            }

        res = execute_agent(
            "查詢策略假設",
            session_id=self.session["id"],
            db_path=self.db_path,
            chat_fn=fake_chat,
        )
        self.assertEqual(res.answer, "目前沒有符合條件的策略假設。")
        self.assertEqual(len(res.recovery_events), 1)
        evt = res.recovery_events[0]
        self.assertEqual(evt["type"], "tool_parameter_recovery")
        self.assertEqual(evt["error_category"], "unknown_parameter")
        self.assertEqual(evt["retry_count"], 1)
        self.assertEqual(evt["recovery_outcome"], "recovered")
        self.assertEqual(evt["corrected_arguments"], {"note_type": "hypothesis"})

    def test_a1_tool_call_recovery_exhausted_after_two_retries(self) -> None:
        calls = 0

        def fake_chat(messages, tools):
            nonlocal calls
            calls += 1
            if calls <= 3:
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "query_strategy_notes",
                                    "arguments": {f"bad_{calls}": calls},
                                }
                            }
                        ],
                    }
                }
            return {
                "message": {
                    "role": "assistant",
                    "content": "已達參數修正上限，請確認條件。",
                    "tool_calls": [],
                }
            }

        res = execute_agent(
            "查詢策略假設",
            session_id=self.session["id"],
            db_path=self.db_path,
            chat_fn=fake_chat,
            max_steps=6,
        )
        self.assertEqual(len(res.recovery_events), 3)
        self.assertEqual(res.recovery_events[-1]["recovery_outcome"], "exhausted")
        self.assertIn("已達參數修正上限", res.answer)

    def test_a2_read_only_query_excludes_draft_write_tools(self) -> None:
        d_strat = route_intent("我目前有哪些尚未驗證的策略假設？")
        self.assertNotIn("prepare_strategy_note", d_strat.selected_tools)
        self.assertIn("query_strategy_notes", d_strat.selected_tools)

        d_jour = route_intent("查詢我之前的交易日誌")
        self.assertNotIn("prepare_trade_journal", d_jour.selected_tools)
        self.assertIn("query_trade_journals", d_jour.selected_tools)

        d_mon = route_intent("查看目前市場監控規則狀態")
        self.assertNotIn("prepare_alert_rule", d_mon.selected_tools)
        self.assertIn("query_monitor_rules_and_status", d_mon.selected_tools)

    def test_b1_rejects_hallucinated_trade_id_but_never_replaces_user_id(self) -> None:
        import_csv_content(
            "symbol,side,entry_time,exit_time,quantity,entry_price,exit_price,net_pnl,notes\n"
            "MNQ,SHORT,2026-12-03 10:00:00,2026-12-03 10:15:00,1,21000,21040,-80,B\n",
            db_path=self.db_path,
        )
        registry = create_default_registry()
        with self.assertRaises(ToolParameterValidationError) as ctx1:
            registry.execute(
                "prepare_trade_journal",
                {
                    "raw_text": "2026年12月3日做空 MNQ 虧損 80，請關聯這筆交易",
                    "symbol": "MNQ",
                    "trade_ids": [123456],
                },
                context={"session_id": self.session["id"], "db_path": self.db_path},
            )
        self.assertEqual(ctx1.exception.error_category, "invalid_id")

        with self.assertRaises(ValueError) as ctx2:
            registry.execute(
                "prepare_trade_journal",
                {
                    "raw_text": "幫我記錄交易日誌並關聯交易 #99999",
                    "symbol": "MNQ",
                    "trade_ids": [99999],
                },
                context={"session_id": self.session["id"], "db_path": self.db_path},
            )
        self.assertIn("找不到指定的交易 ID", str(ctx2.exception))

    def test_b2_diagnosis_six_independent_scenarios(self) -> None:
        # 1. Trades without journals
        import_csv_content(
            "symbol,side,entry_time,exit_time,quantity,entry_price,exit_price,net_pnl,notes\n"
            "MNQ,LONG,2026-12-03 09:00:00,2026-12-03 09:15:00,1,21000,21060,120,T1\n"
            "MNQ,SHORT,2026-12-03 10:00:00,2026-12-03 10:15:00,1,21000,21040,-80,T2\n",
            db_path=self.db_path,
        )
        d1 = diagnose_trading_issues(_context={"db_path": self.db_path})
        self.assertEqual(d1["objective_performance"]["overall"]["total"], 2)
        self.assertEqual(d1["subjective_behavior"]["total_journals"], 0)
        self.assertEqual(d1["subjective_behavior"]["rule_compliance_comparison"]["linked_trades_count"], 0)

        # 2. Unlinked journal
        create_journal({"raw_text": "FOMO 提前進場", "followed_rules": "no"}, db_path=self.db_path)
        d2 = diagnose_trading_issues(_context={"db_path": self.db_path})
        self.assertEqual(d2["subjective_behavior"]["total_journals"], 1)
        self.assertEqual(d2["subjective_behavior"]["rule_compliance_comparison"]["linked_trades_count"], 0)
        self.assertFalse(d2["can_compare_rule_compliance"])

        # 3-6. Linked yes/no/unknown + multiple journals on same trade + conflicting rule status
        create_journal({"raw_text": "有遵守進場規則", "followed_rules": "yes", "trade_ids": [1]}, db_path=self.db_path)
        create_journal({"raw_text": "同一筆再補記一次未知", "followed_rules": "unknown", "trade_ids": [1]}, db_path=self.db_path)
        create_journal({"raw_text": "第二筆未遵守", "followed_rules": "no", "trade_ids": [2]}, db_path=self.db_path)
        create_journal({"raw_text": "第二筆衝突紀錄改標有遵守", "followed_rules": "yes", "trade_ids": [2]}, db_path=self.db_path)
        d3 = diagnose_trading_issues(_context={"db_path": self.db_path})
        self.assertEqual(d3["objective_performance"]["overall"]["total"], 2)
        self.assertEqual(d3["subjective_behavior"]["rule_compliance_comparison"]["linked_trades_count"], 2)
        self.assertEqual(d3["subjective_behavior"]["followed_rules_counts"], {"yes": 2, "no": 2, "unknown": 1})
        self.assertEqual(d3["subjective_behavior"]["rule_compliance_comparison"]["conflicting_trade_ids"], [2])

    def test_c1_c2_strategy_query_and_pending_validation_status(self) -> None:
        registry = create_default_registry()
        draft = registry.execute(
            "prepare_strategy_note",
            {
                "raw_text": "幫我記錄一個尚未驗證的策略假設：MNQ 15m FVG 回踩 50%",
                "note_type": "hypothesis",
                "symbol": "MNQ",
                "timeframe": "15m",
            },
            context={"session_id": self.session["id"], "db_path": self.db_path},
        )
        self.assertEqual(draft["draft"]["status"], "pending_validation")
        confirmed = confirm_strategy_draft(
            session_id=self.session["id"],
            draft_id=draft["draft_id"],
            db_path=self.db_path,
        )
        self.assertEqual(confirmed["note"]["status"], "pending_validation")

        q_res = registry.execute(
            "query_strategy_notes",
            {"note_type": "hypothesis", "status": "pending_validation"},
            context={"db_path": self.db_path},
        )
        self.assertEqual(q_res["total"], 1)
        self.assertEqual(q_res["notes"][0]["note_type"], "hypothesis")

    def test_d_and_e_backtest_full_params_and_fvg_censored_events(self) -> None:
        csv_text = (
            "timestamp,open,high,low,close,volume\n"
            "2026-12-05 09:00:00,198,200,196,199,100\n"
            "2026-12-05 09:15:00,199,209,198,208,100\n"
            "2026-12-05 09:30:00,208,212,204,210,100\n"
            "2026-12-05 09:45:00,210,211,201,205,100\n"
            "2026-12-05 10:00:00,205,210,204,209,100\n"
            "2026-12-05 10:15:00,209,214,208,213,100\n"
        )
        import_ohlcv_csv(
            csv_text,
            symbol="MNQ",
            timeframe="15m",
            name="Agent_Integration_MNQ_15m",
            db_path=self.db_path,
        )
        registry = create_default_registry()
        res_r = registry.execute(
            "run_fvg_research",
            {"dataset_name": "Agent_Integration_MNQ_15m", "direction": "LONG", "lookahead_bars": 10},
            context={"db_path": self.db_path},
        )
        self.assertEqual(res_r["observed_events"]["total_detected_fvg"], 1)
        self.assertEqual(res_r["observed_events"]["observed_first_touch_count"], 1)
        self.assertEqual(res_r["observed_events"]["observed_fill_50_count"], 1)
        self.assertEqual(res_r["observed_events"]["observed_full_fill_count"], 0)
        self.assertIn("實際已觀察事件數", res_r["verified_research_markdown"])

        res_bt = registry.execute(
            "run_fvg_backtest",
            {
                "dataset_name": "Agent_Integration_MNQ_15m",
                "direction": "LONG",
                "entry_mode": "limit_pullback",
                "entry_level": "mid_50",
                "order_expiry_bars": 10,
                "max_hold_bars": 30,
                "stop_buffer_ticks": 0,
                "quantity": 1,
                "tick_size": 0.25,
                "tick_value": 0.5,
                "fee_per_side": 0.0,
                "slippage_ticks": 0.0,
            },
            context={"db_path": self.db_path},
        )
        self.assertEqual(res_bt["overall"]["total"], 1)
        self.assertEqual(res_bt["parameters"]["order_expiry_bars"], 10)
        self.assertEqual(res_bt["parameters"]["quantity"], 1)


if __name__ == "__main__":
    unittest.main()
