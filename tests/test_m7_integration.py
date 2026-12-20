import tempfile
import unittest
from pathlib import Path

from app.agent import _validate_and_sanitize_diagnosis_answer, execute_agent
from app.database import initialize_database
from app.router import route_intent
from app.services.analytics_service import build_diagnosis_context
from app.services.backtest_engine import run_fvg_backtest
from app.services.fvg_research_service import run_fvg_research
from app.services.journal_service import create_journal
from app.services.market_feeds import YahooFinanceFeed
from app.services.ohlcv_service import import_ohlcv_csv
from app.services.trade_service import import_csv_content
from app.tools import create_default_registry


class TestM7IntegrationAndGuards(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "m7_test.db"
        initialize_database(self.db_path, quiet=True)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_intent_router_subsets_inheritance_and_composite(self):
        r_calc = route_intent("我交易了20筆，其中12筆獲利，請計算勝率")
        self.assertEqual(r_calc.intents, ["basic_calc"])
        self.assertEqual(r_calc.selected_tools, ["calculate_win_rate"])

        r_stats = route_intent("我的所有交易紀錄整體勝率是多少？")
        self.assertEqual(r_stats.intents, ["trade_stats"])
        self.assertIn("get_trade_statistics", r_stats.selected_tools)
        self.assertNotIn("query_backtest_runs", r_stats.selected_tools)

        # Multi-turn follow-up inheritance
        history = [
            {"role": "user", "content": "MNQ的交易績效如何？"},
            {"role": "tool", "tool_name": "get_trade_statistics", "content": "{}"},
            {"role": "assistant", "content": "MNQ 共 3 筆，淨損益 150。"},
        ]
        r_follow = route_intent("那它的勝率是多少？", history_records=history)
        self.assertTrue(r_follow.inherited_from_history)
        self.assertIn("get_trade_statistics", r_follow.selected_tools)

        # Composite task
        r_comp = route_intent("幫我查一下 MNQ 績效，順便幫我記一篇交易日誌")
        self.assertIn("trade_stats", r_comp.intents)
        self.assertIn("journal", r_comp.intents)
        self.assertIn("get_trade_statistics", r_comp.selected_tools)
        self.assertIn("prepare_trade_journal", r_comp.selected_tools)

        # General greeting
        r_hi = route_intent("你好")
        self.assertEqual(r_hi.intents, ["general_chat"])
        self.assertEqual(r_hi.selected_tools, [])

    def test_duplicate_and_failed_tool_call_loop_prevention(self):
        calls_seen: list[list[dict] | None] = []

        def mock_chat(messages, tools):
            calls_seen.append(tools)
            if len(calls_seen) <= 2:
                # Try calling identical tool + args twice
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "calculate_win_rate",
                                    "arguments": {"wins": 12, "total_trades": 20},
                                }
                            }
                        ],
                    }
                }
            # On 3rd call, tools must be None (forced convergence)
            return {
                "message": {
                    "role": "assistant",
                    "content": "勝率為 60%。",
                }
            }

        res = execute_agent(
            "20筆贏12筆算勝率",
            registry=create_default_registry(),
            chat_fn=mock_chat,
            max_steps=5,
        )
        self.assertEqual(res.answer, "勝率為 60%。")
        self.assertIsNotNone(calls_seen[0])
        self.assertIsNone(calls_seen[2])

    def test_diagnosis_consistency_guard_on_two_trades_plus_unlinked_journal(self):
        csv_text = (
            "symbol,side,entry_time,exit_time,quantity,entry_price,exit_price,net_pnl,notes\n"
            "MNQ,LONG,2026-11-20 21:30:00,2026-11-20 21:45:00,2,25000,25025,95,ok\n"
            "MGC,SHORT,2026-11-20 22:00:00,2026-11-20 22:15:00,1,4100,4095,48,ok\n"
        )
        import_csv_content(csv_text, db_path=self.db_path)
        create_journal(
            {
                "raw_text": "我今天交易MNQ，FOMO提前進場沒有遵守規則",
                "journal_type": "single_trade",
                "symbol": "MNQ",
                "strategy_name": "FVG 回踩",
                "followed_rules": "no",
                "mistakes": ["提前進場"],
                "trade_ids": [],
            },
            db_path=self.db_path,
        )

        diag = build_diagnosis_context(db_path=self.db_path)
        ov = diag["objective_performance"]["overall"]
        self.assertEqual(ov["total"], 2)
        self.assertEqual(ov["total_net_pnl"], 143.0)
        self.assertEqual(ov["win_rate"], 100.0)
        self.assertEqual(ov["avg_win"], 71.5)
        self.assertEqual(ov["expectancy"], 71.5)
        self.assertIsNone(ov["profit_factor"])
        self.assertFalse(diag["can_compare_rule_compliance"])

        bad_llm_prose = (
            "平均獲利 143，兩筆交易均未遵守規則，顯示風險控制缺失。"
            "另外 FVG (False Breakout) 需要檢討。"
        )
        sanitized, triggered, reasons = _validate_and_sanitize_diagnosis_answer(
            bad_llm_prose, diag
        )
        self.assertTrue(triggered)
        self.assertGreaterEqual(len(reasons), 3)
        self.assertIn("71.5", sanitized)
        self.assertIn("禁止將未關聯交易歸類為遵守或未遵守", sanitized)
        self.assertNotIn("False Breakout", sanitized)

    def test_fvg_research_all_rates_exclude_censored_samples(self):
        # 5 bars total: Bar 1..3 form a Bullish FVG at bar 3 (09:30).
        # With lookahead_bars=5, there are only 2 bars after bar 3, so it is censored!
        # Since it is untouched and censored, all 3 rates (first_touch, fill_50, full_fill)
        # must report None when completed_observation_count == 0.
        csv_text = (
            "timestamp,open,high,low,close,volume\n"
            "2026-12-01 09:00:00,100,102,99,101,100\n"
            "2026-12-01 09:15:00,101,107,101,106,200\n"
            "2026-12-01 09:30:00,106,109,105,108,150\n"
            "2026-12-01 09:45:00,108,110,107,109,100\n"
            "2026-12-01 10:00:00,109,111,108,110,100\n"
        )
        ds = import_ohlcv_csv(
            csv_text, symbol="MNQ", timeframe="15m", name="censor_test", db_path=self.db_path
        )
        res = run_fvg_research(
            ds["dataset"]["id"], lookahead_bars=5, db_path=self.db_path
        )
        ov = res["overall"]
        self.assertEqual(ov["total"], 1)
        self.assertEqual(ov["completed_observation_count"], 0)
        self.assertEqual(ov["censored_count"], 1)
        self.assertIsNone(ov["first_touch_rate"])
        self.assertIsNone(ov["fill_50_rate"])
        self.assertIsNone(ov["full_fill_rate"])

    def test_backtest_entry_bar_tp_touch_without_sl_does_not_assume_same_bar_win(self):
        # Hand-calculated 5-bar sequence:
        # Bar 0..2: Bullish FVG [102, 106], mid_50 = 104, SL = 102, risk = 2, 2R TP = 108.
        # Bar 3 (entry bar): low=103.5 (fills limit 104), high=109 (above TP=108!), SL=102 NOT touched.
        #   -> Because OHLCV cannot prove high=109 happened AFTER low=103.5, must NOT exit TP on Bar 3!
        # Bar 4: low=103, high=108.5 -> hits TP=108 cleanly on Bar 4!
        csv_text = (
            "timestamp,open,high,low,close,volume\n"
            "2026-12-01 09:00:00,100,102,99,101,100\n"
            "2026-12-01 09:15:00,101,107,101,106,200\n"
            "2026-12-01 09:30:00,106,108,106,107,150\n"
            "2026-12-01 09:45:00,107,109,103.5,105,120\n"
            "2026-12-01 10:00:00,105,108.5,103,108,140\n"
        )
        ds = import_ohlcv_csv(
            csv_text, symbol="MNQ", timeframe="15m", name="entry_tp_ambig", db_path=self.db_path
        )
        bt = run_fvg_backtest(
            ds["dataset"]["id"],
            direction="LONG",
            entry_mode="limit_pullback",
            entry_level="mid_50",
            reward_risk_ratio=2.0,
            save_run=False,
            db_path=self.db_path,
        )
        self.assertEqual(len(bt["trades"]), 1)
        trade = bt["trades"][0]
        self.assertEqual(trade["entry_time"], "2026-12-01 09:45:00")
        self.assertEqual(trade["exit_time"], "2026-12-01 10:00:00")
        self.assertEqual(trade["exit_reason"], "take_profit")
        self.assertEqual(trade["net_pnl"], 4.0)

    def test_yahoo_finance_does_not_silently_conflate_mnq_to_nq(self):
        requested_urls: list[str] = []

        def fake_opener(req, timeout=10):
            requested_urls.append(req.full_url)
            return {"chart": {"result": []}}

        feed = YahooFinanceFeed(opener=fake_opener)
        feed.fetch_closed_bars(symbol="MNQ", timeframe="15m")
        self.assertEqual(len(requested_urls), 1)
        self.assertIn("/chart/MNQ?", requested_urls[0])
        self.assertNotIn("NQ%3DF", requested_urls[0])


if __name__ == "__main__":
    unittest.main()
