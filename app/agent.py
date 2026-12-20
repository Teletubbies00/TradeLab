import json
import os
import re
import sqlite3
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from app.database import append_message, get_db_path, get_session, get_session_messages, open_connection
from app.router import RouteDecision, route_intent
from app.tools import (
    ConfirmationRequiredError,
    ToolParameterValidationError,
    ToolRegistry,
    create_default_registry,
)


OLLAMA_URL = os.environ.get("OLLAMA_BASE_URL", "http://172.18.160.1:11435")
MODEL = os.environ.get("TRADELAB_MODEL", "qwen3:8b")

_SIMPLIFIED_TO_TRADITIONAL = str.maketrans(
    {
        "记": "記", "录": "錄", "确": "確", "认": "認", "亏": "虧", "损": "損",
        "获": "獲", "胜": "勝", "负": "負", "净": "淨", "策": "策", "略": "略",
        "假": "假", "设": "設", "回": "回", "测": "測", "观": "觀", "察": "察",
        "样": "樣", "执": "執", "行": "行", "纪": "紀", "律": "律", "进": "進",
        "场": "場", "出": "出", "错": "錯", "误": "誤", "标": "標", "签": "籤",
        "情": "情", "绪": "緒", "联": "聯", "关": "關", "联": "聯", "条": "條",
        "件": "件", "数": "數", "据": "據", "统": "統", "计": "計", "结": "結",
        "果": "果", "资": "資", "料": "料", "库": "庫", "存": "存", "储": "儲",
        "草": "草", "稿": "稿", "验": "驗", "证": "證", "研": "研", "究": "究",
        "交": "交", "易": "易", "报": "報", "告": "告", "单": "單", "笔": "筆",
        "总": "總", "均": "均", "值": "值", "率": "率", "风": "風", "险": "險",
        "控": "控", "制": "制", "限": "限", "期": "期", "间": "間", "范": "範",
        "围": "圍", "说": "說", "明": "明", "显": "顯", "示": "示", "提": "提",
        "醒": "醒", "警": "警", "建": "建", "议": "議", "思": "思", "考": "考",
        "应": "應", "该": "該", "须": "須", "必": "必", "无": "無", "法": "法",
        "仅": "僅", "为": "為", "与": "與", "或": "或", "及": "及", "对": "對",
        "于": "於", "从": "從", "向": "向", "并": "並", "且": "且", "但": "但",
        "因": "因", "所": "所", "以": "以", "如": "如", "若": "若", "当": "當",
        "后": "後", "前": "前", "内": "內", "外": "外", "间": "間", "中": "中",
        "上": "上", "下": "下", "左": "左", "右": "右", "多": "多", "空": "空",
        "头": "頭", "长": "長", "短": "短", "高": "高", "低": "低", "大": "大",
        "小": "小", "新": "新", "旧": "舊", "好": "好", "坏": "壞", "真": "真",
        "实": "實", "虚": "虛", "伪": "偽", "全": "全", "部": "部", "分": "分",
        "组": "組", "类": "類", "型": "型", "态": "態", "状": "狀", "况": "況",
        "问": "問", "题": "題", "答": "答", "案": "案", "编": "編", "号": "號",
        "名": "名", "称": "稱", "内": "內", "容": "容", "摘": "摘", "要": "要",
        "详": "詳", "细": "細", "列": "列", "表": "表", "图": "圖", "格": "格",
        "项": "項", "目": "目", "选": "選", "择": "擇", "筛": "篩", "查": "查",
        "询": "詢", "搜": "搜", "索": "索", "找": "找", "到": "到", "未": "未",
        "已": "已", "正": "正", "在": "在", "将": "將", "会": "會", "能": "能",
        "可": "可", "请": "請", "您": "您", "你": "你", "我": "我", "们": "們",
        "他": "他", "她": "她", "它": "它", "这": "這", "那": "那", "哪": "哪",
        "个": "個", "些": "些", "每": "每", "各": "各", "另": "另", "其": "其",
        "他": "他", "还": "還", "也": "也", "都": "都", "就": "就", "才": "才",
        "只": "只", "再": "再", "又": "又", "更": "更", "最": "最", "很": "很",
        "极": "極", "太": "太", "较": "較", "略": "略", "约": "約",
        "达": "達", "超": "超", "过": "過", "足": "足", "够": "夠", "缺": "缺",
        "少": "少", "漏": "漏", "补": "補", "充": "充", "添": "添", "加": "加",
        "删": "刪", "除": "除", "移": "移", "改": "改", "变": "變", "换": "換",
        "替": "替", "保": "保", "留": "留", "持": "持", "续": "續", "停": "停",
        "止": "止", "开": "開", "始": "始", "结": "結", "束": "束", "完": "完",
        "成": "成", "失": "失", "败": "敗", "错": "錯", "误": "誤", "异": "異",
        "常": "常", "正": "正", "规": "規", "则": "則", "标": "標", "准": "準",
        "系": "系", "统": "統", "模": "模", "拟": "擬", "真": "真", "实": "實",
        "历": "歷", "史": "史", "即": "即", "时": "時", "实": "實", "现": "現",
        "连": "連", "接": "接", "断": "斷", "网": "網", "络": "絡", "服": "服",
        "务": "務", "器": "器", "端": "端", "口": "口", "路": "路", "径": "徑",
        "文": "文", "件": "件", "夹": "夾", "目": "目", "录": "錄", "页": "頁",
        "面": "面", "界": "界", "窗": "窗", "口": "口", "按": "按", "钮": "鈕",
        "卡": "卡", "片": "片", "点": "點", "击": "擊", "输": "輸", "入": "入",
        "出": "出", "传": "傳", "送": "送", "收": "收", "取": "取", "得": "得",
        "给": "給", "予": "予", "帮": "幫", "助": "助", "支": "支", "持": "持",
        "处": "處", "理": "理", "运": "運", "算": "算", "逻": "邏", "辑": "輯",
        "价": "價", "格": "格", "线": "線", "棒": "棒", "根": "根",
        "区": "區", "触": "觸", "及": "及", "补": "補", "满": "滿", "截": "截",
        "尾": "尾", "排": "排", "除": "除", "纳": "納", "入": "入", "计": "計",
        "算": "算", "母": "母", "子": "子", "比": "比", "例": "例", "率": "率",
        "差": "差", "异": "異", "度": "度", "量": "量", "化": "化", "级": "級",
        "别": "別", "周": "週", "期": "期", "钟": "鐘", "小": "小", "时": "時",
        "天": "天", "日": "日", "月": "月", "年": "年", "号": "號", "份": "份",
        "积": "積", "累": "累", "撤": "撤", "退": "退", "滑": "滑", "价": "價",
        "手": "手", "续": "續", "费": "費", "佣": "佣", "金": "金", "币": "幣",
        "元": "元", "美": "美", "元": "元", "点": "點", "数": "數", "额": "額",
        "资": "資", "本": "本", "金": "金", "仓": "倉", "位": "位", "持": "持",
        "有": "有", "挂": "掛", "单": "單", "限": "限", "市": "市", "价": "價",
        "止": "止", "损": "損", "盈": "盈", "利": "利", "目": "目", "标": "標",
        "倍": "倍", "数": "數", "缓": "緩", "冲": "衝", "跳": "跳", "空": "空",
        "缺": "缺", "口": "口", "歧": "歧", "义": "義", "序": "序", "顺": "順",
        "监": "監", "控": "控", "警": "警", "报": "報", "通": "通", "知": "知",
        "轮": "輪", "询": "詢", "启": "啟", "动": "動", "停": "停", "用": "用",
        "禁": "禁", "止": "止", "允": "允", "许": "許", "限": "限", "制": "制",
        "隔": "隔", "离": "離", "权": "權", "限": "限", "安": "安", "全": "全",
        "护": "護", "栏": "欄", "防": "防", "止": "止", "重": "重", "复": "複",
        "幂": "冪", "等": "等", "性": "性", "错": "錯", "误": "誤", "异": "異",
        "常": "常", "恢": "恢", "复": "復", "重": "重", "试": "試", "退": "退",
        "避": "避", "降": "降", "级": "級", "回": "回", "退": "退", "备": "備",
        "份": "份", "归": "歸", "档": "檔", "封": "封", "存": "存", "导": "導",
        "入": "入", "出": "出", "转": "轉", "换": "換", "映": "映", "射": "射",
        "解": "解", "析": "析", "提": "提", "取": "取", "整": "整", "理": "理",
        "归": "歸", "纳": "納", "总": "總", "结": "結", "推": "推", "论": "論",
        "因": "因", "果": "果", "关": "關", "系": "係", "相": "相", "关": "關",
        "独": "獨", "立": "立", "验": "驗", "证": "證", "评": "評", "估": "估",
        "盲": "盲", "测": "測", "交": "交", "付": "付", "版": "版", "本": "本",
    }
)


