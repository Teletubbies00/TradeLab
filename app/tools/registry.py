from dataclasses import dataclass, field
from typing import Any, Callable


class ConfirmationRequiredError(PermissionError):
    """Raised when a mutating tool is invoked without explicit user confirmation."""


class ToolParameterValidationError(ValueError):
    """Structured parameter validation error for bounded Agent tool call recovery."""

    def __init__(
        self,
        message: str,
        *,
        error_category: str,
        bad_fields: list[str] | None = None,
        allowed_fields: list[str] | None = None,
        schema_summary: dict[str, Any] | None = None,
        hint: str = "",
    ) -> None:
        super().__init__(message)
        self.error_category = error_category
        self.bad_fields = bad_fields or []
        self.allowed_fields = allowed_fields or []
        self.schema_summary = schema_summary or {}
        self.hint = hint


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

        props = spec.parameters.get("properties", {})
        required_fields = spec.parameters.get("required", [])
        required_set = set(required_fields)
        allowed_list = list(props.keys())
        schema_summary = {
            k: {
                "type": v.get("type", "any"),
                **({"enum": v["enum"]} if "enum" in v else {}),
                "description": v.get("description", ""),
            }
            for k, v in props.items()
        }

        for key, val in list(parsed_args.items()):
            if (
                key not in required_set
                and isinstance(val, str)
                and val.strip().lower() in {"<nil>", "nil", "null", "none", "<null>"}
            ):
                parsed_args[key] = None

        missing = [
            field_name
            for field_name in required_fields
            if field_name not in parsed_args or parsed_args[field_name] is None
        ]
        if missing:
            raise ToolParameterValidationError(
                f"缺少必要參數：{', '.join(missing)}",
                error_category="missing_required",
                bad_fields=missing,
                allowed_fields=allowed_list,
                schema_summary=schema_summary,
                hint=f"請補齊必填參數 {', '.join(missing)}，不可猜測未提供的數值。",
            )

        allowed_props = set(props.keys())
        unexpected = [key for key in parsed_args if key not in allowed_props]
        if unexpected:
            raise ToolParameterValidationError(
                f"包含未定義的參數：{', '.join(unexpected)}",
                error_category="unknown_parameter",
                bad_fields=unexpected,
                allowed_fields=allowed_list,
                schema_summary=schema_summary,
                hint=f"請僅使用合法參數：{', '.join(allowed_list)}；若使用者需求無法對應至合法參數，請向使用者說明限制。",
            )

        for key, val in parsed_args.items():
            if val is None:
                continue
            prop_schema = props.get(key, {})
            expected_type = prop_schema.get("type")
            type_ok = True
            if expected_type == "integer":
                type_ok = isinstance(val, int) and not isinstance(val, bool)
            elif expected_type == "number":
                type_ok = isinstance(val, (int, float)) and not isinstance(val, bool)
            elif expected_type == "string":
                type_ok = isinstance(val, str)
            elif expected_type == "boolean":
                type_ok = isinstance(val, bool)
            elif expected_type == "array":
                type_ok = isinstance(val, list)
            if not type_ok:
                raise ToolParameterValidationError(
                    f"參數 {key} 型別錯誤，預期為 {expected_type}",
                    error_category="type_error",
                    bad_fields=[key],
                    allowed_fields=allowed_list,
                    schema_summary=schema_summary,
                    hint=f"請將參數 {key} 修正為 {expected_type} 型別。",
                )
            if "enum" in prop_schema and val not in prop_schema["enum"]:
                raise ToolParameterValidationError(
                    f"參數 {key} 值「{val}」不合法，必須為 {', '.join(map(str, prop_schema['enum']))}",
                    error_category="invalid_enum",
                    bad_fields=[key],
                    allowed_fields=allowed_list,
                    schema_summary=schema_summary,
                    hint=f"參數 {key} 僅允許：{', '.join(map(str, prop_schema['enum']))}。",
                )

        if spec.pass_context:
            return spec.handler(_context=context or {}, **parsed_args)
        return spec.handler(**parsed_args)
