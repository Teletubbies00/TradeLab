import io
import json
import os
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.database import create_session, initialize_database, open_connection
from app.services.market_feeds import PollingCsvFeed, ReplayFeed, YahooFinanceFeed
from app.services.monitor_service import (
    MonitorWorker,
    cancel_alert_rule_draft,
    confirm_alert_rule_draft,
    create_alert_rule,
    create_alert_rule_draft,
    delete_alert_rule,
    get_alert_rule,
    list_alert_history,
    list_alert_rules,
    scan_rule_once,
    update_alert_rule,
)
from app.services.ohlcv_service import import_ohlcv_csv
from app.services.telegram_service import check_telegram_status, send_telegram_message
from app.tools.monitor_tools import (
    prepare_alert_rule,
    query_alert_history,
    query_monitor_rules_and_status,
)
from app.web.app import create_app


class _FakeHttpResponse:
    def __init__(self, payload: dict, status: int = 200):
        self.status = status
        self._body = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestM6MonitorAlerts(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "m6_test.db"
        initialize_database(self.db_path, quiet=True)
        self.orig_db_env = os.environ.get("TRADELAB_DB_PATH")
        self.orig_auto_mon = os.environ.get("TRADELAB_AUTO_START_MONITOR")
        self.orig_tg_token = os.environ.get("TELEGRAM_BOT_TOKEN")
        self.orig_tg_chat = os.environ.get("TELEGRAM_CHAT_ID")
        os.environ["TRADELAB_DB_PATH"] = str(self.db_path)
        os.environ["TRADELAB_AUTO_START_MONITOR"] = "false"
        os.environ.pop("TELEGRAM_BOT_TOKEN", None)
        os.environ.pop("TELEGRAM_CHAT_ID", None)

    def tearDown(self):
        if self.orig_db_env is None:
            os.environ.pop("TRADELAB_DB_PATH", None)
        else:
            os.environ["TRADELAB_DB_PATH"] = self.orig_db_env
        if self.orig_auto_mon is None:
            os.environ.pop("TRADELAB_AUTO_START_MONITOR", None)
        else:
            os.environ["TRADELAB_AUTO_START_MONITOR"] = self.orig_auto_mon
        if self.orig_tg_token is None:
            os.environ.pop("TELEGRAM_BOT_TOKEN", None)
        else:
            os.environ["TELEGRAM_BOT_TOKEN"] = self.orig_tg_token
        if self.orig_tg_chat is None:
            os.environ.pop("TELEGRAM_CHAT_ID", None)
        else:
            os.environ["TELEGRAM_CHAT_ID"] = self.orig_tg_chat
        self.temp_dir.cleanup()

    def _import_fvg_replay_dataset(self) -> int:
        # Bars 1..3 form a Bullish FVG: bar1 high=102, bar3 low=105 (gap 102..105)
        csv_text = (
            "timestamp,open,high,low,close,volume\n"
            "2026-12-01 09:00:00,100,102,99,101,100\n"
            "2026-12-01 09:15:00,101,107,101,106,200\n"
            "2026-12-01 09:30:00,106,109,105,108,150\n"
            "2026-12-01 09:45:00,108,109,106,107,120\n"
            "2026-12-01 10:00:00,107,108,100,101,180\n"
        )
        res = import_ohlcv_csv(
            csv_text,
            symbol="MNQ",
            timeframe="15m",
            name="replay_test.csv",
            source="synthetic",
            db_path=self.db_path,
        )
        return int(res["dataset"]["id"])

    def test_rule_crud_and_enable_disable(self):
        ds_id = self._import_fvg_replay_dataset()
        rule = create_alert_rule(
            name="MNQ 15m 多頭 FVG",
            symbol="MNQ",
            timeframe="15m",
            feed_type="replay",
            source_ref=str(ds_id),
            direction="LONG",
            min_size=1.0,
            poll_interval_seconds=30,
            notify_channel="simulated",
            db_path=self.db_path,
        )
        self.assertEqual(rule["symbol"], "MNQ")
        self.assertTrue(rule["enabled"])

        rules = list_alert_rules(db_path=self.db_path)
        self.assertEqual(len(rules), 1)

        updated = update_alert_rule(rule["id"], {"enabled": False, "min_size": 2.5}, db_path=self.db_path)
        self.assertFalse(updated["enabled"])
        self.assertEqual(updated["min_size"], 2.5)
        self.assertEqual(len(list_alert_rules(enabled_only=True, db_path=self.db_path)), 0)

        self.assertTrue(delete_alert_rule(rule["id"], db_path=self.db_path))
        self.assertIsNone(get_alert_rule(rule["id"], db_path=self.db_path))

    def test_replay_feed_fvg_detection_and_deduplication_across_restart(self):
        ds_id = self._import_fvg_replay_dataset()
        rule = create_alert_rule(
            name="MNQ 回放測試",
            symbol="MNQ",
            timeframe="15m",
            feed_type="replay",
            source_ref=str(ds_id),
            direction="LONG",
            notify_channel="telegram",
            replay_cursor=3,
            db_path=self.db_path,
        )
        # First scan at cursor=3: 3 closed bars -> detects Bullish FVG, simulated status
        scan1 = scan_rule_once(rule["id"], advance_replay=False, db_path=self.db_path)
        self.assertTrue(scan1["ok"])
        self.assertEqual(len(scan1["new_alerts"]), 1)
        alert = scan1["new_alerts"][0]
        self.assertEqual(alert["status"], "simulated")
        self.assertTrue(alert["is_replay"])
        self.assertTrue(alert["is_synthetic"])
        self.assertEqual(alert["fvg_lower"], 102.0)
        self.assertEqual(alert["fvg_upper"], 105.0)

        # Second scan (simulating container restart / repeated poll) must NOT duplicate alert
        scan2 = scan_rule_once(rule["id"], advance_replay=True, db_path=self.db_path)
        self.assertTrue(scan2["ok"])
        self.assertEqual(len(scan2["new_alerts"]), 0)

        history = list_alert_history(rule_id=rule["id"], db_path=self.db_path)
        self.assertEqual(len(history), 1)

    def test_polling_csv_unclosed_exclusion_baseline_and_new_bar_alert(self):
        csv_path = Path(self.temp_dir.name) / "live_mnq.csv"
        # Start with 4 rows: 3 closed + 1 unclosed (excluded by PollingCsvFeed)
        csv_path.write_text(
            "timestamp,open,high,low,close,volume\n"
            "2026-12-01 09:00:00,100,102,99,101,100\n"
            "2026-12-01 09:15:00,101,103,100,102,100\n"
            "2026-12-01 09:30:00,102,104,101,103,100\n"
            "2026-12-01 09:45:00,103,115,103,114,100\n",
            encoding="utf-8",
        )
        feed = PollingCsvFeed()
        res_initial = feed.fetch_closed_bars(
            symbol="MNQ", timeframe="15m", source_ref=str(csv_path)
        )
        self.assertEqual(res_initial.status, "ok")
        # Last bar (09:45) excluded as unclosed!
        self.assertEqual(len(res_initial.bars), 3)
        self.assertEqual(res_initial.bars[-1]["timestamp"], "2026-12-01 09:30:00")

        rule = create_alert_rule(
            name="CSV 監控",
            symbol="MNQ",
            timeframe="15m",
            feed_type="polling_csv",
            source_ref=str(csv_path),
            direction="LONG",
            notify_channel="simulated",
            db_path=self.db_path,
        )
        # First scan sets baseline without flooding
        s1 = scan_rule_once(rule["id"], db_path=self.db_path)
        self.assertEqual(s1["status"], "baseline_set")
        self.assertEqual(len(s1["new_alerts"]), 0)

        # Append 2 more rows: now 09:45 (high=115, low=103) and 10:00 (low=110) are closed;
        # plus 10:15 (unclosed) at the tail -> Bullish FVG between 09:30 high=104 and 10:00 low=110!
        csv_path.write_text(
            "timestamp,open,high,low,close,volume\n"
            "2026-12-01 09:00:00,100,102,99,101,100\n"
            "2026-12-01 09:15:00,101,103,100,102,100\n"
            "2026-12-01 09:30:00,102,104,101,103,100\n"
            "2026-12-01 09:45:00,103,115,103,114,100\n"
            "2026-12-01 10:00:00,111,116,110,115,100\n"
            "2026-12-01 10:15:00,115,120,114,119,100\n",
            encoding="utf-8",
        )
        s2 = scan_rule_once(rule["id"], db_path=self.db_path)
        self.assertEqual(s2["status"], "ok")
        self.assertEqual(len(s2["new_alerts"]), 1)
        self.assertEqual(s2["new_alerts"][0]["formed_time"], "2026-12-01 10:00:00")

    def test_yahoo_finance_feed_mock_and_error_handling(self):
        sample_chart = {
            "chart": {
                "result": [
                    {
                        "timestamp": [1700000000, 1700000900, 1700001800, 1700002700],
                        "indicators": {
                            "quote": [
                                {
                                    "open": [100.0, 101.0, 106.0, 108.0],
                                    "high": [102.0, 107.0, 109.0, 110.0],
                                    "low": [99.0, 101.0, 105.0, 107.0],
                                    "close": [101.0, 106.0, 108.0, 109.0],
                                    "volume": [10, 20, 30, 40],
                                }
                            ]
                        },
                    }
                ]
            }
        }
        feed = YahooFinanceFeed()
        with patch("urllib.request.urlopen", return_value=_FakeHttpResponse(sample_chart)):
            res = feed.fetch_closed_bars(symbol="MNQ", timeframe="15m")
        self.assertEqual(res.status, "ok")
        # Last bar excluded as potentially unclosed
        self.assertEqual(len(res.bars), 3)

        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("network down")):
            err_res = feed.fetch_closed_bars(symbol="MNQ", timeframe="15m")
        self.assertEqual(err_res.status, "error")
        self.assertIn("Yahoo Finance", err_res.error)

    def test_telegram_status_send_redaction_and_delivery_unknown(self):
        # Unconfigured -> simulated
        status_unconf = check_telegram_status()
        self.assertFalse(status_unconf["configured"])
        sim_res = send_telegram_message("hello")
        self.assertEqual(sim_res["status"], "simulated")

        # Configured -> sent / failed / delivery_unknown, never leaking token
        secret_token = "123456:ABC-SECRET-TOKEN-XYZ"
        os.environ["TELEGRAM_BOT_TOKEN"] = secret_token
        os.environ["TELEGRAM_CHAT_ID"] = "987654321"
        status_conf = check_telegram_status()
        self.assertTrue(status_conf["configured"])
        self.assertNotIn(secret_token, json.dumps(status_conf))

        with patch("urllib.request.urlopen", return_value=_FakeHttpResponse({"ok": True})):
            ok_res = send_telegram_message("FVG test")
        self.assertEqual(ok_res["status"], "sent")

        with patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")):
            unk_res = send_telegram_message("FVG timeout")
        self.assertEqual(unk_res["status"], "delivery_unknown")
        self.assertNotIn(secret_token, json.dumps(unk_res))

        http_err = urllib.error.HTTPError(
            url=f"https://api.telegram.org/bot{secret_token}/sendMessage",
            code=401,
            msg="Unauthorized",
            hdrs=None,
            fp=io.BytesIO(b"Unauthorized"),
        )
        with patch("urllib.request.urlopen", side_effect=http_err):
            fail_res = send_telegram_message("FVG fail")
        self.assertEqual(fail_res["status"], "failed")
        self.assertNotIn(secret_token, fail_res["error"])

    def test_background_worker_runs_without_browser(self):
        csv_path = Path(self.temp_dir.name) / "worker.csv"
        csv_path.write_text(
            "timestamp,open,high,low,close,volume\n"
            "2026-12-01 09:00:00,100,102,99,101,100\n"
            "2026-12-01 09:15:00,101,103,100,102,100\n"
            "2026-12-01 09:30:00,102,104,101,103,100\n"
            "2026-12-01 09:45:00,103,105,102,104,100\n",
            encoding="utf-8",
        )
        rule = create_alert_rule(
            name="背景執行測試",
            symbol="MNQ",
            timeframe="15m",
            feed_type="polling_csv",
            source_ref=str(csv_path),
            poll_interval_seconds=5,
            notify_channel="simulated",
            db_path=self.db_path,
        )
        worker = MonitorWorker(db_path=self.db_path, tick_seconds=0.1)
        self.assertTrue(worker.start())
        time.sleep(0.35)
        self.assertTrue(worker.is_running())
        worker.stop(timeout=2.0)
        self.assertFalse(worker.is_running())
        updated = get_alert_rule(rule["id"], db_path=self.db_path)
        self.assertEqual(updated["last_status"], "baseline_set")

    def test_alert_rule_draft_guardrail_and_session_isolation(self):
        s1 = create_session("Session 1", db_path=self.db_path)
        s2 = create_session("Session 2", db_path=self.db_path)

        # Tool call only creates a draft, NOT a formal rule
        tool_res = prepare_alert_rule(
            symbol="MNQ",
            timeframe="15m",
            direction="LONG",
            _context={
                "session_id": s1["id"],
                "db_path": self.db_path,
                "raw_user_input": "幫我監控 MNQ 15 分 K 的多頭 FVG",
            },
        )
        self.assertEqual(tool_res["status"], "pending")
        self.assertIn("draft_id", tool_res)
        self.assertEqual(len(list_alert_rules(db_path=self.db_path)), 0)

        # Cross-session confirmation must fail
        with self.assertRaises(LookupError):
            confirm_alert_rule_draft(
                session_id=s2["id"],
                draft_id=tool_res["draft_id"],
                db_path=self.db_path,
            )

        # Valid confirmation creates rule once; duplicate confirmation fails
        confirmed = confirm_alert_rule_draft(
            session_id=s1["id"],
            draft_id=tool_res["draft_id"],
            db_path=self.db_path,
        )
        self.assertEqual(confirmed["rule"]["symbol"], "MNQ")
        self.assertEqual(len(list_alert_rules(db_path=self.db_path)), 1)

        with self.assertRaises(ValueError):
            confirm_alert_rule_draft(
                session_id=s1["id"],
                draft_id=tool_res["draft_id"],
                db_path=self.db_path,
            )

        # Cancel draft path
        d2 = create_alert_rule_draft(
            session_id=s1["id"],
            raw_text="cancel test",
            name="Cancel Rule",
            symbol="MGC",
            db_path=self.db_path,
        )
        cancelled = cancel_alert_rule_draft(
            session_id=s1["id"], draft_id=d2["draft_id"], db_path=self.db_path
        )
        self.assertEqual(cancelled["status"], "cancelled")

    def test_monitor_api_endpoints(self):
        ds_id = self._import_fvg_replay_dataset()
        app = create_app()
        with TestClient(app) as client:
            st = client.get("/api/monitor/status")
            self.assertEqual(st.status_code, 200)
            self.assertEqual(st.json()["total_rules"], 0)

            created = client.post(
                "/api/monitor/rules",
                json={
                    "name": "API 回放規則",
                    "symbol": "MNQ",
                    "timeframe": "15m",
                    "feed_type": "replay",
                    "source_ref": str(ds_id),
                    "direction": "LONG",
                    "notify_channel": "simulated",
                },
            )
            self.assertEqual(created.status_code, 200)
            rule_id = created.json()["id"]

            scan = client.post(f"/api/monitor/rules/{rule_id}/scan?advance_replay=false")
            self.assertEqual(scan.status_code, 200)
            self.assertEqual(len(scan.json()["new_alerts"]), 1)

            alerts = client.get("/api/monitor/alerts")
            self.assertEqual(alerts.status_code, 200)
            self.assertEqual(alerts.json()["count"], 1)

            test_alert = client.post("/api/monitor/test-alert", json={"force_simulated": True})
            self.assertEqual(test_alert.status_code, 200)
            self.assertEqual(test_alert.json()["status"], "simulated")

            # Agent tools read back via context
            q_rules = query_monitor_rules_and_status(_context={"db_path": self.db_path})
            self.assertEqual(q_rules["count"], 1)
            q_hist = query_alert_history(_context={"db_path": self.db_path})
            self.assertEqual(q_hist["count"], 1)


if __name__ == "__main__":
    unittest.main()
