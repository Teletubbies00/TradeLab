import asyncio
import json
import os
import sqlite3
import time
import urllib.error
import urllib.request
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.agent import execute_agent, get_agent_config
from app.tools import ToolRegistry, create_default_registry
from app.database import (
    create_session,
    delete_session,
    get_db_path,
    get_session,
    get_session_feedback_map,
    get_session_messages,
    initialize_database,
    list_sessions,
    open_connection,
    set_message_feedback,
    update_session_title,
)
from app.services.analytics_service import (
    analyze_journal_behavior,
    get_dashboard_data,
    get_performance_analysis,
)
from app.services.backtest_engine import (
    export_backtest_trades_csv,
    get_backtest_run,
    link_backtest_to_strategy,
    list_backtest_runs,
    run_fvg_backtest,
)
from app.services.fvg_research_service import run_fvg_research
from app.services.ohlcv_service import (
    MAX_OHLCV_UPLOAD_BYTES,
    delete_ohlcv_dataset,
    generate_synthetic_ohlcv_csv,
    get_ohlcv_dataset,
    import_ohlcv_csv,
    list_ohlcv_datasets,
    preview_ohlcv_csv,
    query_ohlcv_bars,
)
from app.services.strategy_service import (
    cancel_strategy_draft,
    confirm_strategy_draft,
    create_strategy_note,
    delete_strategy_note,
    get_strategy_note,
    list_session_strategy_drafts,
    list_strategy_notes,
    update_strategy_note,
)
from app.services.journal_service import (
    cancel_journal_draft,
    confirm_journal_draft,
    create_journal,
    delete_journal,
    get_journal,
    list_journals,
    list_session_drafts,
    search_candidate_trades,
    update_journal,
)
from app.services.monitor_service import (
    cancel_alert_rule_draft,
    confirm_alert_rule_draft,
    create_alert_rule,
    delete_alert_rule,
    get_alert_rule,
    list_alert_history,
    list_alert_rules,
    list_session_alert_drafts,
    monitor_worker,
    scan_rule_once,
    send_manual_test_alert,
    update_alert_rule,
)
from app.services.telegram_service import check_telegram_status
from app.services.trade_service import (
    MAX_CSV_UPLOAD_BYTES,
    import_csv_content,
    preview_csv_content,
    query_trades,
)
from app.web.schemas import (
    AlertDraftConfirmRequest,
    AlertRulePayload,
    AlertRuleUpdatePayload,
    ChatRequest,
    ChatResponse,
    FVGBacktestRequest,
    FVGResearchRequest,
    JournalPayload,
    JournalUpdatePayload,
    LinkStrategyRequest,
    ManualTestAlertRequest,
    MessageFeedbackRequest,
    SessionCreateRequest,
    SessionResponse,
    SessionUpdateRequest,
    StrategyNotePayload,
    StrategyNoteUpdatePayload,
    SystemStatusResponse,
)

APP_VERSION = "1.0.0-rc4-final"
WRITE_DRAFT_TOOLS = {
    "prepare_trade_journal",
    "prepare_strategy_note",
    "prepare_strategy_update",
    "prepare_alert_rule",
}
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
ALLOWED_LOCAL_ORIGINS = {"localhost", "127.0.0.1", "::1", "testserver"}

SAMPLE_CSV_CONTENT = (
    "symbol,side,entry_time,exit_time,quantity,entry_price,exit_price,net_pnl,notes\n"
    "MNQ,LONG,2026-11-20 21:30:00,2026-11-20 21:45:00,2,25000,25025,95,合成範例\n"
    "MGC,SHORT,2026-11-20 22:00:00,2026-11-20 22:15:00,1,4100,4095,48,合成範例\n"
)


