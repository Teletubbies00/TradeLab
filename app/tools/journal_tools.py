import re
from typing import Any

from app.services.journal_service import (
    create_journal_draft,
    list_journals,
    search_candidate_trades as svc_search_candidate_trades,
)
from app.tools.registry import ToolParameterValidationError, ToolSpec


def search_candidate_trades(
    symbol: str | None = None,
    date: str | None = None,
    side: str | None = None,
    min_pnl: float | None = None,
    max_pnl: float | None = None,
    trade_id: int | None = None,
    limit: int = 10,
    *,
    _context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Search objective trades in SQLite to help link a journal entry."""
    db_path = (_context or {}).get("db_path")
    trades = svc_search_candidate_trades(
        symbol=symbol,
        date=date,
        side=side,
        min_pnl=min_pnl,
        max_pnl=max_pnl,
        trade_id=trade_id,
        limit=limit,
        db_path=db_path,
    )
    return {
        "count": len(trades),
        "trades": trades,
        "note": (
            "若有多筆候選交易且無法唯一確定，不得擅自挑選，"
            "請將候選清單交由使用者於確認卡片中選擇。"
        ),
    }


def prepare_trade_journal(
    raw_text: str,
    journal_type: str = "single_trade",
    title: str | None = None,
    journal_date: str | None = None,
    symbol: str | None = None,
    strategy_name: str | None = None,
    entry_reason: str | None = None,
    exit_reason: str | None = None,
    emotion_state: str | None = None,
    followed_rules: str = "unknown",
    mistakes: list[str] | None = None,
    reflection: str | None = None,
    tags: list[str] | None = None,
    trade_ids: list[int] | None = None,
    summary: str | None = None,
    *,
    _context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate a pending trade journal draft for user confirmation (never writes to trade_journals)."""
    ctx = _context or {}
    session_id = ctx.get("session_id")
    db_path = ctx.get("db_path")
    exact_raw_text = (ctx.get("raw_user_input") or "").strip() or raw_text

    # Extract explicit Chinese date (e.g. 2026 年 12 月 3 日) if model omitted journal_date
    eff_date = journal_date
    if not eff_date:
        dm = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", exact_raw_text)
        if dm:
            eff_date = f"{int(dm.group(1)):04d}-{int(dm.group(2)):02d}-{int(dm.group(3)):02d}"

    eff_emotion = emotion_state
    if eff_emotion and re.search(r"害怕錯過", eff_emotion):
        eff_emotion = "FOMO"
    elif not eff_emotion and re.search(r"\bFOMO\b|害怕錯過", exact_raw_text, re.IGNORECASE):
        eff_emotion = "FOMO"

    eff_exit_reason = exit_reason
    if eff_exit_reason and re.match(
        r"^\s*(?:最後|最終)?\s*(?:虧損|獲利|賠了?|賺了?|損益)\s*[+-]?\d+(?:\.\d+)?\s*$",
        eff_exit_reason,
    ):
        eff_exit_reason = None

    eff_reflection = (reflection or "").strip() or None
    if not eff_reflection:
        ref_m = re.search(r"((?:下次|未來|以後)[^。！!\n]+)", exact_raw_text)
        if ref_m:
            eff_reflection = ref_m.group(1).strip()
        elif journal_type == "reflection":
            cleaned_ref = re.sub(
                r"(記錄一篇(?:一般)?反思[，,：:\s]*|但?這篇?(?:暫時)?不需要?關聯任何交易[。.]?|建立草稿後.*儲存[。.]?)",
                "",
                exact_raw_text,
            ).strip(" ，,。.")
            if cleaned_ref:
                eff_reflection = cleaned_ref

    eff_strategy = strategy_name
    if not eff_strategy and re.search(r"\bFVG\b|Fair\s*Value\s*Gap", exact_raw_text, re.IGNORECASE):
        eff_strategy = "FVG"

    no_link_requested = bool(re.search(r"(不要關聯|不關聯|暫時不要關聯)", exact_raw_text))
    eff_trade_ids: list[int] = [] if no_link_requested else list(trade_ids or [])

    if eff_trade_ids:
        # Guard against LLM hallucinating database IDs not mentioned by the user
        hallucinated = [
            tid for tid in eff_trade_ids
            if not re.search(rf"(?<!\d){int(tid)}(?!\d)", exact_raw_text)
        ]
        if hallucinated:
            existing = svc_search_candidate_trades(
                trade_id=int(hallucinated[0]), limit=1, db_path=db_path
            )
            if not existing:
                raise ToolParameterValidationError(
                    f"偵測到未在使用者訊息中出現且不存在的交易 ID：{hallucinated}",
                    error_category="invalid_id",
                    bad_fields=["trade_ids"],
                    allowed_fields=[
                        "journal_type", "title", "journal_date", "raw_text", "summary",
                        "symbol", "strategy_name", "entry_reason", "exit_reason",
                        "emotion_state", "followed_rules", "mistakes", "reflection",
                        "tags", "trade_ids",
                    ],
                    hint=(
                        "使用者未提供交易 ID 數字，嚴禁猜測 trade_ids（例如 123456）。"
                        "請移除 trade_ids（省略不傳），保留商品、日期、情緒、策略、錯誤與反思，"
                        "由系統依商品/日期/方向/損益自動比對候選交易或先呼叫 search_candidate_trades。"
                    ),
                )

    # Suggest a unique candidate link in the draft when user explicitly asked to link
    if not no_link_requested and not eff_trade_ids and "關聯" in exact_raw_text:
        side_filter = "SHORT" if re.search(r"做空|空單|SHORT", exact_raw_text, re.IGNORECASE) else (
            "LONG" if re.search(r"做多|多單|LONG", exact_raw_text, re.IGNORECASE) else None
        )
        cands = svc_search_candidate_trades(
            symbol=symbol,
            date=eff_date,
            side=side_filter,
            limit=10,
            db_path=db_path,
        )
        if len(cands) > 1:
            loss_m = re.search(r"虧損\s*(\d+(?:\.\d+)?)", exact_raw_text)
            win_m = re.search(r"獲利\s*(\d+(?:\.\d+)?)", exact_raw_text)
            if loss_m:
                target_pnl = -float(loss_m.group(1))
                cands = [t for t in cands if abs(float(t["net_pnl"]) - target_pnl) < 1e-6]
            elif win_m:
                target_pnl = float(win_m.group(1))
                cands = [t for t in cands if abs(float(t["net_pnl"]) - target_pnl) < 1e-6]
        if len(cands) == 1:
            eff_trade_ids = [int(cands[0]["id"])]

    payload = {
        "journal_type": journal_type,
        "title": title,
        "journal_date": eff_date,
        "raw_text": exact_raw_text,
        "summary": summary or "",
        "symbol": symbol,
        "strategy_name": eff_strategy,
        "entry_reason": entry_reason,
        "exit_reason": eff_exit_reason,
        "emotion_state": eff_emotion,
        "followed_rules": followed_rules,
        "mistakes": mistakes or [],
        "reflection": eff_reflection,
        "tags": tags or [],
        "trade_ids": eff_trade_ids,
        "source": "chat",
    }

    if not session_id:
        return {
            "status": "preview_only",
            "message": "目前為無 Session 模式，僅產生日誌草稿預覽，尚未寫入資料庫。",
            "draft": payload,
        }

    draft_record = create_journal_draft(
        session_id=session_id,
        data=payload,
        db_path=db_path,
    )
    return {
        "status": "pending_confirmation",
        "message": "已建立日誌草稿，尚未正式儲存。請使用者於確認卡片檢視、修改並確認後才會寫入。",
        **draft_record,
    }


def query_trade_journals(
    symbol: str | None = None,
    strategy_name: str | None = None,
    emotion_state: str | None = None,
    mistake: str | None = None,
    tag: str | None = None,
    followed_rules: str | None = None,
    journal_type: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 20,
    *,
    _context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Query confirmed trade journals from SQLite."""
    db_path = (_context or {}).get("db_path")
    res = list_journals(
        symbol=symbol,
        strategy_name=strategy_name,
        emotion_state=emotion_state,
        mistake=mistake,
        tag=tag,
        followed_rules=followed_rules,
        journal_type=journal_type,
        date_from=date_from,
        date_to=date_to,
        page=1,
        page_size=max(1, min(int(limit), 50)),
        db_path=db_path,
    )
    return {
        "total": res["total"],
        "journals": res["items"],
    }


JOURNAL_TOOL_SPECS: list[ToolSpec] = [
    ToolSpec(
        name="search_candidate_trades",
        description=(
            "搜尋資料庫中的客觀交易紀錄，作為交易日誌關聯的候選交易。"
            "可依商品代碼、出場日期、多空方向、損益範圍或交易 ID 篩選。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "選填，商品代碼，例如 MNQ"},
                "date": {"type": "string", "description": "選填，出場日期 YYYY-MM-DD"},
                "side": {"type": "string", "description": "選填，LONG 或 SHORT"},
                "min_pnl": {"type": "number", "description": "選填，最小淨損益"},
                "max_pnl": {"type": "number", "description": "選填，最大淨損益"},
                "trade_id": {"type": "integer", "description": "選填，指定交易 ID"},
                "limit": {"type": "integer", "description": "選填，最多回傳筆數（預設 10）"},
            },
            "required": [],
        },
        handler=search_candidate_trades,
        requires_confirmation=False,
        pass_context=True,
    ),
    ToolSpec(
        name="prepare_trade_journal",
        description=(
            "根據使用者自然語言敘述建立「待確認的交易日誌草稿」，不會直接寫入正式日誌。"
            "務必區分「操作指令」（如：幫我記錄、暫時不要關聯任何交易）與「實際交易事實」。"
            "若使用者未提及出場理由，exit_reason 必須省略或留空，不得將操作指令填入 exit_reason。"
            "若使用者明確提及策略（如 FVG 回踩）或錯誤（如提前進場），應精準擷取至 strategy_name 與 mistakes。"
            "禁止自行推測或捏造使用者未提及的情緒（例如未說「懊悔」就不得填入或宣稱使用者感到懊悔）、策略或錯誤；"
            "AI 整理摘要必須明確區分「使用者自述」與「AI 整理」，不得將推論心理狀態當成使用者原話；未知欄位請省略，followed_rules 未提及時設為 unknown。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "raw_text": {"type": "string", "description": "必填，使用者的原始敘述文字"},
                "journal_type": {
                    "type": "string",
                    "description": "日誌類型：single_trade（單筆）、daily（每日）、reflection（自由反思）",
                },
                "title": {"type": "string", "description": "選填，日誌標題"},
                "journal_date": {"type": "string", "description": "選填，日誌日期 YYYY-MM-DD"},
                "symbol": {"type": "string", "description": "選填，商品代碼"},
                "strategy_name": {"type": "string", "description": "選填，使用者明確提及的策略名稱"},
                "entry_reason": {"type": "string", "description": "選填，進場理由"},
                "exit_reason": {"type": "string", "description": "選填，出場理由"},
                "emotion_state": {"type": "string", "description": "選填，使用者明確表達的情緒或心理狀態"},
                "followed_rules": {
                    "type": "string",
                    "description": "是否遵守規則：yes、no 或 unknown（未明確提及時必須為 unknown）",
                },
                "mistakes": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "選填，使用者明確提及的交易錯誤清單",
                },
                "reflection": {"type": "string", "description": "選填，反思與改善方向"},
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "選填，標籤清單",
                },
                "trade_ids": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "選填，已明確識別的關聯交易 ID 清單",
                },
                "summary": {"type": "string", "description": "選填，簡潔客觀的摘要"},
            },
            "required": ["raw_text"],
        },
        handler=prepare_trade_journal,
        requires_confirmation=False,
        pass_context=True,
    ),
    ToolSpec(
        name="query_trade_journals",
        description=(
            "查詢已確認儲存的交易日誌，支援依商品、策略、情緒、錯誤、標籤、規則遵守狀態與日期區間篩選。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "選填，商品代碼"},
                "strategy_name": {"type": "string", "description": "選填，策略名稱關鍵字"},
                "emotion_state": {"type": "string", "description": "選填，情緒關鍵字"},
                "mistake": {"type": "string", "description": "選填，錯誤關鍵字"},
                "tag": {"type": "string", "description": "選填，標籤關鍵字"},
                "followed_rules": {"type": "string", "description": "選填，yes、no 或 unknown"},
                "journal_type": {"type": "string", "description": "選填，single_trade、daily 或 reflection"},
                "date_from": {"type": "string", "description": "選填，起始日期 YYYY-MM-DD"},
                "date_to": {"type": "string", "description": "選填，結束日期 YYYY-MM-DD"},
                "limit": {"type": "integer", "description": "選填，最多回傳筆數"},
            },
            "required": [],
        },
        handler=query_trade_journals,
        requires_confirmation=False,
        pass_context=True,
    ),
]
