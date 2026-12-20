from typing import Any

from app.services.strategy_service import (
    create_strategy_draft,
    get_strategy_note,
    list_strategy_notes,
)
from app.tools.registry import ToolSpec


def prepare_strategy_note(
    raw_text: str,
    note_type: str = "idea",
    title: str | None = None,
    symbol: str | None = None,
    timeframe: str | None = None,
    strategy_name: str | None = None,
    summary: str | None = None,
    research_question: str | None = None,
    market_conditions: str | None = None,
    entry_rules: str | None = None,
    exit_rules: str | None = None,
    risk_rules: str | None = None,
    hypothesis: str | None = None,
    validation_method: str | None = None,
    research_result: str | None = None,
    evidence_limitations: str | None = None,
    evidence_sources: list[str] | None = None,
    tags: list[str] | None = None,
    status: str = "draft",
    *,
    _context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate a pending strategy/research note draft for user confirmation."""
    ctx = _context or {}
    session_id = ctx.get("session_id")
    db_path = ctx.get("db_path")
    exact_raw_text = (ctx.get("raw_user_input") or "").strip() or raw_text

    eff_conditions = (market_conditions or "").strip() or None
    if timeframe and timeframe.strip():
        tf_tag = f"時間級別: {timeframe.strip()}"
        if not eff_conditions:
            eff_conditions = tf_tag
        elif timeframe.strip() not in eff_conditions:
            eff_conditions = f"{tf_tag}；{eff_conditions}"

    eff_tags = list(tags or [])
    if timeframe and timeframe.strip() and timeframe.strip() not in eff_tags:
        eff_tags.append(timeframe.strip())

    eff_status = (status or "draft").strip() or "draft"
    if eff_status == "draft" and any(
        kw in exact_raw_text for kw in ("尚未驗證", "待驗證", "未驗證")
    ):
        eff_status = "pending_validation"

    payload = {
        "note_type": note_type,
        "title": title,
        "symbol": symbol,
        "strategy_name": strategy_name,
        "raw_text": exact_raw_text,
        "summary": summary or "",
        "research_question": research_question,
        "market_conditions": eff_conditions,
        "entry_rules": entry_rules,
        "exit_rules": exit_rules,
        "risk_rules": risk_rules,
        "hypothesis": hypothesis,
        "validation_method": validation_method,
        "research_result": research_result,
        "evidence_limitations": evidence_limitations,
        "evidence_sources": evidence_sources or [],
        "tags": eff_tags,
        "status": eff_status,
        "source": "chat",
    }

    if not session_id:
        return {
            "status": "preview_only",
            "message": "目前為無 Session 模式，僅產生策略研究草稿預覽，尚未寫入資料庫。",
            "draft": payload,
        }

    draft_record = create_strategy_draft(
        session_id=session_id,
        data=payload,
        action_type="create",
        db_path=db_path,
    )
    return {
        "status": "pending_confirmation",
        "message": "已建立策略研究草稿，尚未正式儲存。請使用者於確認卡片檢視、修改並確認後才會寫入知識庫。",
        **draft_record,
    }


def query_strategy_notes(
    symbol: str | None = None,
    strategy_name: str | None = None,
    tag: str | None = None,
    keyword: str | None = None,
    status: str | None = None,
    note_type: str | None = None,
    limit: int = 20,
    *,
    _context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Query saved strategy and research notes from SQLite."""
    db_path = (_context or {}).get("db_path")
    res = list_strategy_notes(
        symbol=symbol,
        strategy_name=strategy_name,
        tag=tag,
        keyword=keyword,
        status=status,
        note_type=note_type,
        page=1,
        page_size=max(1, min(int(limit), 50)),
        db_path=db_path,
    )
    return {
        "total": res["total"],
        "notes": res["items"],
    }


def get_strategy_note_detail(
    note_id: int,
    *,
    _context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fetch full details of a specific strategy/research note."""
    if isinstance(note_id, bool) or not isinstance(note_id, int) or note_id <= 0:
        raise ValueError("note_id 必須為正整數")
    db_path = (_context or {}).get("db_path")
    note = get_strategy_note(note_id, db_path=db_path)
    if not note:
        return {"found": False, "note_id": note_id, "note": None}
    return {"found": True, "note": note}


def prepare_strategy_update(
    note_id: int,
    raw_text: str | None = None,
    summary: str | None = None,
    research_result: str | None = None,
    evidence_limitations: str | None = None,
    evidence_sources: list[str] | None = None,
    status: str | None = None,
    tags: list[str] | None = None,
    *,
    _context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Prepare a pending update draft for an existing strategy note (requires confirmation)."""
    if isinstance(note_id, bool) or not isinstance(note_id, int) or note_id <= 0:
        raise ValueError("note_id 必須為正整數")

    ctx = _context or {}
    session_id = ctx.get("session_id")
    db_path = ctx.get("db_path")

    updates = {
        "raw_text": raw_text,
        "summary": summary,
        "research_result": research_result,
        "evidence_limitations": evidence_limitations,
        "evidence_sources": evidence_sources,
        "status": status,
        "tags": tags,
    }
    clean_updates = {k: v for k, v in updates.items() if v is not None}

    if not session_id:
        return {
            "status": "preview_only",
            "message": "目前為無 Session 模式，僅產生策略更新預覽，尚未寫入資料庫。",
            "target_note_id": note_id,
            "updates": clean_updates,
        }

    draft_record = create_strategy_draft(
        session_id=session_id,
        data=clean_updates,
        action_type="update",
        target_note_id=note_id,
        db_path=db_path,
    )
    return {
        "status": "pending_confirmation",
        "message": f"已建立策略紀錄 #{note_id} 的更新草稿，請使用者確認後才會套用變更。",
        **draft_record,
    }


STRATEGY_TOOL_SPECS: list[ToolSpec] = [
    ToolSpec(
        name="prepare_strategy_note",
        description=(
            "根據使用者敘述建立「待確認的策略或研究想法草稿」，不會直接寫入正式知識庫。"
            "若使用者提出尚未回測或尚未驗證的想法，note_type 應設為 hypothesis 或 idea，"
            "status 應設為 pending_validation（待驗證），不得宣稱該策略已經有效。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "raw_text": {"type": "string", "description": "必填，使用者原始敘述"},
                "note_type": {
                    "type": "string",
                    "description": "紀錄類型：strategy（策略）、idea（研究想法）、hypothesis（研究假設）、finding（研究發現）",
                },
                "title": {"type": "string", "description": "選填，標題"},
                "symbol": {"type": "string", "description": "選填，適用商品代碼"},
                "timeframe": {"type": "string", "description": "選填，適用時間級別（如 15m、1h）"},
                "strategy_name": {"type": "string", "description": "選填，策略名稱（FVG 指 Fair Value Gap）"},
                "summary": {"type": "string", "description": "選填，AI 整理摘要"},
                "research_question": {"type": "string", "description": "選填，研究問題"},
                "market_conditions": {"type": "string", "description": "選填，策略適用條件"},
                "entry_rules": {"type": "string", "description": "選填，進場規則"},
                "exit_rules": {"type": "string", "description": "選填，出場規則"},
                "risk_rules": {"type": "string", "description": "選填，風險管理規則"},
                "hypothesis": {"type": "string", "description": "選填，待驗證假設"},
                "validation_method": {"type": "string", "description": "選填，驗證方式"},
                "research_result": {"type": "string", "description": "選填，研究結果"},
                "evidence_limitations": {"type": "string", "description": "選填，證據限制"},
                "evidence_sources": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "選填，證據來源",
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "選填，標籤清單",
                },
                "status": {
                    "type": "string",
                    "description": "研究狀態：draft（待整理）、pending_validation（待驗證）、researching（研究中）、completed（已完成研究）、archived（暫停或封存）",
                },
            },
            "required": ["raw_text"],
        },
        handler=prepare_strategy_note,
        requires_confirmation=False,
        pass_context=True,
    ),
    ToolSpec(
        name="query_strategy_notes",
        description=(
            "查詢使用者已保存的策略知識庫與研究想法，可依商品、策略名稱、標籤、關鍵字、研究狀態及紀錄類型篩選。"
            "當使用者詢問過去保存的研究想法或策略時必須呼叫此工具，不得憑記憶捏造不存在的紀錄。"
            "除非使用者明確指定紀錄類型或狀態，否則請勿自行加上 note_type 或 status 篩選（例如問「關於 FVG 的研究想法」時，僅傳入 keyword='FVG' 即可，避免漏查 hypothesis/strategy/finding）。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "選填，商品代碼"},
                "strategy_name": {"type": "string", "description": "選填，策略名稱"},
                "tag": {"type": "string", "description": "選填，標籤"},
                "keyword": {"type": "string", "description": "選填，關鍵字（例如 FVG）"},
                "status": {
                    "type": "string",
                    "enum": ["draft", "pending_validation", "researching", "completed", "archived"],
                    "description": "選填，研究狀態：draft、pending_validation、researching、completed、archived",
                },
                "note_type": {
                    "type": "string",
                    "enum": ["strategy", "idea", "hypothesis", "finding"],
                    "description": "選填，紀錄類型：strategy、idea、hypothesis、finding",
                },
                "limit": {"type": "integer", "description": "選填，最多回傳筆數"},
            },
            "required": [],
        },
        handler=query_strategy_notes,
        requires_confirmation=False,
        pass_context=True,
    ),
    ToolSpec(
        name="get_strategy_note_detail",
        description="讀取指定 ID 的策略或研究紀錄完整內容。",
        parameters={
            "type": "object",
            "properties": {
                "note_id": {"type": "integer", "description": "必填，策略研究紀錄 ID"},
            },
            "required": ["note_id"],
        },
        handler=get_strategy_note_detail,
        requires_confirmation=False,
        pass_context=True,
    ),
    ToolSpec(
        name="prepare_strategy_update",
        description=(
            "為既有的策略研究紀錄建立「待確認的更新草稿」（例如補充研究結果或變更研究狀態），"
            "不會直接修改資料庫，須經使用者確認。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "note_id": {"type": "integer", "description": "必填，欲更新的研究紀錄 ID"},
                "raw_text": {"type": "string", "description": "選填，更新後的原始敘述"},
                "summary": {"type": "string", "description": "選填，更新後的摘要"},
                "research_result": {"type": "string", "description": "選填，研究結果"},
                "evidence_limitations": {"type": "string", "description": "選填，證據限制"},
                "evidence_sources": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "選填，證據來源",
                },
                "status": {"type": "string", "description": "選填，研究狀態"},
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "選填，標籤清單",
                },
            },
            "required": ["note_id"],
        },
        handler=prepare_strategy_update,
        requires_confirmation=False,
        pass_context=True,
    ),
]