def _check_ollama_status(ollama_url: str, model: str) -> tuple[bool, bool, str | None]:
    """Check whether Ollama is reachable and the configured model is installed."""
    try:
        req = urllib.request.Request(f"{ollama_url}/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=3) as resp:
            data = json.load(resp)
        models = [m.get("name", "") for m in data.get("models", [])]
        model_ok = model in models or any(m.split(":")[0] == model for m in models)
        if not model_ok:
            return True, False, f"Ollama 已連線，但找不到模型 {model}"
        return True, True, None
    except urllib.error.URLError as err:
        return False, False, f"無法連線至 Ollama ({ollama_url})：{err.reason}"
    except Exception as err:
        return False, False, f"Ollama 狀態檢查失敗：{err}"


def _get_db_status() -> tuple[bool, str, int, int, str | None]:
    db_path = get_db_path()
    try:
        initialize_database(db_path=db_path, quiet=True)
        with open_connection(db_path=db_path) as conn:
            trade_count = int(
                conn.execute("SELECT COUNT(*) AS c FROM trades").fetchone()["c"]
            )
            session_count = int(
                conn.execute("SELECT COUNT(*) AS c FROM chat_sessions").fetchone()["c"]
            )
        return True, str(db_path), trade_count, session_count, None
    except sqlite3.Error as err:
        return False, str(db_path), 0, 0, f"SQLite 錯誤：{err}"


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI):
        await asyncio.to_thread(initialize_database, None, True)
        fastapi_app.state.session_locks = {}
        auto_start = os.environ.get("TRADELAB_AUTO_START_MONITOR", "true").strip().lower() != "false"
        if auto_start:
            monitor_worker.start()
        try:
            yield
        finally:
            monitor_worker.stop(timeout=3.0)

    fastapi_app = FastAPI(
        title="TradeLab AI Agent",
        version=APP_VERSION,
        lifespan=lifespan,
    )

    @fastapi_app.middleware("http")
    async def local_origin_guard(request: Request, call_next):
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            origin = request.headers.get("origin")
            if origin:
                parsed = urlparse(origin)
                if parsed.hostname not in ALLOWED_LOCAL_ORIGINS:
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "拒絕跨來源寫入請求，TradeLab 僅限本機使用"},
                    )
        return await call_next(request)

    if STATIC_DIR.is_dir():
        fastapi_app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @fastapi_app.get("/", include_in_schema=False)
    async def index():
        index_file = STATIC_DIR / "index.html"
        if not index_file.is_file():
            raise HTTPException(status_code=404, detail="找不到前端頁面")
        return FileResponse(str(index_file))

    @fastapi_app.get("/api/health")
    async def health():
        db_ok, _, _, _, db_err = await asyncio.to_thread(_get_db_status)
        if not db_ok:
            return JSONResponse(
                status_code=503,
                content={"status": "degraded", "version": APP_VERSION, "error": db_err},
            )
        return {"status": "ok", "version": APP_VERSION}

    @fastapi_app.get("/api/system/status", response_model=SystemStatusResponse)
    async def system_status():
        cfg = get_agent_config()
        (ollama_ok, model_ok, ollama_err), (
            db_ok,
            db_path,
            trade_count,
            session_count,
            db_err,
        ) = await asyncio.gather(
            asyncio.to_thread(_check_ollama_status, cfg.ollama_url, cfg.model),
            asyncio.to_thread(_get_db_status),
        )
        errors = [e for e in (db_err, ollama_err) if e]
        overall = "ok" if (db_ok and ollama_ok and model_ok) else "degraded"
        return SystemStatusResponse(
            version=APP_VERSION,
            status=overall,
            model=cfg.model,
            ollama_url=cfg.ollama_url,
            ollama_connected=ollama_ok,
            model_available=model_ok,
            db_connected=db_ok,
            db_path=db_path,
            trade_count=trade_count,
            session_count=session_count,
            error="；".join(errors) if errors else None,
        )

    @fastapi_app.get("/api/sessions", response_model=list[SessionResponse])
    async def api_list_sessions():
        return await asyncio.to_thread(list_sessions, 100)

    @fastapi_app.post("/api/sessions", response_model=SessionResponse, status_code=201)
    async def api_create_session(payload: SessionCreateRequest):
        return await asyncio.to_thread(create_session, payload.title)

    @fastapi_app.patch("/api/sessions/{session_id}", response_model=SessionResponse)
    async def api_rename_session(session_id: str, payload: SessionUpdateRequest):
        updated = await asyncio.to_thread(update_session_title, session_id, payload.title)
        if not updated:
            raise HTTPException(status_code=404, detail="找不到指定的對話 Session")
        session = await asyncio.to_thread(get_session, session_id)
        return session

    @fastapi_app.delete("/api/sessions/{session_id}")
    async def api_delete_session(session_id: str):
        deleted = await asyncio.to_thread(delete_session, session_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="找不到指定的對話 Session")
        return {"deleted": True, "session_id": session_id}

    @fastapi_app.get("/api/sessions/{session_id}/messages")
    async def api_get_messages(session_id: str):
        session = await asyncio.to_thread(get_session, session_id)
        if not session:
            raise HTTPException(status_code=404, detail="找不到指定的對話 Session")
        rows = await asyncio.to_thread(get_session_messages, session_id)
        feedback_map = await asyncio.to_thread(get_session_feedback_map, session_id)
        visible = [
            {
                "id": r["id"],
                "role": r["role"],
                "content": r["content"],
                "tool_calls": r["tool_calls"],
                "tool_name": r["tool_name"],
                "trace": r["trace"],
                "rating": feedback_map.get(r["id"]),
                "created_at": r["created_at"],
            }
            for r in rows
            if r["role"] != "system"
        ]
        pending_drafts = await asyncio.to_thread(list_session_drafts, session_id)
        pending_strategy_drafts = await asyncio.to_thread(
            list_session_strategy_drafts, session_id
        )
        pending_alert_drafts = await asyncio.to_thread(
            list_session_alert_drafts, session_id
        )
        return {
            "session": session,
            "messages": visible,
            "pending_drafts": pending_drafts,
            "pending_strategy_drafts": pending_strategy_drafts,
            "pending_alert_drafts": pending_alert_drafts,
        }

    @fastapi_app.post("/api/sessions/{session_id}/chat", response_model=ChatResponse)
    async def api_chat(session_id: str, payload: ChatRequest):
        session = await asyncio.to_thread(get_session, session_id)
        if not session:
            raise HTTPException(status_code=404, detail="找不到指定的對話 Session")

        locks: dict[str, asyncio.Lock] = getattr(
            fastapi_app.state, "session_locks", {}
        )
        if session_id not in locks:
            locks[session_id] = asyncio.Lock()
        lock = locks[session_id]

        if lock.locked():
            raise HTTPException(
                status_code=409,
                detail="此對話正在處理上一則訊息，請稍候再試",
            )

        async with lock:
            start = time.perf_counter()
            registry_to_use = None
            if payload.regenerate:
                # Read-only registry on regenerate: never re-create journal drafts
                base_reg = create_default_registry()
                ro_reg = ToolRegistry()
                for tname in base_reg.list_names():
                    if tname not in WRITE_DRAFT_TOOLS:
                        ro_reg.register(base_reg.get(tname))
                registry_to_use = ro_reg

            try:
                result = await asyncio.to_thread(
                    execute_agent,
                    payload.message,
                    session_id=session_id,
                    registry=registry_to_use,
                )
            except ValueError as err:
                raise HTTPException(status_code=400, detail=str(err))
            except urllib.error.HTTPError as err:
                if err.code == 404:
                    raise HTTPException(
                        status_code=502,
                        detail="Ollama 找不到指定模型，請確認已執行 ollama pull",
                    )
                raise HTTPException(
                    status_code=502,
                    detail=f"Ollama API 錯誤（HTTP {err.code}）",
                )
            except urllib.error.URLError:
                raise HTTPException(
                    status_code=503,
                    detail="無法連線至本機 Ollama 服務，請確認 Ollama 已啟動",
                )
            except TimeoutError:
                raise HTTPException(
                    status_code=504,
                    detail="LLM 回應逾時，請稍後再試",
                )
            except sqlite3.Error as err:
                raise HTTPException(
                    status_code=500,
                    detail=f"資料庫存取失敗：{err}",
                )
            except RuntimeError as err:
                code = 502 if "空白內容" in str(err) else 500
                raise HTTPException(status_code=code, detail=str(err))

            elapsed = round(time.perf_counter() - start, 3)

            # Auto-title new default sessions from first user message
            if session["title"] == "新對話":
                auto_title = payload.message[:24] + (
                    "..." if len(payload.message) > 24 else ""
                )
                await asyncio.to_thread(update_session_title, session_id, auto_title)

            return ChatResponse(
                session_id=session_id,
                answer=result.answer,
                llm_calls=result.llm_calls,
                elapsed_seconds=elapsed,
                tool_calls=result.tool_calls,
                steps=result.to_trace_dicts(),
                drafts=result.drafts,
                routing=result.routing,
                recovery_events=result.recovery_events,
            )

    @fastapi_app.post("/api/sessions/{session_id}/chat/stream")
    async def api_chat_stream(session_id: str, payload: ChatRequest):
        session = await asyncio.to_thread(get_session, session_id)
        if not session:
            raise HTTPException(status_code=404, detail="找不到指定的對話 Session")

        locks: dict[str, asyncio.Lock] = getattr(
            fastapi_app.state, "session_locks", {}
        )
        if session_id not in locks:
            locks[session_id] = asyncio.Lock()
        lock = locks[session_id]

        if lock.locked():
            raise HTTPException(
                status_code=409,
                detail="此對話正在處理上一則訊息，請稍候再試",
            )

        queue: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def _on_progress(event_type: str, data: dict[str, Any]) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, (event_type, data))

        async def _event_generator():
            async with lock:
                start = time.perf_counter()
                registry_to_use = None
                if payload.regenerate:
                    base_reg = create_default_registry()
                    ro_reg = ToolRegistry()
                    for tname in base_reg.list_names():
                        if tname not in WRITE_DRAFT_TOOLS:
                            ro_reg.register(base_reg.get(tname))
                    registry_to_use = ro_reg

                task = asyncio.create_task(
                    asyncio.to_thread(
                        execute_agent,
                        payload.message,
                        session_id=session_id,
                        registry=registry_to_use,
                        progress_callback=_on_progress,
                    )
                )

                while not task.done():
                    try:
                        evt_type, evt_data = await asyncio.wait_for(
                            queue.get(), timeout=0.25
                        )
                        yield f"event: {evt_type}\ndata: {json.dumps(evt_data, ensure_ascii=False)}\n\n"
                    except asyncio.TimeoutError:
                        continue

                while not queue.empty():
                    evt_type, evt_data = queue.get_nowait()
                    yield f"event: {evt_type}\ndata: {json.dumps(evt_data, ensure_ascii=False)}\n\n"

                try:
                    result = task.result()
                    elapsed = round(time.perf_counter() - start, 3)
                    if session["title"] == "新對話":
                        auto_title = payload.message[:24] + (
                            "..." if len(payload.message) > 24 else ""
                        )
                        await asyncio.to_thread(
                            update_session_title, session_id, auto_title
                        )
                    res_payload = {
                        "session_id": session_id,
                        "answer": result.answer,
                        "llm_calls": result.llm_calls,
                        "elapsed_seconds": elapsed,
                        "tool_calls": result.tool_calls,
                        "steps": result.to_trace_dicts(),
                        "drafts": result.drafts,
                        "routing": result.routing,
                        "recovery_events": result.recovery_events,
                    }
                    yield f"event: result\ndata: {json.dumps(res_payload, ensure_ascii=False)}\n\n"
                except urllib.error.HTTPError as err:
                    msg = (
                        "Ollama 找不到指定模型，請確認已執行 ollama pull"
                        if err.code == 404
                        else f"Ollama API 錯誤（HTTP {err.code}）"
                    )
                    yield f"event: error\ndata: {json.dumps({'detail': msg}, ensure_ascii=False)}\n\n"
                except urllib.error.URLError:
                    yield f"event: error\ndata: {json.dumps({'detail': '無法連線至本機 Ollama 服務，請確認 Ollama 已啟動'}, ensure_ascii=False)}\n\n"
                except TimeoutError:
                    yield f"event: error\ndata: {json.dumps({'detail': 'LLM 回應逾時，請稍後再試'}, ensure_ascii=False)}\n\n"
                except Exception as err:
                    yield f"event: error\ndata: {json.dumps({'detail': str(err)}, ensure_ascii=False)}\n\n"

        return StreamingResponse(_event_generator(), media_type="text/event-stream")

    @fastapi_app.post("/api/sessions/{session_id}/messages/{message_id}/feedback")
    async def api_message_feedback(
        session_id: str,
        message_id: int,
        payload: MessageFeedbackRequest,
    ):
        try:
            return await asyncio.to_thread(
                set_message_feedback,
                session_id,
                message_id,
                payload.rating,
            )
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))

    @fastapi_app.post("/api/sessions/{session_id}/drafts/{draft_id}/confirm")
    async def api_confirm_draft(
        session_id: str,
        draft_id: str,
        payload: JournalUpdatePayload | None = None,
    ):
        overrides = (
            payload.model_dump(exclude_none=True) if payload is not None else None
        )
        try:
            return await asyncio.to_thread(
                confirm_journal_draft,
                draft_id,
                session_id,
                overrides,
            )
        except PermissionError as err:
            raise HTTPException(status_code=403, detail=str(err))
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))
        except sqlite3.Error as err:
            raise HTTPException(status_code=500, detail=f"資料庫錯誤：{err}")

    @fastapi_app.post("/api/sessions/{session_id}/drafts/{draft_id}/cancel")
    async def api_cancel_draft(session_id: str, draft_id: str):
        try:
            return await asyncio.to_thread(
                cancel_journal_draft,
                draft_id,
                session_id,
            )
        except PermissionError as err:
            raise HTTPException(status_code=403, detail=str(err))
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))
        except sqlite3.Error as err:
            raise HTTPException(status_code=500, detail=f"資料庫錯誤：{err}")

    async def _read_uploaded_csv(file: UploadFile) -> str:
        raw = await file.read(MAX_CSV_UPLOAD_BYTES + 1)
        if len(raw) > MAX_CSV_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"檔案大小超過上限（最大 {MAX_CSV_UPLOAD_BYTES // (1024 * 1024)} MB）",
            )
        if not raw:
            raise HTTPException(status_code=400, detail="上傳的檔案為空")
        try:
            return raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise HTTPException(
                status_code=400,
                detail="CSV 必須為 UTF-8 編碼格式",
            )

    @fastapi_app.post("/api/trades/preview")
    async def api_preview_trades(file: UploadFile = File(...)):
        csv_text = await _read_uploaded_csv(file)
        try:
            return await asyncio.to_thread(preview_csv_content, csv_text)
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))
        except sqlite3.Error as err:
            raise HTTPException(status_code=500, detail=f"資料庫錯誤：{err}")

    @fastapi_app.post("/api/trades/import")
    async def api_import_trades(file: UploadFile = File(...)):
        csv_text = await _read_uploaded_csv(file)
        try:
            return await asyncio.to_thread(import_csv_content, csv_text)
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))
        except sqlite3.Error as err:
            raise HTTPException(status_code=500, detail=f"資料庫錯誤：{err}")

    @fastapi_app.get("/api/trades/sample", include_in_schema=True)
    async def api_sample_csv():
        return PlainTextResponse(
            content=SAMPLE_CSV_CONTENT,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": "attachment; filename=sample_trades.csv"
            },
        )

    @fastapi_app.get("/api/trades")
    async def api_list_trades(
        symbol: str | None = Query(default=None),
        side: str | None = Query(default=None),
        date_from: str | None = Query(default=None),
        date_to: str | None = Query(default=None),
        sort_by: str = Query(default="exit_time"),
        sort_dir: str = Query(default="desc"),
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
    ):
        try:
            return await asyncio.to_thread(
                query_trades,
                symbol=symbol,
                side=side,
                date_from=date_from,
                date_to=date_to,
                sort_by=sort_by,
                sort_dir=sort_dir,
                page=page,
                page_size=page_size,
            )
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))
        except sqlite3.Error as err:
            raise HTTPException(status_code=500, detail=f"資料庫錯誤：{err}")

    @fastapi_app.get("/api/trades/candidates")
    async def api_candidate_trades(
        symbol: str | None = Query(default=None),
        date: str | None = Query(default=None),
        side: str | None = Query(default=None),
        min_pnl: float | None = Query(default=None),
        max_pnl: float | None = Query(default=None),
        trade_id: int | None = Query(default=None),
        limit: int = Query(default=20, ge=1, le=50),
    ):
        try:
            trades = await asyncio.to_thread(
                search_candidate_trades,
                symbol=symbol,
                date=date,
                side=side,
                min_pnl=min_pnl,
                max_pnl=max_pnl,
                trade_id=trade_id,
                limit=limit,
            )
            return {"count": len(trades), "trades": trades}
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))

    @fastapi_app.get("/api/journals")
    async def api_list_journals(
        symbol: str | None = Query(default=None),
        strategy_name: str | None = Query(default=None),
        emotion_state: str | None = Query(default=None),
        mistake: str | None = Query(default=None),
        tag: str | None = Query(default=None),
        followed_rules: str | None = Query(default=None),
        journal_type: str | None = Query(default=None),
        date_from: str | None = Query(default=None),
        date_to: str | None = Query(default=None),
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
    ):
        try:
            return await asyncio.to_thread(
                list_journals,
                symbol=symbol,
                strategy_name=strategy_name,
                emotion_state=emotion_state,
                mistake=mistake,
                tag=tag,
                followed_rules=followed_rules,
                journal_type=journal_type,
                date_from=date_from,
                date_to=date_to,
                page=page,
                page_size=page_size,
            )
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))

    @fastapi_app.post("/api/journals", status_code=201)
    async def api_create_journal(payload: JournalPayload):
        data = payload.model_dump()
        data["source"] = "manual"
        try:
            return await asyncio.to_thread(create_journal, data)
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))
        except sqlite3.Error as err:
            raise HTTPException(status_code=500, detail=f"資料庫錯誤：{err}")

    @fastapi_app.get("/api/journals/{journal_id}")
    async def api_get_journal(journal_id: int):
        item = await asyncio.to_thread(get_journal, journal_id)
        if not item:
            raise HTTPException(status_code=404, detail="找不到指定的交易日誌")
        return item

    @fastapi_app.patch("/api/journals/{journal_id}")
    async def api_update_journal(journal_id: int, payload: JournalUpdatePayload):
        data = payload.model_dump(exclude_none=True)
        try:
            updated = await asyncio.to_thread(update_journal, journal_id, data)
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))
        except sqlite3.Error as err:
            raise HTTPException(status_code=500, detail=f"資料庫錯誤：{err}")
        if not updated:
            raise HTTPException(status_code=404, detail="找不到指定的交易日誌")
        return updated

    @fastapi_app.delete("/api/journals/{journal_id}")
    async def api_delete_journal(journal_id: int):
        deleted = await asyncio.to_thread(delete_journal, journal_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="找不到指定的交易日誌")
        return {"deleted": True, "journal_id": journal_id}

    @fastapi_app.get("/api/analytics/performance")
    async def api_analytics_performance(
        symbol: str | None = Query(default=None),
        side: str | None = Query(default=None),
        date_from: str | None = Query(default=None),
        date_to: str | None = Query(default=None),
        timezone_offset_hours: float | None = Query(default=None),
    ):
        try:
            return await asyncio.to_thread(
                get_performance_analysis,
                symbol=symbol,
                side=side,
                date_from=date_from,
                date_to=date_to,
                timezone_offset_hours=timezone_offset_hours,
            )
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))

    @fastapi_app.get("/api/analytics/behavior")
    async def api_analytics_behavior(
        symbol: str | None = Query(default=None),
        date_from: str | None = Query(default=None),
        date_to: str | None = Query(default=None),
    ):
        try:
            return await asyncio.to_thread(
                analyze_journal_behavior,
                symbol=symbol,
                date_from=date_from,
                date_to=date_to,
            )
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))

    @fastapi_app.post("/api/sessions/{session_id}/strategy-drafts/{draft_id}/confirm")
    async def api_confirm_strategy_draft(
        session_id: str,
        draft_id: str,
        payload: StrategyNoteUpdatePayload | None = None,
    ):
        overrides = (
            payload.model_dump(exclude_none=True) if payload is not None else None
        )
        try:
            return await asyncio.to_thread(
                confirm_strategy_draft,
                draft_id,
                session_id,
                overrides,
            )
        except PermissionError as err:
            raise HTTPException(status_code=403, detail=str(err))
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))
        except sqlite3.Error as err:
            raise HTTPException(status_code=500, detail=f"資料庫錯誤：{err}")

    @fastapi_app.post("/api/sessions/{session_id}/strategy-drafts/{draft_id}/cancel")
    async def api_cancel_strategy_draft(session_id: str, draft_id: str):
        try:
            return await asyncio.to_thread(
                cancel_strategy_draft,
                draft_id,
                session_id,
            )
        except PermissionError as err:
            raise HTTPException(status_code=403, detail=str(err))
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))
        except sqlite3.Error as err:
            raise HTTPException(status_code=500, detail=f"資料庫錯誤：{err}")

    @fastapi_app.get("/api/strategies")
    async def api_list_strategies(
        symbol: str | None = Query(default=None),
        strategy_name: str | None = Query(default=None),
        tag: str | None = Query(default=None),
        keyword: str | None = Query(default=None),
        status: str | None = Query(default=None),
        note_type: str | None = Query(default=None),
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
    ):
        try:
            return await asyncio.to_thread(
                list_strategy_notes,
                symbol=symbol,
                strategy_name=strategy_name,
                tag=tag,
                keyword=keyword,
                status=status,
                note_type=note_type,
                page=page,
                page_size=page_size,
            )
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))

    @fastapi_app.post("/api/strategies", status_code=201)
    async def api_create_strategy(payload: StrategyNotePayload):
        data = payload.model_dump()
        data["source"] = "manual"
        try:
            return await asyncio.to_thread(create_strategy_note, data)
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))
        except sqlite3.Error as err:
            raise HTTPException(status_code=500, detail=f"資料庫錯誤：{err}")

    @fastapi_app.get("/api/strategies/{note_id}")
    async def api_get_strategy(note_id: int):
        item = await asyncio.to_thread(get_strategy_note, note_id)
        if not item:
            raise HTTPException(status_code=404, detail="找不到指定的策略研究紀錄")
        return item

    @fastapi_app.patch("/api/strategies/{note_id}")
    async def api_update_strategy(note_id: int, payload: StrategyNoteUpdatePayload):
        data = payload.model_dump(exclude_none=True)
        try:
            updated = await asyncio.to_thread(update_strategy_note, note_id, data)
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))
        except sqlite3.Error as err:
            raise HTTPException(status_code=500, detail=f"資料庫錯誤：{err}")
        if not updated:
            raise HTTPException(status_code=404, detail="找不到指定的策略研究紀錄")
        return updated

    @fastapi_app.delete("/api/strategies/{note_id}")
    async def api_delete_strategy(note_id: int):
        deleted = await asyncio.to_thread(delete_strategy_note, note_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="找不到指定的策略研究紀錄")
        return {"deleted": True, "note_id": note_id}

    @fastapi_app.get("/api/dashboard")
    async def api_dashboard(
        symbol: str | None = Query(default=None),
        date_from: str | None = Query(default=None),
        date_to: str | None = Query(default=None),
    ):
        try:
            return await asyncio.to_thread(
                get_dashboard_data,
                symbol=symbol,
                date_from=date_from,
                date_to=date_to,
            )
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))

    # ---- M5: OHLCV 行情、FVG 型態研究與策略回測 API ----
    async def _read_ohlcv_upload(file: UploadFile) -> str:
        raw = await file.read(MAX_OHLCV_UPLOAD_BYTES + 1)
        if len(raw) > MAX_OHLCV_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"OHLCV 檔案大小超過上限（最大 {MAX_OHLCV_UPLOAD_BYTES // (1024 * 1024)} MB）",
            )
        if not raw:
            raise HTTPException(status_code=400, detail="上傳的檔案為空")
        try:
            return raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise HTTPException(status_code=400, detail="CSV 必須為 UTF-8 編碼")

    @fastapi_app.get("/api/ohlcv/sample")
    async def api_ohlcv_sample():
        return PlainTextResponse(
            content=generate_synthetic_ohlcv_csv(),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": "attachment; filename=synthetic_mnq_15m_ohlcv.csv"
            },
        )

    @fastapi_app.post("/api/ohlcv/preview")
    async def api_preview_ohlcv(
        file: UploadFile = File(...),
        symbol: str | None = Form(default=None),
        timeframe: str | None = Form(default=None),
    ):
        csv_text = await _read_ohlcv_upload(file)
        try:
            return await asyncio.to_thread(
                preview_ohlcv_csv,
                csv_text,
                symbol=symbol,
                timeframe=timeframe,
            )
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))

    @fastapi_app.post("/api/ohlcv/import")
    async def api_import_ohlcv(
        file: UploadFile = File(...),
        symbol: str | None = Form(default=None),
        timeframe: str | None = Form(default=None),
        name: str | None = Form(default=None),
        notes: str = Form(default=""),
    ):
        csv_text = await _read_ohlcv_upload(file)
        try:
            return await asyncio.to_thread(
                import_ohlcv_csv,
                csv_text,
                symbol=symbol,
                timeframe=timeframe,
                name=name,
                notes=notes,
            )
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))
        except sqlite3.Error as err:
            raise HTTPException(status_code=500, detail=f"資料庫錯誤：{err}")

    @fastapi_app.get("/api/ohlcv/datasets")
    async def api_list_ohlcv_datasets(
        symbol: str | None = Query(default=None),
        timeframe: str | None = Query(default=None),
    ):
        return await asyncio.to_thread(
            list_ohlcv_datasets,
            symbol=symbol,
            timeframe=timeframe,
        )

    @fastapi_app.get("/api/ohlcv/datasets/{dataset_id}/bars")
    async def api_get_ohlcv_bars(
        dataset_id: int,
        start_time: str | None = Query(default=None),
        end_time: str | None = Query(default=None),
        limit: int = Query(default=150, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ):
        ds = await asyncio.to_thread(get_ohlcv_dataset, dataset_id)
        if not ds:
            raise HTTPException(status_code=404, detail="找不到指定的 OHLCV 資料集")
        try:
            bars = await asyncio.to_thread(
                query_ohlcv_bars,
                dataset_id,
                start_time=start_time,
                end_time=end_time,
                limit=limit,
                offset=offset,
            )
            return {"dataset": ds, "count": len(bars), "bars": bars}
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))

    @fastapi_app.delete("/api/ohlcv/datasets/{dataset_id}")
    async def api_delete_ohlcv_dataset(dataset_id: int):
        deleted = await asyncio.to_thread(delete_ohlcv_dataset, dataset_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="找不到指定的 OHLCV 資料集")
        return {"deleted": True, "dataset_id": dataset_id}

    @fastapi_app.post("/api/patterns/fvg/research")
    async def api_fvg_research(payload: FVGResearchRequest):
        try:
            return await asyncio.to_thread(
                run_fvg_research,
                payload.dataset_id,
                direction=payload.direction,
                min_size=payload.min_size,
                tick_size=payload.tick_size,
                lookahead_bars=payload.lookahead_bars,
                start_time=payload.start_time,
                end_time=payload.end_time,
            )
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))

    @fastapi_app.post("/api/backtest/run")
    async def api_run_backtest(payload: FVGBacktestRequest):
        try:
            return await asyncio.to_thread(
                run_fvg_backtest,
                payload.dataset_id,
                direction=payload.direction,
                start_time=payload.start_time,
                end_time=payload.end_time,
                min_fvg_size=payload.min_fvg_size,
                entry_mode=payload.entry_mode,
                entry_level=payload.entry_level,
                order_expiry_bars=payload.order_expiry_bars,
                stop_buffer_ticks=payload.stop_buffer_ticks,
                reward_risk_ratio=payload.reward_risk_ratio,
                max_hold_bars=payload.max_hold_bars,
                quantity=payload.quantity,
                tick_size=payload.tick_size,
                tick_value=payload.tick_value,
                fee_per_side=payload.fee_per_side,
                slippage_ticks=payload.slippage_ticks,
                strategy_note_id=payload.strategy_note_id,
                save_run=True,
            )
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))
        except sqlite3.Error as err:
            raise HTTPException(status_code=500, detail=f"資料庫錯誤：{err}")

    @fastapi_app.get("/api/backtest/runs")
    async def api_list_backtest_runs(
        dataset_id: int | None = Query(default=None),
        symbol: str | None = Query(default=None),
        limit: int = Query(default=30, ge=1, le=100),
    ):
        return await asyncio.to_thread(
            list_backtest_runs,
            dataset_id=dataset_id,
            symbol=symbol,
            limit=limit,
        )

    @fastapi_app.get("/api/backtest/runs/{run_id}")
    async def api_get_backtest_run(run_id: int):
        run = await asyncio.to_thread(get_backtest_run, run_id)
        if not run:
            raise HTTPException(status_code=404, detail="找不到指定的回測紀錄")
        return run

    @fastapi_app.get("/api/backtest/runs/{run_id}/export")
    async def api_export_backtest_csv(run_id: int):
        try:
            csv_text = await asyncio.to_thread(export_backtest_trades_csv, run_id)
            return PlainTextResponse(
                content=csv_text,
                media_type="text/csv; charset=utf-8",
                headers={
                    "Content-Disposition": f"attachment; filename=backtest_run_{run_id}.csv"
                },
            )
        except ValueError as err:
            raise HTTPException(status_code=404, detail=str(err))

    @fastapi_app.post("/api/backtest/runs/{run_id}/link-strategy")
    async def api_link_backtest_strategy(
        run_id: int,
        payload: LinkStrategyRequest,
    ):
        try:
            return await asyncio.to_thread(
                link_backtest_to_strategy,
                run_id,
                payload.strategy_note_id,
            )
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))

    # ------------------------------------------------------------------
    # M6: Market Monitoring, Alert Rules & Telegram Integration API
    # ------------------------------------------------------------------

    @fastapi_app.post("/api/sessions/{session_id}/alert-drafts/{draft_id}/confirm")
    async def api_confirm_alert_draft(
        session_id: str,
        draft_id: str,
        payload: AlertDraftConfirmRequest | None = None,
    ):
        session = await asyncio.to_thread(get_session, session_id)
        if not session:
            raise HTTPException(status_code=404, detail="找不到指定的對話 Session")
        overrides = payload.model_dump(exclude_none=True) if payload else {}
        try:
            return await asyncio.to_thread(
                confirm_alert_rule_draft,
                session_id=session_id,
                draft_id=draft_id,
                overrides=overrides,
            )
        except LookupError as err:
            raise HTTPException(status_code=404, detail=str(err))
        except ValueError as err:
            raise HTTPException(status_code=409, detail=str(err))

    @fastapi_app.post("/api/sessions/{session_id}/alert-drafts/{draft_id}/cancel")
    async def api_cancel_alert_draft(session_id: str, draft_id: str):
        session = await asyncio.to_thread(get_session, session_id)
        if not session:
            raise HTTPException(status_code=404, detail="找不到指定的對話 Session")
        try:
            return await asyncio.to_thread(
                cancel_alert_rule_draft,
                session_id=session_id,
                draft_id=draft_id,
            )
        except LookupError as err:
            raise HTTPException(status_code=404, detail=str(err))
        except ValueError as err:
            raise HTTPException(status_code=409, detail=str(err))

    @fastapi_app.get("/api/monitor/status")
    async def api_monitor_status():
        return await asyncio.to_thread(monitor_worker.get_status)

    @fastapi_app.post("/api/monitor/worker/start")
    async def api_monitor_worker_start():
        started = await asyncio.to_thread(monitor_worker.start)
        status = await asyncio.to_thread(monitor_worker.get_status)
        return {"started": started, **status}

    @fastapi_app.post("/api/monitor/worker/stop")
    async def api_monitor_worker_stop():
        stopped = await asyncio.to_thread(monitor_worker.stop, 3.0)
        status = await asyncio.to_thread(monitor_worker.get_status)
        return {"stopped": stopped, **status}

    @fastapi_app.get("/api/monitor/rules")
    async def api_list_alert_rules(
        enabled_only: bool = Query(default=False),
        symbol: str | None = Query(default=None),
    ):
        rules = await asyncio.to_thread(
            list_alert_rules, enabled_only=enabled_only, symbol=symbol
        )
        return {"count": len(rules), "rules": rules}

    @fastapi_app.post("/api/monitor/rules")
    async def api_create_alert_rule(payload: AlertRulePayload):
        try:
            return await asyncio.to_thread(
                create_alert_rule,
                name=payload.name,
                symbol=payload.symbol,
                timeframe=payload.timeframe,
                feed_type=payload.feed_type,
                source_ref=payload.source_ref,
                pattern_type=payload.pattern_type,
                direction=payload.direction,
                min_size=payload.min_size,
                poll_interval_seconds=payload.poll_interval_seconds,
                notify_channel=payload.notify_channel,
                enabled=payload.enabled,
                replay_cursor=payload.replay_cursor,
            )
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))
        except sqlite3.Error as err:
            raise HTTPException(status_code=500, detail=f"資料庫錯誤：{err}")

    @fastapi_app.patch("/api/monitor/rules/{rule_id}")
    async def api_update_alert_rule(rule_id: int, payload: AlertRuleUpdatePayload):
        updates = payload.model_dump(exclude_none=True)
        try:
            updated = await asyncio.to_thread(update_alert_rule, rule_id, updates)
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err))
        if not updated:
            raise HTTPException(status_code=404, detail="找不到指定的監控規則")
        return updated

    @fastapi_app.delete("/api/monitor/rules/{rule_id}")
    async def api_delete_alert_rule(rule_id: int):
        deleted = await asyncio.to_thread(delete_alert_rule, rule_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="找不到指定的監控規則")
        return {"deleted": True, "rule_id": rule_id}

    @fastapi_app.post("/api/monitor/rules/{rule_id}/scan")
    async def api_scan_alert_rule(
        rule_id: int,
        advance_replay: bool = Query(default=False),
    ):
        try:
            return await asyncio.to_thread(
                scan_rule_once, rule_id, advance_replay=advance_replay
            )
        except LookupError as err:
            raise HTTPException(status_code=404, detail=str(err))
        except Exception as err:
            raise HTTPException(status_code=500, detail=f"掃描執行失敗：{err}")

    @fastapi_app.get("/api/monitor/alerts")
    async def api_list_alert_history(
        rule_id: int | None = Query(default=None),
        symbol: str | None = Query(default=None),
        status: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
    ):
        alerts = await asyncio.to_thread(
            list_alert_history,
            rule_id=rule_id,
            symbol=symbol,
            status=status,
            limit=limit,
        )
        return {"count": len(alerts), "alerts": alerts}

    @fastapi_app.post("/api/monitor/test-alert")
    async def api_send_test_alert(payload: ManualTestAlertRequest):
        return await asyncio.to_thread(
            send_manual_test_alert,
            message=payload.message,
            force_simulated=payload.force_simulated,
        )

    return fastapi_app


app = create_app()
