from typing import Any
from pydantic import BaseModel, Field, field_validator


class SessionCreateRequest(BaseModel):
    title: str | None = Field(default="新對話", max_length=100)

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str | None) -> str:
        if value is None or not value.strip():
            return "新對話"
        return value.strip()


class SessionUpdateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=100)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("對話標題不能為空")
        return cleaned


class SessionResponse(BaseModel):
    id: str
    title: str
    created_at: str
    updated_at: str


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    regenerate: bool = Field(default=False)

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("訊息內容不能為空")
        return cleaned


class MessageFeedbackRequest(BaseModel):
    rating: str = Field(..., pattern="^(up|down|none)$")


class ChatTraceStep(BaseModel):
    step: int
    tool_calls: list[dict[str, Any]]
    assistant_content: str = ""
    routing: dict[str, Any] | None = None


class ChatResponse(BaseModel):
    session_id: str
    answer: str
    llm_calls: int
    elapsed_seconds: float
    tool_calls: list[str]
    steps: list[ChatTraceStep]
    drafts: list[dict[str, Any]] = Field(default_factory=list)
    routing: dict[str, Any] | None = None
    recovery_events: list[dict[str, Any]] = Field(default_factory=list)


class JournalPayload(BaseModel):
    journal_type: str = Field(default="single_trade")
    title: str | None = Field(default=None, max_length=200)
    journal_date: str | None = Field(default=None)
    raw_text: str = Field(..., min_length=1, max_length=10000)
    summary: str | None = Field(default="", max_length=2000)
    symbol: str | None = Field(default=None, max_length=32)
    strategy_name: str | None = Field(default=None, max_length=100)
    entry_reason: str | None = Field(default=None, max_length=2000)
    exit_reason: str | None = Field(default=None, max_length=2000)
    emotion_state: str | None = Field(default=None, max_length=200)
    followed_rules: str = Field(default="unknown")
    mistakes: list[str] = Field(default_factory=list)
    reflection: str | None = Field(default=None, max_length=4000)
    tags: list[str] = Field(default_factory=list)
    trade_ids: list[int] = Field(default_factory=list)


class JournalUpdatePayload(BaseModel):
    journal_type: str | None = None
    title: str | None = Field(default=None, max_length=200)
    journal_date: str | None = None
    raw_text: str | None = Field(default=None, max_length=10000)
    summary: str | None = Field(default=None, max_length=2000)
    symbol: str | None = Field(default=None, max_length=32)
    strategy_name: str | None = Field(default=None, max_length=100)
    entry_reason: str | None = Field(default=None, max_length=2000)
    exit_reason: str | None = Field(default=None, max_length=2000)
    emotion_state: str | None = Field(default=None, max_length=200)
    followed_rules: str | None = None
    mistakes: list[str] | None = None
    reflection: str | None = Field(default=None, max_length=4000)
    tags: list[str] | None = None
    trade_ids: list[int] | None = None


class SystemStatusResponse(BaseModel):
    version: str
    status: str
    model: str
    ollama_url: str
    ollama_connected: bool
    model_available: bool
    db_connected: bool
    db_path: str
    trade_count: int
    session_count: int
    error: str | None = None


class StrategyNotePayload(BaseModel):
    note_type: str = Field(default="idea")
    title: str | None = Field(default=None, max_length=200)
    symbol: str | None = Field(default=None, max_length=32)
    strategy_name: str | None = Field(default=None, max_length=100)
    raw_text: str = Field(..., min_length=1, max_length=10000)
    summary: str | None = Field(default="", max_length=2000)
    research_question: str | None = Field(default=None, max_length=2000)
    market_conditions: str | None = Field(default=None, max_length=2000)
    entry_rules: str | None = Field(default=None, max_length=4000)
    exit_rules: str | None = Field(default=None, max_length=4000)
    risk_rules: str | None = Field(default=None, max_length=2000)
    hypothesis: str | None = Field(default=None, max_length=2000)
    validation_method: str | None = Field(default=None, max_length=2000)
    research_result: str | None = Field(default=None, max_length=4000)
    evidence_limitations: str | None = Field(default=None, max_length=2000)
    evidence_sources: list[str] = Field(default_factory=list)
    backtest_ref_id: int | None = None
    tags: list[str] = Field(default_factory=list)
    status: str = Field(default="draft")


