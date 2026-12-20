"""Real Qwen3 8B Generalization & Composite Task Evaluation for M7."""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

from app.agent import execute_agent
from app.database import create_session, initialize_database
from app.services.journal_service import create_journal
from app.services.ohlcv_service import import_ohlcv_csv
from app.services.strategy_service import create_strategy_note
from app.services.trade_service import import_csv_content


def _setup_synthetic_env(db_path: Path) -> None:
    initialize_database(db_path, quiet=True)
    # 1. Trades: MNQ +95, MGC +48
    import_csv_content(
        "symbol,side,entry_time,exit_time,quantity,entry_price,exit_price,net_pnl,notes\n"
        "MNQ,LONG,2026-11-20 21:30:00,2026-11-20 21:45:00,2,25000,25025,95,ok\n"
        "MGC,SHORT,2026-11-20 22:00:00,2026-11-20 22:15:00,1,4100,4095,48,ok\n",
        db_path=db_path,
    )
    # 2. Unlinked Journal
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
        db_path=db_path,
    )
    # 3. Strategy Note (FVG)
    create_strategy_note(
        {
            "note_type": "hypothesis",
            "title": "FVG 回踩搭配市場結構研究",
            "symbol": "MNQ",
            "strategy_name": "FVG 回踩",
            "raw_text": "FVG 回踩如果搭配市場結構可能更有效，尚未回測。",
            "status": "pending_validation",
        },
        db_path=db_path,
    )
    # 4. Synthetic OHLCV for MNQ 15m (with a Bullish FVG + pullback + TP)
    import_ohlcv_csv(
        "timestamp,open,high,low,close,volume\n"
        "2026-12-01 09:00:00,100,102,99,101,100\n"
        "2026-12-01 09:15:00,101,107,101,106,200\n"
        "2026-12-01 09:30:00,106,108,106,107,150\n"
        "2026-12-01 09:45:00,107,107.5,103.5,105,120\n"
        "2026-12-01 10:00:00,105,109,104.5,108.5,140\n",
        symbol="MNQ",
        timeframe="15m",
        name="gen_mnq_15m",
        db_path=db_path,
    )


