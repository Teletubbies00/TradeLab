import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.database import create_session, initialize_database
from app.services.analytics_service import get_dashboard_data
from app.services.journal_service import create_journal
from app.services.strategy_service import (
    cancel_strategy_draft,
    confirm_strategy_draft,
    create_strategy_draft,
    create_strategy_note,
    delete_strategy_note,
    get_strategy_note,
    list_session_strategy_drafts,
    list_strategy_notes,
    update_strategy_note,
)
from app.services.trade_service import import_csv_content
from app.tools.strategy_tools import get_strategy_note_detail, query_strategy_notes
from app.web.app import create_app


class TestM4StrategyAndDashboard(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "m4_test.db"
        self.env_patch = patch.dict(
            os.environ,
            {"TRADELAB_DB_PATH": str(self.db_path)},
        )
        self.env_patch.start()
        initialize_database(self.db_path, quiet=True)

    def tearDown(self):
        self.env_patch.stop()
        self.temp_dir.cleanup()

    def test_strategy_draft_guardrails_isolation_and_update_flow(self):
        s1 = create_session("S1", db_path=self.db_path)["id"]
        s2 = create_session("S2", db_path=self.db_path)["id"]

        draft = create_strategy_draft(
            s1,
            {
                "note_type": "hypothesis",
                "title": "FVG 搭配市場結構假設",
                "symbol": "MNQ",
                "strategy_name": "FVG 回踩",
                "raw_text": "我發現 FVG 回踩如果搭配市場結構，可能比單純使用 FVG 更有效，但目前還沒有回測。",
                "hypothesis": "FVG 回踩搭配市場結構可提升勝率",
                "status": "pending_validation",
                "tags": ["FVG", "市場結構"],
            },
            db_path=self.db_path,
        )
        did = draft["draft_id"]

        # Must NOT write to strategy_notes before confirmation
        self.assertEqual(list_strategy_notes(db_path=self.db_path)["total"], 0)
        self.assertEqual(len(list_session_strategy_drafts(s1, db_path=self.db_path)), 1)
        self.assertEqual(len(list_session_strategy_drafts(s2, db_path=self.db_path)), 0)

        # Cross-session confirmation rejected
        with self.assertRaises(PermissionError):
            confirm_strategy_draft(did, s2, db_path=self.db_path)

        # Valid confirmation
        c1 = confirm_strategy_draft(did, s1, db_path=self.db_path)
        self.assertFalse(c1["already_confirmed"])
        note_id = c1["note"]["id"]
        self.assertEqual(c1["note"]["status"], "pending_validation")

        # Duplicate confirmation prevented
        c2 = confirm_strategy_draft(did, s1, db_path=self.db_path)
        self.assertTrue(c2["already_confirmed"])
        self.assertEqual(list_strategy_notes(db_path=self.db_path)["total"], 1)

        # Cancelled draft cannot be confirmed
        d2 = create_strategy_draft(
            s1,
            {"raw_text": "待取消研究想法"},
            db_path=self.db_path,
        )["draft_id"]
        cancel_strategy_draft(d2, s1, db_path=self.db_path)
        with self.assertRaises(ValueError):
            confirm_strategy_draft(d2, s1, db_path=self.db_path)

        # Update draft flow
        upd_draft = create_strategy_draft(
            s1,
            {
                "research_result": "初步樣本觀察待回測",
                "evidence_limitations": "尚無歷史 OHLCV 回測證據",
                "status": "researching",
            },
            action_type="update",
            target_note_id=note_id,
            db_path=self.db_path,
        )
        c_upd = confirm_strategy_draft(upd_draft["draft_id"], s1, db_path=self.db_path)
        self.assertEqual(c_upd["note"]["id"], note_id)
        self.assertEqual(c_upd["note"]["status"], "researching")
        self.assertEqual(c_upd["note"]["research_result"], "初步樣本觀察待回測")

    def test_strategy_crud_search_and_non_fabrication(self):
        n1 = create_strategy_note(
            {
                "note_type": "strategy",
                "title": "FVG 回踩策略",
                "symbol": "MNQ",
                "strategy_name": "Fair Value Gap",
                "raw_text": "FVG 缺口回踩進場",
                "tags": ["FVG", "MNQ"],
                "status": "completed",
                "research_result": "僅完成整理，尚未回測",
                "evidence_limitations": "樣本不足",
            },
            db_path=self.db_path,
        )
        self.assertEqual(query_strategy_notes(keyword="FVG")["total"], 1)
        self.assertEqual(query_strategy_notes(keyword="不存在的策略XYZ")["total"], 0)
        self.assertFalse(get_strategy_note_detail(9999)["found"])
        self.assertTrue(get_strategy_note_detail(n1["id"])["found"])

        updated = update_strategy_note(
            n1["id"],
            {"status": "archived"},
            db_path=self.db_path,
        )
        self.assertEqual(updated["status"], "archived")
        self.assertTrue(delete_strategy_note(n1["id"], db_path=self.db_path))
        self.assertIsNone(get_strategy_note(n1["id"], db_path=self.db_path))

    def test_dashboard_data_consistency_empty_no_loss_and_unlinked_journals(self):
        # Empty state
        empty_dash = get_dashboard_data(db_path=self.db_path)
        self.assertFalse(empty_dash["trade_summary"]["has_data"])
        self.assertEqual(empty_dash["equity_curve"], [])
        self.assertEqual(empty_dash["strategy_summary"]["total"], 0)

        # Two winning trades (no losses) + 1 unlinked journal + 2 strategy notes
        import_csv_content(
            "symbol,side,entry_time,exit_time,quantity,entry_price,exit_price,net_pnl,notes\n"
            "MNQ,LONG,2026-11-20 21:30:00,2026-11-20 21:45:00,2,25000,25025,95,s\n"
            "MGC,SHORT,2026-11-20 22:00:00,2026-11-20 22:15:00,1,4100,4095,48,s\n",
            db_path=self.db_path,
        )
        create_journal(
            {
                "raw_text": "FOMO 提前進場，未關聯交易",
                "symbol": "MNQ",
                "emotion_state": "FOMO",
                "followed_rules": "no",
                "mistakes": ["提前進場"],
                "trade_ids": [],
            },
            db_path=self.db_path,
        )
        create_strategy_note(
            {"raw_text": "假設 A", "status": "pending_validation"},
            db_path=self.db_path,
        )
        create_strategy_note(
            {"raw_text": "研究 B", "status": "completed"},
            db_path=self.db_path,
        )

        dash = get_dashboard_data(db_path=self.db_path)
        self.assertEqual(dash["trade_summary"]["total"], 2)
        self.assertEqual(dash["trade_summary"]["total_net_pnl"], 143.0)
        self.assertEqual(dash["trade_summary"]["avg_win"], 71.5)
        self.assertIsNone(dash["trade_summary"]["profit_factor"])
        self.assertEqual(len(dash["equity_curve"]), 2)
        self.assertEqual(dash["equity_curve"][1]["cum_pnl"], 143.0)
        self.assertEqual(dash["behavior_summary"]["total_journals"], 1)
        self.assertEqual(dash["behavior_summary"]["linked_trades_count"], 0)
        self.assertEqual(dash["strategy_summary"]["total"], 2)
        self.assertEqual(dash["strategy_summary"]["pending_validation"], 1)
        self.assertEqual(dash["strategy_summary"]["completed"], 1)

    def test_web_api_strategy_draft_stream_and_dashboard(self):
        app = create_app()
        with TestClient(app) as client:
            sid = client.post("/api/sessions", json={"title": "M4 測試"}).json()["id"]
            raw_msg = "我發現 FVG 回踩如果搭配市場結構可能更有效，但還沒回測。"

            def mock_chat(messages, tools=None, config=None):
                if any(m["role"] == "tool" for m in messages):
                    return {"message": {"role": "assistant", "content": "已產生策略草稿。"}}
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "prepare_strategy_note",
                                    "arguments": {
                                        "raw_text": "改寫",
                                        "note_type": "hypothesis",
                                        "strategy_name": "FVG",
                                        "status": "pending_validation",
                                    },
                                }
                            }
                        ],
                    }
                }

            with patch("app.agent.call_ollama", side_effect=mock_chat):
                res = client.post(
                    f"/api/sessions/{sid}/chat/stream",
                    json={"message": raw_msg},
                )
            self.assertEqual(res.status_code, 200)
            msgs = client.get(f"/api/sessions/{sid}/messages").json()
            self.assertEqual(len(msgs["pending_strategy_drafts"]), 1)
            draft = msgs["pending_strategy_drafts"][0]
            self.assertEqual(draft["draft"]["raw_text"], raw_msg)

            conf = client.post(
                f"/api/sessions/{sid}/strategy-drafts/{draft['draft_id']}/confirm",
                json={"tags": ["FVG"]},
            )
            self.assertEqual(conf.status_code, 200)
            self.assertEqual(conf.json()["note"]["tags"], ["FVG"])

            dash_res = client.get("/api/dashboard")
            self.assertEqual(dash_res.status_code, 200)
            self.assertEqual(dash_res.json()["strategy_summary"]["total"], 1)


if __name__ == "__main__":
    unittest.main()