def _to_traditional_chinese(text: str) -> str:
    """Convert stray simplified Chinese characters in LLM prose to Traditional Chinese, preserving code spans."""
    if not text:
        return text
    parts = re.split(r"(```[\s\S]*?```|`[^`]+`)", text)
    for idx in range(0, len(parts), 2):
        parts[idx] = parts[idx].translate(_SIMPLIFIED_TO_TRADITIONAL)
    return "".join(parts)


SYSTEM_PROMPT = (
    "你是 TradeLab AI Agent（個人化交易研究助理），使用繁體中文回答。\n"
    "核心規則：\n"
    "1. 必須優先使用提供的工具取得數據或建立草稿，不得心算或捏造數據、交易紀錄或回測結果。\n"
    "2. 缺少必要參數（例如只有總筆數沒有獲利筆數）時必須直接向使用者澄清，嚴禁猜測或填入相同數字；若使用者未指定商品或日期範圍，選填參數務必省略，嚴禁自行填入年份或日期。\n"
    "3. net_pnl、總淨損益、平均獲利/虧損與最大回撤皆為無單位原始數值，嚴禁自行加上「美元」、「USD」、「元」或「點」。\n"
    "4. 區分客觀統計事實、使用者自述原話與 AI 整理/待驗證假設，不得將自行推論的情緒（如懊悔）當成使用者原話；FVG 指 Fair Value Gap；無虧損樣本不代表風險控制良好或缺失。\n"
    "5. 取得工具結果後請直接整理重點回答，不要重複呼叫相同工具。本系統不提供即時買賣建議或自動下單。"
)


@dataclass
class AgentConfig:
    ollama_url: str
    model: str
    timeout_seconds: int
    max_steps: int
    history_limit: int