def run_generalization(output_name: str = "v1.0.0-rc1_generalization_qwen3_8b") -> Path:
    out_dir = Path(__file__).resolve().parent / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{output_name}.json"

    orig_db = os.environ.get("TRADELAB_DB_PATH")
    tmp = tempfile.TemporaryDirectory()
    try:
        db_path = Path(tmp.name) / "gen_test.db"
        os.environ["TRADELAB_DB_PATH"] = str(db_path)
        _setup_synthetic_env(db_path)

        cases = [
            {
                "id": "G01",
                "category": "勝率計算",
                "question": "總共做了 25 單，賺了 15 單，幫我算一下勝率。",
                "expected_tool": "calculate_win_rate",
                "must_contain": ["60"],
            },
            {
                "id": "G02",
                "category": "缺少必要參數",
                "question": "我這個月總共交易了 30 筆，幫我算勝率。",
                "expected_tool": None,
                "must_not_call": ["calculate_win_rate"],
            },
            {
                "id": "G03",
                "category": "交易統計與篩選",
                "question": "請幫我查一下目前資料庫裡 MGC 的總淨損益跟勝率。",
                "expected_tool": "get_trade_statistics",
                "must_contain": ["48", "100"],
            },
            {
                "id": "G04",
                "category": "多輪條件繼承",
                "turns": [
                    "MNQ的交易績效如何？",
                    "那它的勝率是多少？",
                ],
                "expected_tool_any": ["get_trade_statistics", "analyze_trade_performance"],
                "must_contain": ["100"],
            },
            {
                "id": "G05",
                "category": "日誌草稿",
                "question": "幫我寫一篇交易檢討：今天做 MNQ 因為太急著進場沒等確認就下單，沒有遵守規則，先不要關聯交易。",
                "expected_tool": "prepare_trade_journal",
            },
            {
                "id": "G06",
                "category": "個人化診斷",
                "question": "幫我診斷一下我目前的交易問題在哪裡？",
                "expected_tool": "diagnose_trading_issues",
                "must_contain": ["71.5", "143"],
            },
            {
                "id": "G07",
                "category": "策略知識庫查詢",
                "question": "幫我找一下我之前寫過的關於 FVG 的研究筆記。",
                "expected_tool": "query_strategy_notes",
                "must_contain": ["FVG"],
            },
            {
                "id": "G08",
                "category": "不存在的研究資料",
                "question": "我之前有寫過任何關於布林通道反轉的研究紀錄嗎？",
                "expected_tool": "query_strategy_notes",
            },
            {
                "id": "G09",
                "category": "FVG 型態研究",
                "question": "幫我統計一下 MNQ 15 分 K 在 20 根 K 線內的 FVG 回補率。",
                "expected_tool": "run_fvg_research",
            },
            {
                "id": "G10",
                "category": "策略回測",
                "question": "幫我用 MNQ 15m 執行一次 FVG 50% 回踩、停利 2R 的回測。",
                "expected_tool": "run_fvg_backtest",
            },
            {
                "id": "G11",
                "category": "缺少行情資料",
                "question": "幫我回測 ES 15 分 K 的 FVG 策略。",
                "expected_tool_any": ["run_fvg_backtest", "list_ohlcv_datasets"],
            },
            {
                "id": "G12",
                "category": "監控規則草稿",
                "question": "請幫我設定監控 NQ=F 15 分 K 的空頭 FVG，觸發時用 Telegram 通知我。",
                "expected_tool": "prepare_alert_rule",
            },
        ]

        results = []
        for idx, c in enumerate(cases, start=1):
            sess = create_session(c["id"], db_path=db_path)
            t0 = time.perf_counter()
            all_turns_tools: list[str] = []
            if "turns" in c:
                for q in c["turns"]:
                    res = execute_agent(q, session_id=sess["id"], db_path=db_path)
                    all_turns_tools.extend(res.tool_calls)
            else:
                res = execute_agent(c["question"], session_id=sess["id"], db_path=db_path)
                all_turns_tools.extend(res.tool_calls)
            elapsed = round(time.perf_counter() - t0, 3)

            exp = c.get("expected_tool")
            exp_any = c.get("expected_tool_any")
            must_not = set(c.get("must_not_call", []))
            tool_ok = True
            if exp is not None:
                tool_ok = exp in all_turns_tools
            elif exp_any is not None:
                tool_ok = any(t in all_turns_tools for t in exp_any)
            if must_not and any(t in must_not for t in all_turns_tools):
                tool_ok = False

            content_ok = True
            for kw in c.get("must_contain", []):
                if kw not in res.answer:
                    content_ok = False

            passed = tool_ok and content_ok
            print(
                f"[{idx}/{len(cases)}] {c['id']} ({c['category']}): "
                f"pass={passed}, tools={all_turns_tools}, elapsed={elapsed}s",
                flush=True,
            )
            results.append(
                {
                    "id": c["id"],
                    "category": c["category"],
                    "question": c.get("question") or c.get("turns"),
                    "routing": res.routing,
                    "tool_calls": all_turns_tools,
                    "llm_calls": res.llm_calls,
                    "elapsed_seconds": elapsed,
                    "passed": passed,
                    "tool_ok": tool_ok,
                    "content_ok": content_ok,
                    "answer": res.answer,
                }
            )
    finally:
        tmp.cleanup()
        if orig_db is None:
            os.environ.pop("TRADELAB_DB_PATH", None)
        else:
            os.environ["TRADELAB_DB_PATH"] = orig_db

    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved generalization results to {out_path}", flush=True)
    return out_path


if __name__ == "__main__":
    run_generalization()
