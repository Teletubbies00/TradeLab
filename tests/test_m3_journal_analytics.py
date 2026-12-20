import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.agent import execute_agent
from app.database import create_session, initialize_database, open_connection
from app.services.analytics_service import (
    analyze_journal_behavior,
    build_diagnosis_context,
    compute_trade_metrics,
    get_performance_analysis,
)
from app.services.journal_service import (
    cancel_journal_draft,
    confirm_journal_draft,
    create_journal,
    create_journal_draft,
    delete_journal,
    get_journal,
    list_journals,
    list_session_drafts,
    update_journal,
)
from app.services.trade_service import import_csv_content
from app.web.app import create_app


SYNTHETIC_TRADES_CSV = (
    "symbol,side,entry_time,exit_time,quantity,entry_price,exit_price,net_pnl,notes\n"
    "MNQ,LONG,2026-12-01 09:30:00,2026-12-01 09:45:00,1,21000,21020,100,t1\n"
    "MNQ,LONG,2026-12-01 10:15:00,2026-12-01 10:30:00,1,21010,20990,-60,t2\n"
    "MNQ,SHORT,2026-12-01 11:00:00,2026-12-01 11:20:00,1,21030,21050,-40,t3\n"
    "MGC,LONG,2026-12-02 14:00:00,2026-12-02 14:30:00,1,2700,2715,150,t4\n"
    "MGC,SHORT,2026-12-02 15:00:00,2026-12-02 15:10:00,1,2710,2710,0,t5\n"
)


