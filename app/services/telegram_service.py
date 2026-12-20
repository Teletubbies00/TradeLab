import json
import os
import urllib.error
import urllib.request
from typing import Any, Callable


def _redact_token(text: str, token: str | None) -> str:
    if not token:
        return text
    return text.replace(token, "***REDACTED***")


def get_telegram_config() -> tuple[str | None, str | None]:
    """Read Telegram Bot Token and Chat ID from environment variables."""
    token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip() or None
    chat_id = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip() or None
    return token, chat_id


def check_telegram_status(
    *,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Check Telegram configuration and Bot API connectivity without exposing the token."""
    token, chat_id = get_telegram_config()
    if not token or not chat_id:
        return {
            "configured": False,
            "token_set": bool(token),
            "chat_id_set": bool(chat_id),
            "connected": False,
            "mode": "simulated",
            "bot_username": None,
            "error": "尚未設定 TELEGRAM_BOT_TOKEN 或 TELEGRAM_CHAT_ID，將使用本地模擬通知。",
        }

    url = f"https://api.telegram.org/bot{token}/getMe"
    req = urllib.request.Request(url, method="GET")
    try:
        if opener is not None:
            data = opener(req, timeout=5)
        else:
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.load(resp)
        if not data.get("ok"):
            return {
                "configured": True,
                "token_set": True,
                "chat_id_set": True,
                "connected": False,
                "mode": "telegram",
                "bot_username": None,
                "error": f"Telegram getMe 回傳失敗：{data.get('description', '未知錯誤')}",
            }
        username = (data.get("result") or {}).get("username")
        return {
            "configured": True,
            "token_set": True,
            "chat_id_set": True,
            "connected": True,
            "mode": "telegram",
            "bot_username": username,
            "error": None,
        }
    except Exception as err:
        return {
            "configured": True,
            "token_set": True,
            "chat_id_set": True,
            "connected": False,
            "mode": "telegram",
            "bot_username": None,
            "error": _redact_token(f"Telegram 連線檢查失敗：{err}", token),
        }


def send_telegram_message(
    text: str,
    *,
    force_simulated: bool = False,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Send a Telegram message or fall back to simulated mode when unconfigured."""
    token, chat_id = get_telegram_config()
    if force_simulated or not token or not chat_id:
        return {
            "status": "simulated",
            "error": None,
        }

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        if opener is not None:
            data = opener(req, timeout=10)
        else:
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status != 200:
                    return {
                        "status": "failed",
                        "error": f"Telegram HTTP 狀態異常：{resp.status}",
                    }
                data = json.load(resp)

        if data.get("ok"):
            return {"status": "sent", "error": None}
        return {
            "status": "failed",
            "error": str(data.get("description") or "Telegram API 回傳 ok=false"),
        }
    except TimeoutError:
        return {
            "status": "delivery_unknown",
            "error": "Telegram API 請求逾時，無法確認是否已送達（為避免重複轟炸，不自動重送）。",
        }
    except urllib.error.HTTPError as err:
        return {
            "status": "failed",
            "error": _redact_token(f"Telegram HTTP 錯誤 ({err.code})", token),
        }
    except urllib.error.URLError as err:
        reason_str = str(err.reason)
        if "timed out" in reason_str.lower():
            return {
                "status": "delivery_unknown",
                "error": "Telegram API 網路逾時，無法確認是否已送達。",
            }
        return {
            "status": "failed",
            "error": _redact_token(f"Telegram 連線錯誤：{reason_str}", token),
        }
    except Exception as err:
        return {
            "status": "failed",
            "error": _redact_token(f"Telegram 發送異常：{err}", token),
        }
