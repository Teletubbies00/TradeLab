from dataclasses import dataclass, field
from typing import Any, Callable


class ConfirmationRequiredError(PermissionError):
    """Raised when a mutating tool is invoked without explicit user confirmation."""


@dataclass(frozen=True)
class ToolSpec:
    """Definition and handler metadata for an Agent tool."""

    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., Any]
    requires_confirmation: bool = False
    pass_context: bool = False

    def to_ollama_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    """Central registry for Agent tool schemas and safe execution."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if not spec.name or not spec.name.strip():
            raise ValueError("工具名稱不能為空")
        if spec.name in self._tools:
            raise ValueError(f"工具已重複註冊：{spec.name}")
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec:
        if name not in self._tools:
            raise ValueError(f"未知工具：{name}")
        return self._tools[name]

    def list_names(self) -> list[str]:
        return list(self._tools.keys())

    def get_ollama_tools(self) -> list[dict[str, Any]]:
        return [spec.to_ollama_schema() for spec in self._tools.values()]

    def execute(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        confirmed: bool = False,
        context: dict[str, Any] | None = None,
    ) -> Any:
        spec = self.get(name)

        if arguments is None:
            parsed_args: dict[str, Any] = {}
        elif isinstance(arguments, dict):
            parsed_args = dict(arguments)
        else:
            raise TypeError("工具參數必須為 JSON 物件")

        if spec.requires_confirmation and not confirmed:
            raise ConfirmationRequiredError(
                f"工具 {name} 會寫入資料，必須先取得使用者確認才能執行"
            )

        required_fields = spec.parameters.get("required", [])
        required_set = set(required_fields)
        for key, val in list(parsed_args.items()):
            if (
                key not in required_set
                and isinstance(val, str)
                and val.strip().lower() in {"<nil>", "nil", "null", "none", "<null>"}
            ):
                parsed_args[key] = None

        for field_name in required_fields:
            if field_name not in parsed_args or parsed_args[field_name] is None:
                raise ValueError(f"缺少必要參數：{field_name}")

        allowed_props = set(spec.parameters.get("properties", {}).keys())
        unexpected = [key for key in parsed_args if key not in allowed_props]
        if unexpected:
            raise ValueError(f"包含未定義的參數：{', '.join(unexpected)}")

        if spec.pass_context:
            return spec.handler(_context=context or {}, **parsed_args)
        return spec.handler(**parsed_args)
