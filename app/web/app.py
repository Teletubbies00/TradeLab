import asyncio
import json
import sqlite3
import time
import urllib.error
import urllib.request
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app.agent import execute_agent, get_agent_config
from app.database import (
    create_session,
    delete_session,
    get_db_path,
    get_session,
    get_session_messages,
    initialize_database,
    list_sessions,
    open_connection,
    update_session_title,
)
from app.services.trade_service import (
    MAX_CSV_UPLOAD_BYTES,
    import_csv_content,
    preview_csv_content,
    query_trades,
)
from app.web.schemas import (
    ChatRequest,
    ChatResponse,
    SessionCreateRequest,
    SessionResponse,
    SessionUpdateRequest,
    SystemStatusResponse,
)

APP_VERSION = "0.4.0-m2"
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
        yield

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
        visible = [
            {
                "id": r["id"],
                "role": r["role"],
                "content": r["content"],
                "tool_calls": r["tool_calls"],
                "tool_name": r["tool_name"],
                "trace": r["trace"],
                "created_at": r["created_at"],
            }
            for r in rows
            if r["role"] != "system"
        ]
        return {"session": session, "messages": visible}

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
            try:
                result = await asyncio.to_thread(
                    execute_agent,
                    payload.message,
                    session_id=session_id,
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
                raise HTTPException(status_code=500, detail=str(err))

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
            )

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

    return fastapi_app


app = create_app()