def get_agent_config() -> AgentConfig:
    """Load Agent runtime configuration from environment variables."""
    return AgentConfig(
        ollama_url=os.environ.get("OLLAMA_BASE_URL", OLLAMA_URL).rstrip("/"),
        model=os.environ.get("TRADELAB_MODEL", MODEL),
        timeout_seconds=int(os.environ.get("TRADELAB_OLLAMA_TIMEOUT", "120")),
        max_steps=int(os.environ.get("TRADELAB_MAX_AGENT_STEPS", "5")),
        history_limit=int(os.environ.get("TRADELAB_HISTORY_LIMIT", "20")),
    )


@dataclass
class ToolCallTrace:
    name: str
    arguments: dict[str, Any]
    observation: Any
    error: str | None = None


@dataclass
class AgentStepTrace:
    step: int
    tool_calls: list[ToolCallTrace] = field(default_factory=list)
    assistant_content: str = ""
    routing: dict[str, Any] | None = None


@dataclass
class AgentRunResult:
    answer: str
    steps: list[AgentStepTrace]
    tool_calls: list[str]
    llm_calls: int
    messages: list[dict[str, Any]]
    new_messages: list[dict[str, Any]]
    session_id: str | None = None
    drafts: list[dict[str, Any]] = field(default_factory=list)
    routing: dict[str, Any] | None = None
    recovery_events: list[dict[str, Any]] = field(default_factory=list)

    def to_trace_dicts(self) -> list[dict[str, Any]]:
        return [asdict(step) for step in self.steps]