class StrategyNoteUpdatePayload(BaseModel):
    note_type: str | None = None
    title: str | None = Field(default=None, max_length=200)
    symbol: str | None = Field(default=None, max_length=32)
    strategy_name: str | None = Field(default=None, max_length=100)
    raw_text: str | None = Field(default=None, max_length=10000)
    summary: str | None = Field(default=None, max_length=2000)
    research_question: str | None = Field(default=None, max_length=2000)
    market_conditions: str | None = Field(default=None, max_length=2000)
    entry_rules: str | None = Field(default=None, max_length=4000)
    exit_rules: str | None = Field(default=None, max_length=4000)
    risk_rules: str | None = Field(default=None, max_length=2000)
    hypothesis: str | None = Field(default=None, max_length=2000)
    validation_method: str | None = Field(default=None, max_length=2000)
    research_result: str | None = Field(default=None,max_length=4000)
    evidence_limitations: str | None = Field(default=None, max_length=2000)
    evidence_sources: list[str] | None = None
    backtest_ref_id: int | None = None
    tags: list[str] | None = None
    status: str | None = None


class FVGResearchRequest(BaseModel):
    dataset_id: int = Field(..., ge=1)
    direction: str = Field(default="ALL")
    min_size: float = Field(default=0.0, ge=0.0)
    tick_size: float | None = Field(default=None, gt=0.0)
    lookahead_bars: int = Field(default=20, ge=1, le=500)
    start_time: str | None = None
    end_time: str | None = None


class FVGBacktestRequest(BaseModel):
    dataset_id: int = Field(..., ge=1)
    direction: str = Field(default="ALL")
    start_time: str | None = None
    end_time: str | None = None
    min_fvg_size: float = Field(default=0.0, ge=0.0)
    entry_mode: str = Field(default="limit_pullback")
    entry_level: str = Field(default="mid_50")
    order_expiry_bars: int = Field(default=10, ge=1, le=500)
    stop_buffer_ticks: int = Field(default=0, ge=0)
    reward_risk_ratio: float = Field(default=2.0, gt=0.0)
    max_hold_bars: int = Field(default=30, ge=1, le=1000)
    quantity: int = Field(default=1, ge=1)
    tick_size: float | None = Field(default=None, gt=0.0)
    tick_value: float | None = Field(default=None, gt=0.0)
    fee_per_side: float = Field(default=0.0, ge=0.0)
    slippage_ticks: float = Field(default=0.0, ge=0.0)
    strategy_note_id: int | None = Field(default=None, ge=1)


class LinkStrategyRequest(BaseModel):
    strategy_note_id: int = Field(..., ge=1)


class AlertRulePayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    symbol: str = Field(..., min_length=1, max_length=32)
    timeframe: str = Field(default="15m")
    feed_type: str = Field(default="replay")
    source_ref: str = Field(default="", max_length=500)
    pattern_type: str = Field(default="fvg")
    direction: str = Field(default="ALL")
    min_size: float = Field(default=0.0, ge=0.0)
    poll_interval_seconds: int = Field(default=60, ge=5, le=86400)
    notify_channel: str = Field(default="telegram")
    enabled: bool = Field(default=True)
    replay_cursor: int = Field(default=3, ge=3)


class AlertRuleUpdatePayload(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    symbol: str | None = Field(default=None, min_length=1, max_length=32)
    timeframe: str | None = None
    feed_type: str | None = None
    source_ref: str | None = Field(default=None, max_length=500)
    direction: str | None = None
    min_size: float | None = Field(default=None, ge=0.0)
    poll_interval_seconds: int | None = Field(default=None, ge=5, le=86400)
    notify_channel: str | None = None
    enabled: bool | None = None
    replay_cursor: int | None = Field(default=None, ge=3)


class AlertDraftConfirmRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    symbol: str | None = Field(default=None, min_length=1, max_length=32)
    timeframe: str | None = None
    feed_type: str | None = None
    source_ref: str | None = Field(default=None, max_length=500)
    direction: str | None = None
    min_size: float | None = Field(default=None, ge=0.0)
    poll_interval_seconds: int | None = Field(default=None, ge=5, le=86400)
    notify_channel: str | None = None
    enabled: bool | None = None


class ManualTestAlertRequest(BaseModel):
    message: str | None = Field(default=None, max_length=1000)
    force_simulated: bool = Field(default=False)
