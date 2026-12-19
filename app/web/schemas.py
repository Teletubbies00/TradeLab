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

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("訊息內容不能為空")
        return cleaned


class ChatTraceStep(BaseModel):
    step: int
    tool_calls: list[dict[str, Any]]
    assistant_content: str = ""


class ChatResponse(BaseModel):
    session_id: str
    answer: str
    llm_calls: int
    elapsed_seconds: float
    tool_calls: list[str]
    steps: list[ChatTraceStep]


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