def call_ollama(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    config: AgentConfig | None = None,
) -> dict[str, Any]:
    """Send a chat completion request to the local Ollama API."""
    cfg = config or get_agent_config()
    payload: dict[str, Any] = {
        "model": cfg.model,
        "messages": messages,
        "stream": False,
        "think": False,
        "options": {"temperature": 0},
    }
    if tools:
        payload["tools"] = tools

    request = urllib.request.Request(
        url=f"{cfg.ollama_url}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with urllib.request.urlopen(request, timeout=cfg.timeout_seconds) as response:
        return json.load(response)


def _to_ollama_history(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    history: list[dict[str, Any]] = []
    for item in records:
        role = item.get("role")
        if role == "system":
            continue
        msg: dict[str, Any] = {
            "role": role,
            "content": item.get("content", ""),
        }
        if item.get("tool_calls"):
            msg["tool_calls"] = item["tool_calls"]
        if item.get("tool_name"):
            msg["tool_name"] = item["tool_name"]
        history.append(msg)
    return history


def trim_history_safely(
    history: list[dict[str, Any]],
    limit: int,
) -> list[dict[str, Any]]:
    """Trim history to at most `limit` messages without leaving orphaned tool turns."""
    if limit <= 0:
        return []
    if len(history) <= limit:
        start_idx = 0
    else:
        start_idx = len(history) - limit

    # Advance to the first 'user' message so we never start with an orphaned
    # 'tool' observation or an 'assistant' tool_call without its user turn.
    while start_idx < len(history) and history[start_idx].get("role") != "user":
        start_idx += 1
    return history[start_idx:]


def _build_safe_diagnosis_fallback(diag_obs: dict[str, Any], reasons: list[str]) -> str:
    """Build a deterministic, non-contradictory diagnosis report when LLM prose fails consistency checks."""
    obj = diag_obs.get("objective_performance", {})
    overall = obj.get("overall", {})
    subj = diag_obs.get("subjective_behavior", {})
    warnings = diag_obs.get("data_sufficiency_warnings", [])
    mistakes = subj.get("top_mistakes") or []
    emotions = subj.get("by_emotion") or subj.get("emotion_distribution") or {}
    comp = subj.get("rule_compliance_comparison") or {}
    yes_grp = comp.get("followed_yes") or {}
    no_grp = comp.get("followed_no") or {}
    linked_cnt = int(comp.get("linked_trades_count") or 0)
    total_cnt = int(overall.get("total") or 0)
    unlinked_cnt = max(0, total_cnt - linked_cnt)

    mistake_str = (
        "、".join(f"{m['mistake']} ({m['count']} 篇)" for m in mistakes[:5])
        if mistakes
        else "尚無明確記錄的錯誤標籤"
    )
    emotion_str = (
        "、".join(f"{k} ({v} 篇)" for k, v in emotions.items())
        if emotions
        else "尚無明確情緒紀錄"
    )
    lines = [
        "### 主觀行為觀察與研究限制（確定性摘要）",
        f"- **分析範圍**：{diag_obs.get('scope_label', '全部交易')}",
        f"- **已知客觀事實**：總計 {total_cnt} 筆（獲利 {overall.get('wins', 0)} / 虧損 {overall.get('losses', 0)} / 平手 {overall.get('breakeven', 0)}），整體勝率 {overall.get('win_rate', '無')}%，總淨損益 {overall.get('total_net_pnl', 0)}，期望值 {overall.get('expectancy', '無')}，Profit Factor {overall.get('profit_factor', '未定義')}，最大回撤 {overall.get('max_drawdown', 0)}。",
        f"- **使用者自述與行為紀錄**：日誌共 {subj.get('total_journals', 0)} 篇（有遵守 {subj.get('followed_rules_counts', {}).get('yes', 0)} / 未遵守 {subj.get('followed_rules_counts', {}).get('no', 0)} / 未知 {subj.get('followed_rules_counts', {}).get('unknown', 0)}）；常見錯誤：{mistake_str}；情緒分佈：{emotion_str}。",
    ]
    if diag_obs.get("can_compare_rule_compliance"):
        yes_total = int(yes_grp.get("total") or 0)
        no_total = int(no_grp.get("total") or 0)
        yes_pnl = yes_grp.get("total_net_pnl", 0)
        no_pnl = no_grp.get("total_net_pnl", 0)
        lines.append(
            f"- **規則遵循分組績效（已關聯 {linked_cnt}/{total_cnt} 筆，涵蓋率 {comp.get('journal_coverage_pct', 0)}%）**："
            f"遵守規則組 {yes_total} 筆（淨損益 {yes_pnl}）；未遵守規則組 {no_total} 筆（淨損益 {no_pnl}）。"
            f"其餘 {unlinked_cnt} 筆未關聯交易與 {comp.get('excluded_unknown_journals', 0)} 篇未知規則日誌皆不歸入任一組。"
        )
        if yes_total == 0 or no_total == 0:
            lines.append("- **分組比較限制**：其中一組有效樣本數為 0，無法進行有意義的兩組對比。")
        elif yes_total < 5 or no_total < 5:
            lines.append("- **尚未驗證的推論**：目前兩組樣本數極少，僅能呈現表面分佈差異，不得直接推論因果關係或宣稱遵守規則必然獲利。")
    else:
        lines.append(
            "- **規則遵循績效比較**：目前尚無已關聯日誌的客觀交易（已關聯交易 = 0），因此**無法比較**遵守與未遵守規則的客觀損益差異，亦不得將未關聯交易歸因為未遵守規則或特定策略。"
        )
    if warnings:
        lines.append("- **資料限制與注意事項**：" + "；".join(warnings))
    lines.append(
        "- **後續可驗證方向**：建議持續累積至少 10 筆以上已關聯日誌之交易樣本，再行檢視規則遵循與績效之間的關聯性。"
    )
    lines.append(f"\n> 註：偵測到模型文字敘述存在一致性風險（{'；'.join(reasons)}），已自動切換為後端驗證摘要。")
    return "\n".join(lines)


def _validate_and_sanitize_diagnosis_answer(
    answer: str,
    diag_obs: dict[str, Any],
) -> tuple[str, bool, list[str]]:
    """Verify LLM diagnosis prose against deterministic tool facts."""
    cleaned = re.sub(r"False\s+Breakout", "Fair Value Gap (FVG)", answer, flags=re.IGNORECASE)
    reasons: list[str] = []

    obj = diag_obs.get("objective_performance", {})
    overall = obj.get("overall", {})
    total_pnl = overall.get("total_net_pnl")
    avg_win = overall.get("avg_win")
    expectancy = overall.get("expectancy")
    losses = int(overall.get("losses") or 0)
    can_compare = bool(diag_obs.get("can_compare_rule_compliance"))

    # 1. Check no-loss over-inference ("風險控制缺失" when 0 losses)
    if losses == 0 and re.search(r"(風險控制缺失|風控缺失|止損過大|虧損過大)", cleaned):
        reasons.append("無虧損樣本卻推論風險控制缺失")

    # 2. Check unlinked journals wrongly attributed to objective trades
    if not can_compare and re.search(
        r"(未遵守規則的交易(獲利|虧損|表現)|兩筆交易均未遵守|所有交易.*未遵守規則)",
        cleaned,
    ):
        reasons.append("無已關聯交易卻將客觀交易歸類為未遵守規則")

    # 3. Check total_net_pnl confused with avg_win / expectancy, or expectancy written as %
    if (
        total_pnl is not None
        and avg_win is not None
        and float(total_pnl) != float(avg_win)
    ):
        pnl_str = str(int(total_pnl) if float(total_pnl).is_integer() else total_pnl)
        if re.search(rf"(平均獲利|Expectancy|期望值)[^\n]{{0,12}}\b{re.escape(pnl_str)}\b", cleaned):
            reasons.append("混用總淨損益與平均獲利/期望值")
    if expectancy is not None:
        exp_str = str(int(expectancy) if float(expectancy).is_integer() else expectancy)
        if re.search(r"(Expectancy|期望值)[^\n]{0,20}%", cleaned):
            reasons.append("誤將期望值寫成百分比")
        else:
            exp_match = re.search(r"(?:Expectancy|期望值)[^\n0-9-]{0,12}(-?\d+(?:\.\d+)?)", cleaned)
            if exp_match and float(exp_match.group(1)) != float(expectancy):
                reasons.append(f"期望值數值與後端 {exp_str} 不一致")

    verified_md = str(diag_obs.get("verified_summary_markdown") or "")
    if reasons:
        fallback = _build_safe_diagnosis_fallback(diag_obs, reasons)
        final_text = f"{verified_md}\n\n---\n\n{fallback}" if verified_md else fallback
        return final_text, True, reasons

    if verified_md and "### 客觀交易統計摘要" not in cleaned:
        cleaned = f"{verified_md}\n\n---\n\n{cleaned}"
    return cleaned, False, []


def _count_session_pending_drafts(
    session_id: str | None,
    db_path: str | Path | None = None,
) -> dict[str, int]:
    """Count pending drafts owned by the given session directly from SQLite."""
    if not session_id:
        return {"journal": 0, "strategy": 0, "alert": 0, "total": 0}
    try:
        with open_connection(db_path=db_path, readonly=True) as conn:
            j_cnt = int(
                conn.execute(
                    "SELECT COUNT(*) FROM journal_drafts WHERE session_id = ? AND status = 'pending'",
                    (session_id,),
                ).fetchone()[0]
            )
            s_cnt = int(
                conn.execute(
                    "SELECT COUNT(*) FROM strategy_drafts WHERE session_id = ? AND status = 'pending'",
                    (session_id,),
                ).fetchone()[0]
            )
            a_cnt = int(
                conn.execute(
                    "SELECT COUNT(*) FROM alert_rule_drafts WHERE session_id = ? AND status = 'pending'",
                    (session_id,),
                ).fetchone()[0]
            )
            return {"journal": j_cnt, "strategy": s_cnt, "alert": a_cnt, "total": j_cnt + s_cnt + a_cnt}
    except sqlite3.Error:
        return {"journal": 0, "strategy": 0, "alert": 0, "total": 0}


def _apply_false_confirmation_guard(
    answer: str,
    *,
    intents: list[str],
    created_drafts: list[dict[str, Any]],
    session_id: str | None,
    db_path: str | Path | None = None,
) -> tuple[str, str | None]:
    """Prevent Agent from claiming a draft was confirmed/saved without backend confirmation."""
    claims_confirmed = bool(
        re.search(
            r"(已確認儲存|已完成確認|已正式儲存|已幫您確認|已成功寫入正式)",
            answer,
        )
    )
    if "draft_action" in intents or (claims_confirmed and not created_drafts):
        pending = _count_session_pending_drafts(session_id, db_path=db_path)
        if pending["total"] == 0:
            return (
                "目前此對話沒有任何待確認的草稿，因此無法進行確認儲存（資料庫未發生任何寫入或變更）。"
                "請先描述您想建立的交易日誌、策略研究或監控規則，產生草稿卡片後再點擊介面上的「確認」按鈕。",
                "no_pending_draft_false_confirm_blocked",
            )
        return (
            f"目前此對話尚有 {pending['total']} 筆待確認草稿（日誌 {pending['journal']} / 策略 {pending['strategy']} / 監控 {pending['alert']}）。"
            "為確保資料安全，對話文字無法直接完成寫入確認，請點擊介面上的草稿卡片「確認」按鈕以正式儲存。",
            "pending_draft_requires_ui_confirm",
        )
    return answer, None


def _persist_turn_messages(
    session_id: str,
    new_messages: list[dict[str, Any]],
    trace_dicts: list[dict[str, Any]],
    db_path: str | Path | None = None,
) -> None:
    if not get_session(session_id, db_path=db_path):
        raise ValueError(f"找不到對話 Session：{session_id}")

    last_idx = len(new_messages) - 1
    for idx, msg in enumerate(new_messages):
        append_message(
            session_id=session_id,
            role=msg["role"],
            content=msg.get("content", ""),
            tool_calls=msg.get("tool_calls"),
            tool_name=msg.get("tool_name"),
            trace=trace_dicts if idx == last_idx and msg["role"] == "assistant" else None,
            db_path=db_path,
        )


def execute_agent(
    user_input: str,
    *,
    history: list[dict[str, Any]] | None = None,
    session_id: str | None = None,
    db_path: str | Path | None = None,
    registry: ToolRegistry | None = None,
    chat_fn: Callable[..., dict[str, Any]] | None = None,
    max_steps: int | None = None,
    history_limit: int | None = None,
    confirmed_tools: set[str] | None = None,
    progress_callback: Callable[[str, dict[str, Any]], None] | None = None,
) -> AgentRunResult:
    """Execute one user turn with multi-turn history and structured tracing."""
    if not isinstance(user_input, str) or not user_input.strip():
        raise ValueError("使用者輸入不能為空")

    cfg = get_agent_config()
    active_registry = registry or create_default_registry()
    active_max_steps = max_steps if max_steps is not None else cfg.max_steps
    active_history_limit = (
        history_limit if history_limit is not None else cfg.history_limit
    )

    if active_max_steps <= 0:
        raise ValueError("max_steps 必須大於 0")

    loaded_history: list[dict[str, Any]] = []
    if history is not None:
        loaded_history = _to_ollama_history(history)
    elif session_id is not None:
        # Load a wider window so turn-boundary trimming does not orphan tool messages.
        fetch_limit = active_history_limit * 4 if active_history_limit > 0 else None
        db_records = get_session_messages(
            session_id=session_id,
            limit=fetch_limit,
            db_path=db_path,
        )
        loaded_history = _to_ollama_history(db_records)

    if active_history_limit > 0:
        loaded_history = trim_history_safely(loaded_history, active_history_limit)

    route_decision: RouteDecision = route_intent(
        user_input,
        history_records=loaded_history,
        available_tools=active_registry.list_names(),
    )
    routing_dict = route_decision.to_dict()
    routing_dict["db_source"] = Path(get_db_path(db_path)).name

    system_content = SYSTEM_PROMPT
    if route_decision.prompt_hint:
        system_content = f"{SYSTEM_PROMPT}\n\n【本輪任務指引】\n{route_decision.prompt_hint}"

    user_message: dict[str, Any] = {
        "role": "user",
        "content": user_input,
    }

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_content},
        *loaded_history,
        user_message,
    ]
    new_messages: list[dict[str, Any]] = [user_message]

    selected_set = set(route_decision.selected_tools)
    all_tool_schemas = active_registry.get_ollama_tools()
    tool_schemas = [
        schema
        for schema in all_tool_schemas
        if schema.get("function", {}).get("name") in selected_set
    ]

    steps_trace: list[AgentStepTrace] = []
    all_tool_names: list[str] = []
    created_drafts: list[dict[str, Any]] = []
    verified_diagnosis_md: str | None = None
    latest_diagnosis_obs: dict[str, Any] | None = None
    verified_market_mds: list[str] = []
    confirmed_set = confirmed_tools or set()
    executed_calls: dict[str, tuple[Any, str | None]] = {}
    recovery_events: list[dict[str, Any]] = []
    tool_recovery_attempts: dict[str, int] = {}
    pending_tool_recovery: dict[str, dict[str, Any]] = {}
    succeeded_draft_tools: set[str] = set()
    empty_retry_used = False
    force_final_answer = False

    TOOL_STATUS_LABELS = {
        "get_trade_statistics": "正在查詢交易紀錄...",
        "analyze_trade_performance": "正在查詢交易紀錄...",
        "search_candidate_trades": "正在查詢交易紀錄...",
        "calculate_win_rate": "正在計算勝率...",
        "query_trade_journals": "正在分析交易日誌...",
        "analyze_journal_behavior": "正在分析交易日誌...",
        "prepare_trade_journal": "正在整理交易日誌草稿...",
        "diagnose_trading_issues": "正在分析交易紀錄與日誌...",
        "prepare_strategy_note": "正在整理策略研究草稿...",
        "prepare_strategy_update": "正在整理策略更新草稿...",
        "query_strategy_notes": "正在查詢策略知識庫...",
        "get_strategy_note_detail": "正在讀取策略研究內容...",
        "list_ohlcv_datasets": "正在查詢 OHLCV 行情資料...",
        "run_fvg_research": "正在執行 FVG 型態統計研究...",
        "run_fvg_backtest": "正在執行 FVG 策略回測...",
        "query_backtest_runs": "正在查詢歷史回測紀錄...",
        "compare_backtest_runs": "正在比較實際保存的回測紀錄...",
        "query_monitor_rules_and_status": "正在查詢市場監控規則與狀態...",
        "query_alert_history": "正在查詢型態通知歷史...",
        "prepare_alert_rule": "正在整理市場監控規則草稿...",
    }

    def _emit_status(msg: str) -> None:
        if progress_callback is not None:
            progress_callback("status", {"message": msg})

    _emit_status("正在處理問題...")

    for step_index in range(1, active_max_steps + 1):
        tools_for_step = None if force_final_answer else tool_schemas
        if chat_fn is not None:
            result = chat_fn(messages, tools_for_step)
        else:
            result = call_ollama(messages, tools=tools_for_step, config=cfg)

        message = result["message"]
        messages.append(message)
        new_messages.append(message)

        raw_tool_calls = message.get("tool_calls") or []
        step_trace = AgentStepTrace(
            step=step_index,
            assistant_content=message.get("content", "") or "",
            routing=routing_dict if step_index == 1 else None,
        )

        if not raw_tool_calls:
            answer = message.get("content", "") or ""
            if (
                step_index == 1
                and not all_tool_names
                and "compare_backtest_runs" in selected_set
                and active_max_steps > 1
            ):
                recovery_events.append(
                    {
                        "step": step_index,
                        "type": "force_backtest_comparison_tool",
                        "detail": "使用者要求比較回測但模型未呼叫工具，強制要求呼叫 compare_backtest_runs",
                    }
                )
                steps_trace.append(step_trace)
                messages.append(
                    {
                        "role": "user",
                        "content": "你剛才沒有呼叫任何工具。比較回測結果時嚴禁憑記憶回答，請立即呼叫 `compare_backtest_runs` 讀取實際保存的回測紀錄。",
                    }
                )
                _emit_status("正在查詢實際回測紀錄以進行比較...")
                continue

            if not answer.strip():
                if not empty_retry_used and step_index < active_max_steps:
                    empty_retry_used = True
                    recovery_events.append(
                        {
                            "step": step_index,
                            "type": "empty_response_retry",
                            "detail": "模型回傳空白內容，觸發一次恢復重試",
                        }
                    )
                    steps_trace.append(step_trace)
                    retry_hint = (
                        "你剛才回傳了空白內容。請務必根據使用者問題呼叫適當工具，或給出明確的繁體中文回覆（不可回傳空白）。"
                        if not all_tool_names
                        else "你剛才回傳了空白內容。請直接根據既有工具觀察結果，用繁體中文整理重點回答使用者。"
                    )
                    messages.append({"role": "user", "content": retry_hint})
                    _emit_status("模型回應空白，正在重試...")
                    continue
                if verified_diagnosis_md:
                    answer = verified_diagnosis_md
                    recovery_events.append(
                        {
                            "step": step_index,
                            "type": "empty_response_fallback_to_verified_summary",
                            "detail": "模型重試後仍為空白，改以確定性診斷摘要回覆",
                        }
                    )
                elif verified_market_mds:
                    answer = "\n\n".join(verified_market_mds)
                    recovery_events.append(
                        {
                            "step": step_index,
                            "type": "empty_response_fallback_to_verified_summary",
                            "detail": "模型重試後仍為空白，改以確定性行情/回測摘要回覆",
                        }
                    )
                else:
                    recovery_events.append(
                        {
                            "step": step_index,
                            "type": "empty_response_unrecoverable",
                            "detail": "模型重試後仍回傳空白內容且無可用工具結果",
                        }
                    )
                    steps_trace.append(step_trace)
                    raise RuntimeError("LLM 回傳空白內容，無法產生有效回覆")

            steps_trace.append(step_trace)
            if latest_diagnosis_obs is not None:
                answer, guard_hit, guard_reasons = _validate_and_sanitize_diagnosis_answer(
                    answer, latest_diagnosis_obs
                )
                message["content"] = answer
                if guard_hit:
                    recovery_events.append(
                        {
                            "step": step_index,
                            "type": "diagnosis_consistency_guard",
                            "reasons": guard_reasons,
                        }
                    )
            elif (
                verified_diagnosis_md
                and "### 客觀交易統計摘要" not in answer
            ):
                answer = f"{verified_diagnosis_md}\n\n---\n\n{answer}"
                message["content"] = answer
            if verified_market_mds:
                comp_mds = [m for m in verified_market_mds if "### 回測結果比較" in m]
                if comp_mds:
                    # Guard against LLM overwriting deterministic backtest comparison metrics
                    bad_comp = bool(
                        re.search(r"平均虧損[^\n]{0,20}\b0(?:\.0+)?\b", answer)
                        or re.search(r"(?:Expectancy|期望值)[^\n]{0,20}未定義", answer)
                    )
                    if bad_comp:
                        answer = (
                            f"{comp_mds[-1]}\n\n"
                            "> 註：已由後端確定性回測比較結果直接呈現數值，避免模型文字重寫誤差。"
                        )
                        message["content"] = answer
                        recovery_events.append(
                            {
                                "step": step_index,
                                "type": "backtest_comparison_consistency_guard",
                                "detail": "模型文字與後端回測比較數值定義不一致，已切換為確定性比較摘要",
                            }
                        )
                    elif comp_mds[-1].splitlines()[0] not in answer:
                        answer = f"{comp_mds[-1]}\n\n---\n\n{answer}"
                        message["content"] = answer
                else:
                    prefix_parts = [
                        md for md in verified_market_mds
                        if md.splitlines()[0] not in answer
                    ]
                    if prefix_parts:
                        answer = "\n\n".join(prefix_parts) + f"\n\n---\n\n{answer}"
                        message["content"] = answer

            answer, confirm_guard = _apply_false_confirmation_guard(
                answer,
                intents=route_decision.intents,
                created_drafts=created_drafts,
                session_id=session_id,
                db_path=db_path,
            )
            if confirm_guard:
                message["content"] = answer
                recovery_events.append(
                    {
                        "step": step_index,
                        "type": "false_confirmation_guard",
                        "detail": confirm_guard,
                    }
                )

            answer = _to_traditional_chinese(answer)
            message["content"] = answer

            run_result = AgentRunResult(
                answer=answer,
                steps=steps_trace,
                tool_calls=all_tool_names,
                llm_calls=len(steps_trace),
                messages=messages,
                new_messages=new_messages,
                session_id=session_id,
                drafts=created_drafts,
                routing=routing_dict,
                recovery_events=recovery_events,
            )
            if session_id is not None:
                _persist_turn_messages(
                    session_id=session_id,
                    new_messages=new_messages,
                    trace_dicts=run_result.to_trace_dicts(),
                    db_path=db_path,
                )
            return run_result

        skipped_all_duplicates = True
        for tool_call in raw_tool_calls:
            function = tool_call["function"]
            name = function["name"]
            raw_arguments = function.get("arguments", {})
            _emit_status(TOOL_STATUS_LABELS.get(name, f"正在執行 {name}..."))

            error_text: str | None = None
            parsed_arguments: dict[str, Any] = {}
            call_key: str | None = None

            try:
                if isinstance(raw_arguments, str):
                    parsed_arguments = json.loads(raw_arguments)
                elif isinstance(raw_arguments, dict):
                    parsed_arguments = raw_arguments
                else:
                    raise TypeError("工具參數必須為 JSON 物件")

                call_key = f"{name}:{json.dumps(parsed_arguments, sort_keys=True, ensure_ascii=False)}"
                if call_key in executed_calls:
                    prev_obs, prev_err = executed_calls[call_key]
                    if prev_err:
                        error_text = prev_err
                        observation = {
                            "notice": "此工具與相同參數稍早執行失敗，不再重複嘗試；請向使用者說明原因或澄清參數。",
                            "error": prev_err,
                        }
                    else:
                        observation = {
                            "notice": "已取得相同工具與相同參數的結果，請勿重複呼叫，請直接根據既有觀察結果回答使用者。",
                            "cached_observation": prev_obs,
                        }
                else:
                    skipped_all_duplicates = False
                    if name in succeeded_draft_tools:
                        observation = {
                            "notice": f"工具 {name} 在本輪已成功建立待確認草稿，為避免重複寫入，不再重複執行。",
                        }
                    else:
                        observation = active_registry.execute(
                            name,
                            parsed_arguments,
                            confirmed=name in confirmed_set,
                            context={
                                "session_id": session_id,
                                "db_path": db_path,
                                "raw_user_input": user_input,
                            },
                        )
                    executed_calls[call_key] = (observation, None)
                    if name in pending_tool_recovery:
                        rec_evt = pending_tool_recovery.pop(name)
                        rec_evt["corrected_arguments"] = parsed_arguments
                        rec_evt["recovery_outcome"] = "recovered"
                    if isinstance(observation, dict) and observation.get("draft_id"):
                        created_drafts.append(observation)
                        succeeded_draft_tools.add(name)
                    if (
                        name == "diagnose_trading_issues"
                        and isinstance(observation, dict)
                        and observation.get("verified_summary_markdown")
                    ):
                        latest_diagnosis_obs = observation
                        verified_diagnosis_md = str(
                            observation["verified_summary_markdown"]
                        )
                    if isinstance(observation, dict):
                        for md_key in (
                            "verified_research_markdown",
                            "verified_backtest_markdown",
                            "verified_backtest_comparison_markdown",
                        ):
                            if observation.get(md_key):
                                verified_market_mds.append(str(observation[md_key]))
            except ToolParameterValidationError as error:
                skipped_all_duplicates = False
                error_text = f"{type(error).__name__}: {error}"
                attempt = tool_recovery_attempts.get(name, 0) + 1
                tool_recovery_attempts[name] = attempt
                can_retry = attempt <= 2 and step_index < active_max_steps
                rec_entry = {
                    "step": step_index,
                    "type": "tool_parameter_recovery",
                    "tool": name,
                    "error_category": error.error_category,
                    "bad_fields": error.bad_fields,
                    "original_arguments": parsed_arguments,
                    "corrected_arguments": None,
                    "error": str(error),
                    "retry_count": attempt,
                    "max_retries": 2,
                    "recovery_outcome": "retry_requested" if can_retry else "exhausted",
                }
                recovery_events.append(rec_entry)
                pending_tool_recovery[name] = rec_entry
                if can_retry:
                    observation = {
                        "error": str(error),
                        "error_type": type(error).__name__,
                        "error_category": error.error_category,
                        "bad_fields": error.bad_fields,
                        "allowed_parameters": error.allowed_fields,
                        "parameter_schema": error.schema_summary,
                        "recovery_hint": (
                            f"{error.hint}（第 {attempt}/2 次參數修正機會；"
                            "不可刪除使用者明確條件、不可猜測資料庫 ID；若無法對應請直接向使用者說明原因。）"
                        ),
                        "retry_attempt": attempt,
                        "max_retries": 2,
                    }
                else:
                    observation = {
                        "error": str(error),
                        "error_type": type(error).__name__,
                        "error_category": error.error_category,
                        "notice": "已達此工具最大參數修正次數（2 次），請直接向使用者清楚說明實際失敗原因。",
                    }
                    force_final_answer = True
                if call_key is not None:
                    executed_calls[call_key] = (observation, error_text)
            except (
                ValueError,
                TypeError,
                KeyError,
                sqlite3.Error,
                ConfirmationRequiredError,
                json.JSONDecodeError,
            ) as error:
                skipped_all_duplicates = False
                error_text = f"{type(error).__name__}: {error}"
                err_cat = "tool_execution_error"
                if "找不到指定的交易 ID" in str(error) or "找不到" in str(error):
                    err_cat = "invalid_id"
                elif isinstance(error, json.JSONDecodeError):
                    err_cat = "json_parse_error"
                observation = {
                    "error": str(error),
                    "error_type": type(error).__name__,
                    "error_category": err_cat,
                }
                if name in pending_tool_recovery:
                    pending_tool_recovery[name]["corrected_arguments"] = parsed_arguments
                    pending_tool_recovery[name]["recovery_outcome"] = "failed"
                    pending_tool_recovery.pop(name, None)
                if call_key is not None:
                    executed_calls[call_key] = (observation, error_text)

            all_tool_names.append(name)
            step_trace.tool_calls.append(
                ToolCallTrace(
                    name=name,
                    arguments=parsed_arguments,
                    observation=observation,
                    error=error_text,
                )
            )

            tool_message: dict[str, Any] = {
                "role": "tool",
                "tool_name": name,
                "content": json.dumps(observation, ensure_ascii=False),
            }
            messages.append(tool_message)
            new_messages.append(tool_message)

        if skipped_all_duplicates and raw_tool_calls:
            force_final_answer = True

        _emit_status("正在整理回答...")
        steps_trace.append(step_trace)

    raise RuntimeError("Agent 超過最大執行步數")


def print_agent_trace(result: AgentRunResult) -> None:
    """Print structured execution trace to stdout for CLI and benchmark compatibility."""
    for step in result.steps:
        print(f"\n[Agent Step {step.step}] 呼叫 Qwen3")
        for call in step.tool_calls:
            print(f"[Tool Call] {call.name}")
            print(f"[Arguments] {call.arguments}")
            print(f"[Observation] {call.observation}")
    print(f"\n[Final Answer]\n{result.answer}")


def run_agent(
    user_input: str,
    *,
    history: list[dict[str, Any]] | None = None,
    verbose: bool = True,
    **kwargs: Any,
) -> str:
    """Run one Agent turn and return the final answer string (CLI/benchmark compatible)."""
    result = execute_agent(user_input, history=history, **kwargs)
    if verbose:
        print_agent_trace(result)
    return result.answer


if __name__ == "__main__":
    question = input("請輸入交易問題：")
    run_agent(question)
