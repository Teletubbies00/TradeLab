import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from app.agent import _build_safe_diagnosis_fallback, _to_traditional_chinese, execute_agent
from app.database import append_message, create_session, initialize_database
from app.router import route_intent
from app.services.journal_service import confirm_journal_draft, create_journal
from app.services.ohlcv_service import import_ohlcv_csv
from app.services.trade_service import import_csv_content
from app.tools import create_default_registry
from app.tools.analytics_tools import diagnose_trading_issues


class TestRC4Fixes(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_a = Path(self.tmp_dir.name) / "db_a.db"
        self.db_b = Path(self.tmp_dir.name) / "db_b.db"
        initialize_database(db_path=self.db_a, quiet=True)
        initialize_database(db_path=self.db_b, quiet=True)

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_p0_1_dual_database_isolation_sequential_and_parallel(self) -> None:
        csv_a = (
            "symbol,side,entry_time,exit_time,quantity,entry_price,exit_price,net_pnl,notes\n"
            "MNQ,LONG,2026-12-08 09:00:00,2026-12-08 09:15:00,1,22000,22060,120,A1\n"
            "MNQ,SHORT,2026-12-08 10:00:00,2026-12-08 10:15:00,1,22000,22035,-70,A2\n"
            "MGC,LONG,2026-12-08 11:00:00,2026-12-08 11:15:00,1,2800,2804,40,A3\n"
        )
        csv_b = (
            "symbol,side,entry_time,exit_time,quantity,entry_price,exit_price,net_pnl,notes\n"
            "ES,LONG,2026-12-08 09:00:00,2026-12-08 09:15:00,1,6000,6010,500,B1\n"
        )
        import_csv_content(csv_a, db_path=self.db_a)
        import_csv_content(csv_b, db_path=self.db_b)

        registry = create_default_registry()
        # Even if TRADELAB_DB_PATH points to db_b, explicit db_path=db_a must win
        with patch.dict(os.environ, {"TRADELAB_DB_PATH": str(self.db_b)}):
            res_a = registry.execute("get_trade_statistics", {}, context={"db_path": self.db_a})
            res_b = registry.execute("get_trade_statistics", {}, context={"db_path": self.db_b})
            self.assertEqual(res_a["total"], 3)
            self.assertEqual(res_a["net_pnl"], 90.0)
            self.assertEqual(res_a["db_source"], "db_a.db")
            self.assertEqual(res_b["total"], 1)
            self.assertEqual(res_b["net_pnl"], 500.0)
            self.assertEqual(res_b["db_source"], "db_b.db")

        def query_db(path: Path) -> tuple[int, str]:
            r = registry.execute("get_trade_statistics", {}, context={"db_path": path})
            return r["total"], r["db_source"]

        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(query_db, self.db_a if i % 2 == 0 else self.db_b) for i in range(8)]
            results = [f.result() for f in futures]
        for i, (cnt, src) in enumerate(results):
            if i % 2 == 0:
                self.assertEqual((cnt, src), (3, "db_a.db"))
            else:
                self.assertEqual((cnt, src), (1, "db_b.db"))

    def test_p0_2_backtest_routing_word_orders_and_multi_turn_inheritance(self) -> None:
        for q in (
            "使用 QA2_MNQ_15m 做多頭 FVG 回測",
            "幫我回測空頭 FVG",
            "用此資料集測試 FVG 回踩策略",
            "請幫我比較前述兩次回測結果",
        ):
            d = route_intent(q)
            self.assertIn("backtest", d.intents, f"Failed routing backtest for: {q}")
            self.assertNotIn("trade_stats", d.intents)

        ohlcv_csv = (
            "timestamp,open,high,low,close,volume\n"
            "2026-12-11 09:00:00,298,300,296,299,100\n"
            "2026-12-11 09:15:00,299,309,298,308,100\n"
            "2026-12-11 09:30:00,308,312,304,310,100\n"
            "2026-12-11 09:45:00,310,311,301,305,100\n"
            "2026-12-11 10:00:00,305,310,304,309,100\n"
            "2026-12-11 10:15:00,309,314,308,313,100\n"
        )
        import_ohlcv_csv(ohlcv_csv, symbol="MNQ", timeframe="15m", name="QA2_MNQ_15m", db_path=self.db_a)
        s = create_session("BT Multi-turn", db_path=self.db_a)
        registry = create_default_registry()

        # Simulate B16
        r1 = registry.execute(
            "run_fvg_backtest",
            {
                "dataset_name": "QA2_MNQ_15m",
                "direction": "LONG",
                "entry_mode": "limit_pullback",
                "entry_level": "mid_50",
                "reward_risk_ratio": 2.0,
                "order_expiry_bars": 10,
                "max_hold_bars": 30,
                "stop_buffer_ticks": 0,
                "quantity": 1,
                "tick_size": 0.25,
                "tick_value": 0.5,
                "fee_per_side": 0.0,
                "slippage_ticks": 0.0,
            },
            context={"session_id": s["id"], "db_path": self.db_a},
        )
        self.assertEqual(r1["overall"]["total"], 1)
        self.assertEqual(r1["overall"]["total_net_pnl"], 8.0)
        self.assertEqual(r1["trades"][0]["entry_price"], 302.0)
        self.assertEqual(r1["trades"][0]["stop_loss"], 300.0)
        self.assertEqual(r1["trades"][0]["take_profit"], 306.0)

        # Persist tool message in session so B17 inherits snapshot
        import json
        append_message(
            session_id=s["id"],
            role="tool",
            tool_name="run_fvg_backtest",
            content=json.dumps(r1, ensure_ascii=False),
            db_path=self.db_a,
        )

        # Simulate B17 (only overrides reward_risk_ratio and fee_per_side)
        r2 = registry.execute(
            "run_fvg_backtest",
            {"reward_risk_ratio": 1.0, "fee_per_side": 1.5},
            context={"session_id": s["id"], "db_path": self.db_a},
        )
        self.assertEqual(r2["inherited_from_run_id"], r1["run_id"])
        self.assertEqual(r2["trades"][0]["entry_price"], 302.0)
        self.assertEqual(r2["trades"][0]["take_profit"], 304.0)
        self.assertEqual(r2["trades"][0]["gross_pnl"], 4.0)
        self.assertEqual(r2["trades"][0]["trading_cost"], 3.0)
        self.assertEqual(r2["overall"]["total_net_pnl"], 1.0)

    def test_p0_3_diagnosis_fallback_emotions_and_rule_groups(self) -> None:
        csv_8 = (
            "symbol,side,entry_time,exit_time,quantity,entry_price,exit_price,net_pnl,notes\n"
            "MNQ,LONG,2026-12-08 09:00:00,2026-12-08 09:15:00,1,22000,22060,120,QA-A\n"
            "MNQ,SHORT,2026-12-08 10:00:00,2026-12-08 10:15:00,1,22000,22035,-70,QA-B\n"
            "MGC,LONG,2026-12-08 11:00:00,2026-12-08 11:15:00,1,2800,2804,40,QA-C\n"
            "MNQ,LONG,2026-12-09 09:00:00,2026-12-09 09:15:00,1,22000,21950,-100,QA-D\n"
            "MGC,SHORT,2026-12-09 10:00:00,2026-12-09 10:15:00,1,2800,2791,90,QA-E\n"
            "MNQ,SHORT,2026-12-09 11:00:00,2026-12-09 11:15:00,1,22000,22000,0,QA-F\n"
            "MNQ,LONG,2026-12-10 09:00:00,2026-12-10 09:15:00,1,22000,22100,200,QA-G\n"
            "MGC,LONG,2026-12-10 10:00:00,2026-12-10 10:15:00,1,2800,2795,-50,QA-H\n"
        )
        import_csv_content(csv_8, db_path=self.db_a)
        create_journal({"raw_text": "B06", "emotion_state": "FOMO", "followed_rules": "no", "trade_ids": [2]}, db_path=self.db_a)
        create_journal({"raw_text": "B08", "followed_rules": "yes", "trade_ids": [7]}, db_path=self.db_a)
        create_journal({"raw_text": "B09", "journal_type": "reflection", "emotion_state": "FOMO", "followed_rules": "unknown"}, db_path=self.db_a)

        diag = diagnose_trading_issues(
            symbol="MNQ",
            timezone_offset_hours=8.0,
            _context={"db_path": self.db_a, "raw_user_input": "結合我的客觀交易績效與交易日誌分析"},
        )
        self.assertEqual(diag["objective_performance"]["overall"]["total"], 8)
        self.assertEqual(diag["objective_performance"]["overall"]["total_net_pnl"], 230.0)
        fb = _build_safe_diagnosis_fallback(diag, ["test_reason"])
        self.assertIn("FOMO (2 篇)", fb)
        self.assertNotIn("尚無明確情緒紀錄", fb)
        self.assertIn("遵守規則組 1 筆（淨損益 200.0）", fb)
        self.assertIn("未遵守規則組 1 筆（淨損益 -70.0）", fb)
        self.assertIn("其餘 6 筆未關聯交易與 1 篇未知規則日誌皆不歸入任一組", fb)

    def test_p0_4_draft_negation_does_not_route_to_draft_action(self) -> None:
        d = route_intent("幫我記錄一篇交易日誌：今天情緒不錯，先保留草稿不要確認。")
        self.assertNotIn("draft_action", d.intents)
        self.assertIn("journal", d.intents)
        self.assertIn("prepare_trade_journal", d.selected_tools)

    def test_p1_5_journal_reflection_and_traditional_chinese(self) -> None:
        registry = create_default_registry()
        s = create_session("Reflection Test", db_path=self.db_a)
        res = registry.execute(
            "prepare_trade_journal",
            {
                "raw_text": "幫我記錄 2026 年 12 月 8 日上午十點的 MNQ 空單，虧損 70，害怕錯過行情，下次我要等價格回踩後再確認訊號。",
                "symbol": "MNQ",
                "exit_reason": "虧損 70",
            },
            context={"session_id": s["id"], "db_path": self.db_a},
        )
        self.assertIsNone(res["draft"]["exit_reason"])
        self.assertEqual(res["draft"]["emotion_state"], "FOMO")
        self.assertIn("下次我要等價格回踩後再確認訊號", res["draft"]["reflection"])

        tc = _to_traditional_chinese("记录策略假设与回测样本 `MNQ_15m` 净损益 230")
        self.assertEqual(tc, "記錄策略假設與回測樣本 `MNQ_15m` 淨損益 230")

    def test_final_patch_backtest_comparison_two_datasets_and_zero_trades(self) -> None:
        ohlcv_csv = (
            "timestamp,open,high,low,close,volume\n"
            "2026-12-11 09:00:00,298,300,296,299,100\n"
            "2026-12-11 09:15:00,299,309,298,308,100\n"
            "2026-12-11 09:30:00,308,312,304,310,100\n"
            "2026-12-11 09:45:00,310,311,301,305,100\n"
            "2026-12-11 10:00:00,305,310,304,309,100\n"
            "2026-12-11 10:15:00,309,314,308,313,100\n"
        )
        import_ohlcv_csv(ohlcv_csv, symbol="MNQ", timeframe="15m", name="QA2_MNQ_15m", db_path=self.db_a)
        s = create_session("Compare BT", db_path=self.db_a)
        registry = create_default_registry()

        # Insufficient runs (< 2) must report honestly without running new backtests
        insufficient = registry.execute("compare_backtest_runs", {}, context={"session_id": s["id"], "db_path": self.db_a})
        self.assertFalse(insufficient["has_comparison"])

        import json
        r1 = registry.execute(
            "run_fvg_backtest",
            {"dataset_name": "QA2_MNQ_15m", "direction": "LONG", "reward_risk_ratio": 2.0, "tick_size": 0.25, "tick_value": 0.5, "fee_per_side": 0.0},
            context={"session_id": s["id"], "db_path": self.db_a},
        )
        append_message(session_id=s["id"], role="tool", tool_name="run_fvg_backtest", content=json.dumps(r1, ensure_ascii=False), db_path=self.db_a)
        r2 = registry.execute(
            "run_fvg_backtest",
            {"reward_risk_ratio": 1.0, "fee_per_side": 1.5},
            context={"session_id": s["id"], "db_path": self.db_a},
        )
        append_message(session_id=s["id"], role="tool", tool_name="run_fvg_backtest", content=json.dumps(r2, ensure_ascii=False), db_path=self.db_a)

        comp1 = registry.execute("compare_backtest_runs", {}, context={"session_id": s["id"], "db_path": self.db_a})
        self.assertTrue(comp1["has_comparison"])
        self.assertEqual(comp1["run_a"]["gross_pnl"], 8.0)
        self.assertEqual(comp1["run_a"]["net_pnl"], 8.0)
        self.assertEqual(comp1["run_b"]["gross_pnl"], 4.0)
        self.assertEqual(comp1["run_b"]["trading_cost"], 3.0)
        self.assertEqual(comp1["run_b"]["net_pnl"], 1.0)
        self.assertTrue(comp1["same_signals"])
        md1 = comp1["verified_backtest_comparison_markdown"]
        self.assertIn("null（無虧損交易）", md1)
        self.assertIn("未定義（無虧損交易）", md1)
        self.assertIn("相同資料集與同一筆交易訊號", md1)

        # Second pair: non-default slippage + zero-trade backtest
        r3 = registry.execute(
            "run_fvg_backtest",
            {"dataset_name": "QA2_MNQ_15m", "direction": "LONG", "reward_risk_ratio": 1.5, "fee_per_side": 2.0, "slippage_ticks": 1.0},
            context={"session_id": s["id"], "db_path": self.db_a},
        )
        r4 = registry.execute(
            "run_fvg_backtest",
            {"dataset_name": "QA2_MNQ_15m", "direction": "LONG", "min_fvg_size": 50.0},
            context={"session_id": s["id"], "db_path": self.db_a},
        )
        self.assertIn("| 勝率 | 未定義 |", r4["verified_backtest_markdown"])
        self.assertNotIn("無%", r4["verified_backtest_markdown"])
        comp2 = registry.execute("compare_backtest_runs", {"run_ids": [r3["run_id"], r4["run_id"]]}, context={"db_path": self.db_a})
        self.assertEqual(comp2["run_b"]["gross_pnl"], 0.0)
        self.assertEqual(comp2["run_b"]["net_pnl"], 0.0)
        self.assertEqual(comp2["run_b"]["win_rate_str"], "未定義")


if __name__ == "__main__":
    unittest.main()
