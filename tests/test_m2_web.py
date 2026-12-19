import asyncio
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.database import initialize_database, open_connection
from app.web.app import create_app


VALID_CSV = (
    "symbol,side,entry_time,exit_time,quantity,entry_price,exit_price,net_pnl,notes\n"
    "MNQ,LONG,2026-11-20 21:30:00,2026-11-20 21:45:00,2,25000,25025,95,synthetic\n"
    "MGC,SHORT,2026-11-21 10:00:00,2026-11-21 10:15:00,1,4100,4095,48,synthetic\n"
)


class TestM2WebAPI(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "web_test.db"
        self.env_patch = patch.dict(
            os.environ,
            {"TRADELAB_DB_PATH": str(self.db_path)},
        )
        self.env_patch.start()
        initialize_database(self.db_path, quiet=True)
        self.app = create_app()
        self.client_ctx = TestClient(self.app)
        self.client = self.client_ctx.__enter__()

    def tearDown(self):
        self.client_ctx.__exit__(None, None, None)
        self.env_patch.stop()
        self.temp_dir.cleanup()

    def test_health_and_system_status(self):
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "ok")

        with patch(
            "app.web.app._check_ollama_status",
            return_value=(True, True, None),
        ):
            status = self.client.get("/api/system/status")
        self.assertEqual(status.status_code, 200)
        body = status.json()
        self.assertEqual(body["status"], "ok")
        self.assertTrue(body["ollama_connected"])
        self.assertTrue(body["model_available"])
        self.assertTrue(body["db_connected"])

        with patch(
            "app.web.app._check_ollama_status",
            return_value=(False, False, "無法連線"),
        ):
            degraded = self.client.get("/api/system/status")
        self.assertEqual(degraded.status_code, 200)
        self.assertEqual(degraded.json()["status"], "degraded")

    def test_session_crud_and_isolation(self):
        s1 = self.client.post("/api/sessions", json={"title": "對話A"}).json()
        s2 = self.client.post("/api/sessions", json={"title": "對話B"}).json()

        listed = self.client.get("/api/sessions").json()
        self.assertEqual({s["id"] for s in listed}, {s1["id"], s2["id"]})

        renamed = self.client.patch(
            f"/api/sessions/{s1['id']}",
            json={"title": "對話A-更新"},
        )
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.json()["title"], "對話A-更新")

        with patch(
            "app.agent.call_ollama",
            return_value={"message": {"role": "assistant", "content": "回覆A"}},
        ):
            chat_res = self.client.post(
                f"/api/sessions/{s1['id']}/chat",
                json={"message": "問題A"},
            )
        self.assertEqual(chat_res.status_code, 200)
        self.assertEqual(chat_res.json()["answer"], "回覆A")

        msgs_s1 = self.client.get(f"/api/sessions/{s1['id']}/messages").json()["messages"]
        msgs_s2 = self.client.get(f"/api/sessions/{s2['id']}/messages").json()["messages"]
        self.assertEqual(len(msgs_s1), 2)
        self.assertEqual(len(msgs_s2), 0)

        deleted = self.client.delete(f"/api/sessions/{s1['id']}")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(
            self.client.get(f"/api/sessions/{s1['id']}/messages").status_code,
            404,
        )

    def test_same_session_concurrency_protection(self):
        session = self.client.post("/api/sessions", json={"title": "併發測試"}).json()
        sid = session["id"]
        # Simulate an active in-flight lock for this session
        self.app.state.session_locks[sid] = asyncio.Lock()

        async def _acquire_and_test():
            await self.app.state.session_locks[sid].acquire()

        asyncio.run(_acquire_and_test())
        try:
            res = self.client.post(
                f"/api/sessions/{sid}/chat",
                json={"message": "同時送出"},
            )
            self.assertEqual(res.status_code, 409)
        finally:
            self.app.state.session_locks[sid].release()

    def test_csv_preview_import_duplicate_and_invalid(self):
        # Preview must NOT write to DB
        preview = self.client.post(
            "/api/trades/preview",
            files={"file": ("trades.csv", VALID_CSV.encode("utf-8"), "text/csv")},
        )
        self.assertEqual(preview.status_code, 200)
        p_json = preview.json()
        self.assertEqual(p_json["total_rows"], 2)
        self.assertEqual(p_json["new_rows"], 2)
        self.assertEqual(p_json["duplicate_rows"], 0)

        with open_connection(self.db_path) as conn:
            count_after_preview = conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0]
        self.assertEqual(count_after_preview, 0)

        # First import
        imp1 = self.client.post(
            "/api/trades/import",
            files={"file": ("trades.csv", VALID_CSV.encode("utf-8"), "text/csv")},
        )
        self.assertEqual(imp1.status_code, 200)
        self.assertEqual(imp1.json()["inserted"], 2)
        self.assertEqual(imp1.json()["skipped_duplicates"], 0)

        # Second import (duplicate)
        imp2 = self.client.post(
            "/api/trades/import",
            files={"file": ("trades.csv", VALID_CSV.encode("utf-8"), "text/csv")},
        )
        self.assertEqual(imp2.status_code, 200)
        self.assertEqual(imp2.json()["inserted"], 0)
        self.assertEqual(imp2.json()["skipped_duplicates"], 2)

        # Invalid CSV
        bad_csv = "symbol,side\nMNQ,LONG\n"
        bad_res = self.client.post(
            "/api/trades/import",
            files={"file": ("bad.csv", bad_csv.encode("utf-8"), "text/csv")},
        )
        self.assertEqual(bad_res.status_code, 400)

    def test_trades_filter_sort_and_pagination(self):
        self.client.post(
            "/api/trades/import",
            files={"file": ("trades.csv", VALID_CSV.encode("utf-8"), "text/csv")},
        )

        all_res = self.client.get("/api/trades?page=1&page_size=1")
        self.assertEqual(all_res.status_code, 200)
        self.assertEqual(all_res.json()["total"], 2)
        self.assertEqual(all_res.json()["total_pages"], 2)
        self.assertEqual(len(all_res.json()["items"]), 1)

        mnq_res = self.client.get("/api/trades?symbol=MNQ&side=LONG")
        self.assertEqual(mnq_res.status_code, 200)
        self.assertEqual(mnq_res.json()["total"], 1)
        self.assertEqual(mnq_res.json()["items"][0]["symbol"], "MNQ")

        # Invalid sort_by must be rejected by allowlist
        bad_sort = self.client.get("/api/trades?sort_by=net_pnl;DROP TABLE trades")
        self.assertEqual(bad_sort.status_code, 400)

    def test_ollama_error_handling_and_input_validation(self):
        sid = self.client.post("/api/sessions", json={"title": "錯誤測試"}).json()["id"]

        with patch(
            "app.agent.call_ollama",
            side_effect=urllib.error.URLError("connection refused"),
        ):
            r_offline = self.client.post(
                f"/api/sessions/{sid}/chat",
                json={"message": "哈囉"},
            )
        self.assertEqual(r_offline.status_code, 503)

        with patch(
            "app.agent.call_ollama",
            side_effect=TimeoutError("timed out"),
        ):
            r_timeout = self.client.post(
                f"/api/sessions/{sid}/chat",
                json={"message": "哈囉"},
            )
        self.assertEqual(r_timeout.status_code, 504)

        # Invalid empty message / empty rename
        self.assertEqual(
            self.client.post(f"/api/sessions/{sid}/chat", json={"message": "   "}).status_code,
            422,
        )
        self.assertEqual(
            self.client.patch(f"/api/sessions/{sid}", json={"title": "  "}).status_code,
            422,
        )

    def test_local_origin_guardrail_blocks_cross_origin_writes(self):
        res_evil = self.client.post(
            "/api/sessions",
            json={"title": "跨站測試"},
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(res_evil.status_code, 403)

        res_local = self.client.post(
            "/api/sessions",
            json={"title": "本機測試"},
            headers={"Origin": "http://127.0.0.1:8000"},
        )
        self.assertEqual(res_local.status_code, 201)


if __name__ == "__main__":
    unittest.main()
