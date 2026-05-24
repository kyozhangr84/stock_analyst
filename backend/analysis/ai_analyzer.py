"""Claude API — 消息面分析 + 决策解释生成."""
import anthropic
from backend.core.config import ANTHROPIC_API_KEY
from backend.analysis.chan_analyzer import ChanSignal

_client = None

_API_ENABLED = bool(ANTHROPIC_API_KEY and ANTHROPIC_API_KEY.startswith("sk-ant-"))


def _get_client():
    global _client
    if _client is None:
        _client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    return _client


def analyze_news_sentiment(news_items: list[dict], symbol: str, stock_name: str = "") -> dict:
    """
    分析个股消息面情绪。
    返回: {sentiment, impact, key_points, risk_factors}
    """
    if not _API_ENABLED or not news_items:
        return {"sentiment": "中性", "impact": "无消息面数据", "key_points": [], "risk_factors": []}

    news_text = "\n".join([
        f"[{n.get('source', '')}] {n.get('time', '')} {n.get('title', n.get('content', ''))}"
        for n in news_items[:15]
    ])

    prompt = f"""你是专业A股分析师。分析以下关于股票{symbol}({stock_name})的消息面：

{news_text}

请用JSON格式输出（不要加```json标签，直接输出JSON）：
{{
  "sentiment": "利好/利空/中性",
  "impact": "一句话说明核心影响",
  "key_points": ["要点1", "要点2", "要点3"],
  "risk_factors": ["风险1", "风险2"],
  "suggested_action": "建议观察/可以介入/建议回避"
}}"""

    try:
        resp = _get_client().messages.create(
            model="claude-sonnet-4-6",
            max_tokens=500,
            messages=[{"role": "user", "content": prompt}],
        )
        import json
        return json.loads(resp.content[0].text)
    except Exception as e:
        return {"sentiment": "中性", "impact": f"分析失败: {e}", "key_points": [], "risk_factors": []}


def generate_trade_decision(signal: ChanSignal, news_analysis: dict, position_check: dict) -> dict:
    """
    综合缠论信号+消息面+仓位，生成完整交易决策解释。
    """
    if not _API_ENABLED:
        return _offline_decision(signal, news_analysis, position_check)

    prompt = f"""你是专业A股短线交易顾问。根据以下信息给出交易建议：

【缠论技术分析】
股票: {signal.symbol}
信号: {signal.signal_type}，方向: {signal.direction}
当前价: {signal.price}
缠论依据: {signal.reason}
买入区间: {signal.buy_zone}
止损价: {signal.stop_loss}
目标价: {signal.target_price}

【消息面分析】
情绪: {news_analysis.get('sentiment', '未知')}
核心影响: {news_analysis.get('impact', '无')}
要点: {news_analysis.get('key_points', [])}
风险: {news_analysis.get('risk_factors', [])}

【仓位状态】
当前仓位: {position_check.get('current_ratio', 0)*100:.0f}% (上限50%)
是否允许买入: {position_check.get('can_buy', False)}
原因: {position_check.get('reason', '')}

请用JSON格式输出交易决策（不加```json）：
{{
  "action": "买入/观察/回避/持有/减仓/清仓",
  "confidence": "高/中/低",
  "entry_price": 数字或null,
  "stop_loss": 数字或null,
  "target_price": 数字或null,
  "hold_period": "1-3天/3-5天/1-2周/中长期",
  "reasoning": "100字以内的综合判断，技术+消息+仓位三维解释",
  "risks": "主要风险点"
}}"""

    try:
        resp = _get_client().messages.create(
            model="claude-sonnet-4-6",
            max_tokens=600,
            messages=[{"role": "user", "content": prompt}],
        )
        import json
        return json.loads(resp.content[0].text)
    except Exception as e:
        return _offline_decision(signal, news_analysis, position_check)


def summarize_daily_sectors(sector_data: dict) -> str:
    """每日板块行情AI摘要。"""
    if not _API_ENABLED:
        return "（Claude API未配置，跳过AI摘要）"

    top_gain = sector_data.get("top_gain", [])[:5]
    top_loss = sector_data.get("top_loss", [])[:5]

    prompt = f"""A股今日板块行情分析：

涨幅前5：{top_gain}
跌幅前5：{top_loss}

请用3句话总结：①今日市场风格；②值得关注的板块机会；③需要回避的方向。简洁直接。"""

    try:
        resp = _get_client().messages.create(
            model="claude-sonnet-4-6",
            max_tokens=200,
            messages=[{"role": "user", "content": prompt}],
        )
        return resp.content[0].text
    except Exception:
        return "（AI摘要生成失败）"


def _offline_decision(signal: ChanSignal, news_analysis: dict, position_check: dict) -> dict:
    """Claude API不可用时的本地降级逻辑。"""
    if not position_check.get("can_buy", False):
        action = "观察"
        reasoning = f"仓位限制：{position_check.get('reason', '已达上限')}。技术信号：{signal.signal_type}，等待仓位释放后介入。"
    elif signal.signal_type in ("买点1", "买点2", "趋势做多"):
        news_ok = news_analysis.get("sentiment") != "利空"
        action = "买入" if news_ok else "观察"
        reasoning = f"缠论{signal.signal_type}：{signal.reason}。消息面{news_analysis.get('sentiment', '中性')}。"
    elif signal.signal_type in ("卖点1", "卖点2"):
        action = "减仓"
        reasoning = f"缠论{signal.signal_type}，建议减仓或止盈。"
    else:
        action = "观察"
        reasoning = f"暂无明确信号：{signal.reason}"

    return {
        "action": action,
        "confidence": signal.confidence,
        "entry_price": signal.buy_zone[0] if signal.buy_zone else None,
        "stop_loss": signal.stop_loss,
        "target_price": signal.target_price,
        "hold_period": "1-3天",
        "reasoning": reasoning,
        "risks": news_analysis.get("risk_factors", ["市场系统性风险"]),
    }