class TestM3JournalsAndAnalytics(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "m3_test.db"
        self.env_patch = patch.dict(
            os.environ,
            {"TRADELAB_DB_PATH": str(self.db_path)},
        )
        self.env_patch.start()
        initialize_database(self.db_path, quiet=True)
        import_csv_content(SYNTHETIC_TRADES_CSV, db_path=self.db_path)

    def tearDown(self):
        self.env_patch.stop()
        self.temp_dir.cleanup()

    def test_draft_does_not_write_until_confirmed_and_prevents_duplicates(self):
        s1 = create_session("S1", db_path=self.db_path)["id"]
        s2 = create_session("S2", db_path=self.db_path)["id"]

        draft_res = create_journal_draft(
            s1,
            {
                "journal_type": "single_trade",
                "journal_date": "2026-12-01",
                "raw_text": "FVG 回踩進場，照規則執行。",
                "summary": "依 FVG 規則進場",
                "symbol": "MNQ",
                "strategy_name": "FVG",
                "followed_rules": "yes",
                "trade_ids": [1],
            },
            db_path=self.db_path,
        )
        draft_id = draft_res["draft_id"]

        # Draft must not appear in confirmed trade_journals
        self.assertEqual(list_journals(db_path=self.db_path)["total"], 0)
        # Session isolation for pending drafts
        self.assertEqual(len(list_session_drafts(s1, db_path=self.db_path)), 1)
        self.assertEqual(len(list_session_drafts(s2, db_path=self.db_path)), 0)

        # Unauthorized confirmation from S2 must fail
        with self.assertRaises(PermissionError):
            confirm_journal_draft(draft_id, s2, db_path=self.db_path)

        # Valid confirmation from S1
        c1 = confirm_journal_draft(
            draft_id,
            s1,
            overrides={"tags": ["紀律", "FVG"]},
            db_path=self.db_path,
        )
        self.assertFalse(c1["already_confirmed"])
        self.assertEqual(c1["journal"]["raw_text"], "FVG 回踩進場，照規則執行。")
        self.assertEqual(c1["journal"]["trade_ids"], [1])

        # Duplicate confirmation must NOT create a second journal
        c2 = confirm_journal_draft(draft_id, s1, db_path=self.db_path)
        self.assertTrue(c2["already_confirmed"])
        self.assertEqual(c2["journal"]["id"], c1["journal"]["id"])
        self.assertEqual(list_journals(db_path=self.db_path)["total"], 1)

        # Cancelled draft cannot be confirmed
        d2 = create_journal_draft(
            s1,
            {"raw_text": "待取消草稿"},
            db_path=self.db_path,
        )["draft_id"]
        cancel_journal_draft(d2, s1, db_path=self.db_path)
        with self.assertRaises(ValueError):
            confirm_journal_draft(d2, s1, db_path=self.db_path)

    def test_journal_crud_multi_trade_links_and_invalid_trade_id_atomicity(self):
        # Invalid trade_id must fail atomically without creating journal
        with self.assertRaises(ValueError):
            create_journal(
                {
                    "raw_text": "無效交易關聯測試",
                    "trade_ids": [1, 9999],
                },
                db_path=self.db_path,
            )
        self.assertEqual(list_journals(db_path=self.db_path)["total"], 0)

        # Create daily journal linked to multiple trades [2, 3]
        created = create_journal(
            {
                "journal_type": "daily",
                "journal_date": "2026-12-01",
                "raw_text": "今天後面兩筆連續虧損，有報復性交易。",
                "summary": "連虧後報復性交易",
                "symbol": "MNQ",
                "followed_rules": "no",
                "mistakes": ["報復性交易", "未等訊號"],
                "tags": ["檢討"],
                "trade_ids": [2, 3],
            },
            db_path=self.db_path,
        )
        self.assertEqual(created["trade_ids"], [2, 3])
        self.assertEqual(created["followed_rules"], "no")

        # Update journal and verify raw_text preserved
        updated = update_journal(
            created["id"],
            {"reflection": "虧損兩筆後強制休息", "trade_ids": [2]},
            db_path=self.db_path,
        )
        self.assertEqual(updated["trade_ids"], [2])
        self.assertEqual(updated["reflection"], "虧損兩筆後強制休息")
        self.assertEqual(updated["raw_text"], "今天後面兩筆連續虧損，有報復性交易。")

        self.assertTrue(delete_journal(created["id"], db_path=self.db_path))
        self.assertIsNone(get_journal(created["id"], db_path=self.db_path))

    def test_objective_metrics_ground_truth_and_boundaries(self):
        # Ground Truth for SYNTHETIC_TRADES_CSV:
        # pnls in exit_time order: [100, -60, -40, 150, 0]
        # total=5, wins=2 (100, 150), losses=2 (-60, -40), breakeven=1 (0)
        # win_rate = 2/5*100 = 40.0
        # total_net_pnl = 150.0, gross_profit = 250.0, gross_loss = -100.0
        # avg_win = 125.0, avg_loss = -50.0, expectancy = 30.0, profit_factor = 2.5
        # cum curve: 100 (peak 100, dd 0) -> 40 (dd 60) -> 0 (dd 100) -> 150 (peak 150, dd 0) -> 150 (dd 0)
        # max_drawdown = 100.0, max_consec_wins = 1, max_consec_losses = 2
        perf = get_performance_analysis(
            custom_sessions=[{"name": "早盤", "start_hour": 9, "end_hour": 11}],
            db_path=self.db_path,
        )
        o = perf["overall"]
        self.assertEqual(o["total"], 5)
        self.assertEqual(o["wins"], 2)
        self.assertEqual(o["losses"], 2)
        self.assertEqual(o["breakeven"], 1)
        self.assertEqual(o["win_rate"], 40.0)
        self.assertEqual(o["total_net_pnl"], 150.0)
        self.assertEqual(o["gross_profit"], 250.0)
        self.assertEqual(o["gross_loss"], -100.0)
        self.assertEqual(o["avg_win"], 125.0)
        self.assertEqual(o["avg_loss"], -50.0)
        self.assertEqual(o["expectancy"], 30.0)
        self.assertEqual(o["profit_factor"], 2.5)
        self.assertEqual(o["max_drawdown"], 100.0)
        self.assertEqual(o["max_consecutive_wins"], 1)
        self.assertEqual(o["max_consecutive_losses"], 2)

        # Custom session 09:00-11:59 includes t1, t2, t3 (100 - 60 - 40 = 0)
        self.assertEqual(perf["by_custom_session"]["早盤"]["total"], 3)
        self.assertEqual(perf["by_custom_session"]["早盤"]["total_net_pnl"], 0.0)

        # Boundary: all wins -> profit_factor is None (valid JSON, no Infinity/NaN)
        all_wins = compute_trade_metrics(
            [{"id": 1, "exit_time": "2026-12-01 09:00:00", "net_pnl": 50.0}]
        )
        self.assertIsNone(all_wins["profit_factor"])
        json.dumps(all_wins, allow_nan=False)

        # Boundary: all losses
        all_losses = compute_trade_metrics(
            [{"id": 1, "exit_time": "2026-12-01 09:00:00", "net_pnl": -50.0}]
        )
        self.assertEqual(all_losses["profit_factor"], 0.0)
        self.assertEqual(all_losses["max_drawdown"], 50.0)

        # Boundary: empty trades
        empty = compute_trade_metrics([])
        self.assertFalse(empty["has_data"])
        self.assertIsNone(empty["expectancy"])

    def test_subjective_behavior_deduplication_unknown_and_conflicts(self):
        # Two 'yes' journals linked to the SAME trade_id=1 -> must NOT double-count trade 1
        create_journal(
            {
                "journal_date": "2026-12-01",
                "raw_text": "遵守規則 A",
                "symbol": "MNQ",
                "followed_rules": "yes",
                "trade_ids": [1],
            },
            db_path=self.db_path,
        )
        create_journal(
            {
                "journal_date": "2026-12-01",
                "raw_text": "補充反思 A",
                "symbol": "MNQ",
                "followed_rules": "yes",
                "trade_ids": [1],
            },
            db_path=self.db_path,
        )
        # 'no' journal linked to trade 2 & 3
        create_journal(
            {
                "journal_date": "2026-12-01",
                "raw_text": "報復性進場",
                "symbol": "MNQ",
                "followed_rules": "no",
                "mistakes": ["報復性交易"],
                "trade_ids": [2, 3],
            },
            db_path=self.db_path,
        )
        # 'unknown' journal linked to trade 4 -> must NOT mix into yes or no
        create_journal(
            {
                "journal_date": "2026-12-02",
                "raw_text": "不確定是否有照計畫",
                "symbol": "MGC",
                "followed_rules": "unknown",
                "trade_ids": [4],
            },
            db_path=self.db_path,
        )

        beh = analyze_journal_behavior(db_path=self.db_path)
        comp = beh["rule_compliance_comparison"]
        self.assertEqual(comp["followed_yes"]["total"], 1)  # NOT 2!
        self.assertEqual(comp["followed_yes"]["total_net_pnl"], 100.0)
        self.assertEqual(comp["followed_no"]["total"], 2)
        self.assertEqual(comp["followed_no"]["total_net_pnl"], -100.0)
        self.assertEqual(comp["excluded_unknown_journals"], 1)
        self.assertEqual(beh["top_mistakes"][0], {"mistake": "報復性交易", "count": 1})

        # Now add a conflicting 'no' journal on trade 1 -> trade 1 must be excluded from both!
        create_journal(
            {
                "journal_date": "2026-12-01",
                "raw_text": "後來發現其實沒遵守規則",
                "symbol": "MNQ",
                "followed_rules": "no",
                "trade_ids": [1],
            },
            db_path=self.db_path,
        )
        beh2 = analyze_journal_behavior(db_path=self.db_path)
        comp2 = beh2["rule_compliance_comparison"]
        self.assertEqual(comp2["conflicting_trade_ids"], [1])
        self.assertEqual(comp2["followed_yes"]["total"], 0)

    def test_diagnosis_data_insufficiency_warning_and_web_api(self):
        diag = build_diagnosis_context(db_path=self.db_path)
        self.assertTrue(len(diag["data_sufficiency_warnings"]) >= 1)

        app = create_app()
        with TestClient(app) as client:
            sid = client.post("/api/sessions", json={"title": "M3 測試"}).json()["id"]

            def mock_chat(messages, tools=None, config=None):
                # First call -> prepare_trade_journal; second -> final answer
                if any(m["role"] == "tool" for m in messages):
                    return {"message": {"role": "assistant", "content": "已產生日誌草稿，請確認。"}}
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "prepare_trade_journal",
                                    "arguments": {
                                        "raw_text": "MNQ 提早進場停損",
                                        "symbol": "MNQ",
                                        "journal_date": "2026-12-01",
                                        "followed_rules": "no",
                                        "mistakes": ["提早進場"],
                                    },
                                }
                            }
                        ],
                    }
                }

            with patch("app.agent.call_ollama", side_effect=mock_chat):
                chat_res = client.post(
                    f"/api/sessions/{sid}/chat",
                    json={"message": "幫我記錄 MNQ 提早進場停損"},
                )
            self.assertEqual(chat_res.status_code, 200)
            body = chat_res.json()
            self.assertEqual(len(body["drafts"]), 1)
            draft_id = body["drafts"][0]["draft_id"]

            # Confirm via API
            conf = client.post(
                f"/api/sessions/{sid}/drafts/{draft_id}/confirm",
                json={"trade_ids": [2]},
            )
            self.assertEqual(conf.status_code, 200)
            self.assertEqual(conf.json()["journal"]["trade_ids"], [2])

            # Analytics endpoints
            perf_api = client.get("/api/analytics/performance")
            self.assertEqual(perf_api.status_code, 200)
            self.assertEqual(perf_api.json()["overall"]["expectancy"], 30.0)

    def test_two_trades_plus_unlinked_journal_regression_and_sse_feedback(self):
        # Independent DB with exact 2-trade + 1-unlinked-journal scenario
        with tempfile.TemporaryDirectory() as tmp:
            db2 = Path(tmp) / "two_trades.db"
            with patch.dict(os.environ, {"TRADELAB_DB_PATH": str(db2)}):
                initialize_database(db2, quiet=True)
                import_csv_content(
                    "symbol,side,entry_time,exit_time,quantity,entry_price,exit_price,net_pnl,notes\n"
                    "MNQ,LONG,2026-11-20 21:30:00,2026-11-20 21:45:00,2,25000,25025,95,s\n"
                    "MGC,SHORT,2026-11-20 22:00:00,2026-11-20 22:15:00,1,4100,4095,48,s\n",
                    db_path=db2,
                )
                create_journal(
                    {
                        "journal_type": "single_trade",
                        "journal_date": "2026-11-20",
                        "raw_text": "FOMO 提前進場，沒有遵守交易規則",
                        "symbol": "MNQ",
                        "emotion_state": "FOMO",
                        "followed_rules": "no",
                        "mistakes": ["提前進場"],
                        "trade_ids": [],
                    },
                    db_path=db2,
                )
                ctx = build_diagnosis_context(db_path=db2)
                self.assertIn("MNQ", ctx["scope_label"])
                self.assertIn("MGC", ctx["scope_label"])
                self.assertFalse(ctx["can_compare_rule_compliance"])
                self.assertEqual(ctx["objective_performance"]["overall"]["avg_win"], 71.5)
                self.assertEqual(ctx["objective_performance"]["overall"]["expectancy"], 71.5)
                self.assertEqual(
                    ctx["subjective_behavior"]["rule_compliance_comparison"]["followed_no"]["total"],
                    0,
                )
                self.assertIn("| 平均獲利 | 71.5 |", ctx["verified_summary_markdown"])
                self.assertIn("| 期望值 (Expectancy) | 71.5 |", ctx["verified_summary_markdown"])

                app = create_app()
                with TestClient(app) as client:
                    sid = client.post("/api/sessions", json={"title": "SSE測試"}).json()["id"]
                    exact_input = "幫我記錄一篇測試用交易日誌。我今天交易MNQ，原本計畫等待FVG回踩進場。"

                    def mock_stream_chat(messages, tools=None, config=None):
                        if any(m["role"] == "tool" for m in messages):
                            return {"message": {"role": "assistant", "content": "已產生草稿。"}}
                        return {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "function": {
                                            "name": "prepare_trade_journal",
                                            "arguments": {
                                                "raw_text": "模型改寫的文字不應覆蓋原文",
                                                "symbol": "MNQ",
                                                "strategy_name": "FVG回踩",
                                            },
                                        }
                                    }
                                ],
                            }
                        }

                    with patch("app.agent.call_ollama", side_effect=mock_stream_chat):
                        stream_res = client.post(
                            f"/api/sessions/{sid}/chat/stream",
                            json={"message": exact_input},
                        )
                    self.assertEqual(stream_res.status_code, 200)
                    self.assertIn("event: status", stream_res.text)
                    self.assertIn("event: result", stream_res.text)

                    # Verify exact raw_user_input preserved in pending draft
                    msgs_res = client.get(f"/api/sessions/{sid}/messages").json()
                    self.assertEqual(
                        msgs_res["pending_drafts"][0]["draft"]["raw_text"],
                        exact_input,
                    )

                    # Feedback persistence on assistant message
                    assistant_msg_id = [
                        m["id"] for m in msgs_res["messages"]
                        if m["role"] == "assistant" and m["content"]
                    ][-1]
                    fb_res = client.post(
                        f"/api/sessions/{sid}/messages/{assistant_msg_id}/feedback",
                        json={"rating": "up"},
                    )
                    self.assertEqual(fb_res.status_code, 200)
                    msgs_after = client.get(f"/api/sessions/{sid}/messages").json()["messages"]
                    rated = [m for m in msgs_after if m["id"] == assistant_msg_id][0]
                    self.assertEqual(rated["rating"], "up")


if __name__ == "__main__":
    unittest.main()
