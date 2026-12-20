import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.database import initialize_database
from app.services.backtest_engine import (
    export_backtest_trades_csv,
    get_backtest_run,
    link_backtest_to_strategy,
    run_fvg_backtest,
)
from app.services.fvg_research_service import run_fvg_research
from app.services.ohlcv_service import (
    delete_ohlcv_dataset,
    generate_synthetic_ohlcv_csv,
    import_ohlcv_csv,
    list_ohlcv_datasets,
    preview_ohlcv_csv,
)
from app.services.strategy_service import create_strategy_note, get_strategy_note
from app.tools.trade_tools import get_trade_statistics
from app.web.app import create_app


# Hand-calculated Ground Truth OHLCV:
# Bar 1 (09:00): O=100, H=102, L=99,  C=101
# Bar 2 (09:15): O=101, H=108, L=101, C=107
# Bar 3 (09:30): O=107, H=110, L=106, C=109 -> Bullish FVG [102, 106], mid=104, SL=102, TP(2R)=108
# Bar 4 (09:45): O=109, H=109, L=104, C=106 -> Limit fills at 104.0 (L=104 <= 104, L > SL=102)
# Bar 5 (10:00): O=106, H=108, L=105, C=108 -> Hits TP at 108.0!
HAND_CALC_CSV = (
    "timestamp,open,high,low,close,volume\n"
    "2026-12-01 09:00:00,100,102,99,101,100\n"
    "2026-12-01 09:15:00,101,108,101,107,200\n"
    "2026-12-01 09:30:00,107,110,106,109,150\n"
    "2026-12-01 09:45:00,109,109,104,106,120\n"
    "2026-12-01 10:00:00,106,108,105,108,180\n"
)


class TestM5OhlcvFvgAndBacktest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "m5_test.db"
        self.env_patch = patch.dict(
            os.environ,
            {"TRADELAB_DB_PATH": str(self.db_path)},
        )
        self.env_patch.start()
        initialize_database(self.db_path, quiet=True)

    def tearDown(self):
        self.env_patch.stop()
        self.temp_dir.cleanup()

    def test_ohlcv_validation_preview_import_gaps_and_delete(self):
        bad_ohlc = (
            "timestamp,open,high,low,close,volume\n"
            "2026-12-01 09:00:00,100,98,99,101,100\n"  # high < open
        )
        with self.assertRaises(ValueError):
            preview_ohlcv_csv(bad_ohlc, symbol="MNQ", timeframe="15m")

        # Preview must NOT write to DB
        prev = preview_ohlcv_csv(HAND_CALC_CSV, symbol="MNQ", timeframe="15m")
        self.assertEqual(prev["total_valid_rows"], 5)
        self.assertEqual(prev["gap_count"], 0)
        self.assertEqual(len(list_ohlcv_datasets(db_path=self.db_path)), 0)

        # Import & duplicate protection
        imp1 = import_ohlcv_csv(HAND_CALC_CSV, symbol="MNQ", timeframe="15m", db_path=self.db_path)
        self.assertEqual(imp1["inserted"], 5)
        imp2 = import_ohlcv_csv(HAND_CALC_CSV, symbol="MNQ", timeframe="15m", db_path=self.db_path)
        self.assertEqual(imp2["inserted"], 0)
        self.assertEqual(imp2["skipped_duplicates"], 5)

        ds_id = imp1["dataset"]["id"]
        self.assertTrue(delete_ohlcv_dataset(ds_id, db_path=self.db_path))
        self.assertEqual(len(list_ohlcv_datasets(db_path=self.db_path)), 0)

    def test_fvg_research_censored_and_fill_rates(self):
        ds = import_ohlcv_csv(
            generate_synthetic_ohlcv_csv(),
            symbol="MNQ",
            timeframe="15m",
            db_path=self.db_path,
        )["dataset"]

        res = run_fvg_research(ds["id"], lookahead_bars=20, db_path=self.db_path)
        self.assertTrue(res["has_data"])
        self.assertGreaterEqual(res["total_fvg"], 3)
        self.assertIn("型態偵測與統計研究不等於交易訊號", res["research_disclaimer"])

        # Censored check: lookahead=20 on 24-bar dataset leaves later FVGs with <20 forward bars
        # Verify sum of completed + censored == total
        ov = res["overall"]
        self.assertEqual(
            ov["completed_observation_count"] + ov["censored_count"],
            ov["total"],
        )

    def test_hand_calculated_backtest_ground_truth_and_isolation(self):
        ds = import_ohlcv_csv(
            HAND_CALC_CSV,
            symbol="MNQ",
            timeframe="15m",
            db_path=self.db_path,
        )["dataset"]

        # With tick specs: tick_size=0.25, tick_value=0.5, fee_per_side=1.0
        # Entry=104, Exit=108 (+4 pts = 16 ticks * 0.5 = 8.0 gross), cost=2.0 -> net=6.0
        bt = run_fvg_backtest(
            ds["id"],
            direction="LONG",
            entry_mode="limit_pullback",
            entry_level="mid_50",
            reward_risk_ratio=2.0,
            tick_size=0.25,
            tick_value=0.5,
            fee_per_side=1.0,
            db_path=self.db_path,
        )
        self.assertEqual(len(bt["trades"]), 1)
        t = bt["trades"][0]
        self.assertEqual(t["entry_price"], 104.0)
        self.assertEqual(t["exit_price"], 108.0)
        self.assertEqual(t["exit_reason"], "take_profit")
        self.assertEqual(t["gross_pnl"], 8.0)
        self.assertEqual(t["trading_cost"], 2.0)
        self.assertEqual(t["net_pnl"], 6.0)
        self.assertEqual(t["pnl_unit"], "currency")
        self.assertIsNone(bt["summary"]["overall"]["profit_factor"])

        # Without tick specs: must report price_points, NOT currency!
        bt_pts = run_fvg_backtest(
            ds["id"],
            direction="LONG",
            entry_mode="limit_pullback",
            entry_level="mid_50",
            reward_risk_ratio=2.0,
            save_run=False,
            db_path=self.db_path,
        )
        self.assertEqual(bt_pts["trades"][0]["net_pnl"], 4.0)
        self.assertEqual(bt_pts["trades"][0]["pnl_unit"], "price_points")

        # Real trades table MUST remain completely isolated (0 real trades!)
        self.assertFalse(get_trade_statistics()["has_data"])

        # Link backtest to M4 strategy note & export CSV
        note = create_strategy_note(
            {"raw_text": "FVG 50% 回踩策略研究", "status": "researching"},
            db_path=self.db_path,
        )
        linked = link_backtest_to_strategy(bt["run_id"], note["id"], db_path=self.db_path)
        self.assertEqual(linked["strategy_note_id"], note["id"])
        self.assertEqual(
            get_strategy_note(note["id"], db_path=self.db_path)["backtest_ref_id"],
            bt["run_id"],
        )
        csv_out = export_backtest_trades_csv(bt["run_id"], db_path=self.db_path)
        self.assertIn("take_profit", csv_out)

    def test_same_bar_sl_tp_ambiguity_and_gap_stop_loss(self):
        # Same-bar SL & TP both hit on bar 5 -> conservative rule chooses SL (102.0)
        ambig_csv = (
            "timestamp,open,high,low,close,volume\n"
            "2026-12-01 09:00:00,100,102,99,101,100\n"
            "2026-12-01 09:15:00,101,108,101,107,200\n"
            "2026-12-01 09:30:00,107,110,106,109,150\n"
            "2026-12-01 09:45:00,109,109,104,106,120\n"  # Fill at 104
            "2026-12-01 10:00:00,105,110,101,107,200\n"  # Both SL(102) and TP(108) inside [101, 110]!
        )
        ds_amb = import_ohlcv_csv(ambig_csv, symbol="MNQ", timeframe="15m", name="amb", db_path=self.db_path)["dataset"]
        bt_amb = run_fvg_backtest(ds_amb["id"], direction="LONG", save_run=False, db_path=self.db_path)
        self.assertEqual(bt_amb["summary"]["ambiguous_bar_count"], 1)
        self.assertEqual(bt_amb["trades"][0]["exit_reason"], "same_bar_ambiguous_sl")
        self.assertEqual(bt_amb["trades"][0]["exit_price"], 102.0)

        # Gap-through SL on bar 5 open=100 (< SL=102) -> exits at 100.0
        gap_csv = (
            "timestamp,open,high,low,close,volume\n"
            "2026-12-01 09:00:00,100,102,99,101,100\n"
            "2026-12-01 09:15:00,101,108,101,107,200\n"
            "2026-12-01 09:30:00,107,110,106,109,150\n"
            "2026-12-01 09:45:00,109,109,104,106,120\n"
            "2026-12-01 10:00:00,100,101,99,100,200\n"
        )
        ds_gap = import_ohlcv_csv(gap_csv, symbol="MNQ", timeframe="15m", name="gap", db_path=self.db_path)["dataset"]
        bt_gap = run_fvg_backtest(ds_gap["id"], direction="LONG", save_run=False, db_path=self.db_path)
        self.assertEqual(bt_gap["trades"][0]["exit_reason"], "gap_stop_loss")
        self.assertEqual(bt_gap["trades"][0]["exit_price"], 100.0)

    def test_web_api_ohlcv_research_and_backtest(self):
        app = create_app()
        with TestClient(app) as client:
            csv_bytes = generate_synthetic_ohlcv_csv().encode("utf-8")
            imp = client.post(
                "/api/ohlcv/import",
                data={"symbol": "MNQ", "timeframe": "15m", "name": "synth_test"},
                files={"file": ("synth.csv", csv_bytes, "text/csv")},
            )
            self.assertEqual(imp.status_code, 200)
            ds_id = imp.json()["dataset"]["id"]

            res = client.post(
                "/api/patterns/fvg/research",
                json={"dataset_id": ds_id, "lookahead_bars": 20},
            )
            self.assertEqual(res.status_code, 200)
            self.assertGreater(res.json()["total_fvg"], 0)

            bt = client.post(
                "/api/backtest/run",
                json={"dataset_id": ds_id, "reward_risk_ratio": 2.0},
            )
            self.assertEqual(bt.status_code, 200)
            run_id = bt.json()["run_id"]
            self.assertIsNotNone(get_backtest_run(run_id, db_path=self.db_path))


if __name__ == "__main__":
    unittest.main()
