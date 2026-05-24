"""Phase 1 模块2: 涨停股分析 — 次日开盘趋势预判."""
import datetime
import pandas as pd
from backend.data.market_data import get_limit_up_stocks, get_klines
from backend.data.news_data import get_all_news_for_stock
from backend.analysis.chan_analyzer import analyze_stock
from backend.analysis.ai_analyzer import analyze_news_sentiment, generate_trade_decision
from backend.core.position_manager import check_can_buy


def analyze_limit_up_stocks(date: str = None) -> list[dict]:
    """
    分析当日涨停股，预判次日开盘趋势。
    返回评级和操作建议列表。
    """
    if date is None:
        date = datetime.date.today().strftime("%Y%m%d")

    try:
        df = get_limit_up_stocks()
    except Exception as e:
        return [{"error": f"获取涨停数据失败: {e}"}]

    if df is None or df.empty:
        return []

    # 批量注册涨停板股票名称到缓存
    try:
        from backend.core.stock_name import save_names_batch
        names_to_save = [(str(r.get("代码", "")), str(r.get("名称", "")), "A")
                         for _, r in df.head(30).iterrows()
                         if r.get("代码") and r.get("名称")]
        if names_to_save:
            save_names_batch(names_to_save)
    except Exception:
        pass

    results = []
    # 取前20只分析（避免API过于频繁）
    for _, row in df.head(20).iterrows():
        symbol = str(row.get("代码", row.get("股票代码", "")))
        name = str(row.get("名称", row.get("股票名称", symbol)))
        limit_time = str(row.get("首次涨停时间", row.get("涨停时间", "")))
        seal_count = row.get("涨停打开次数", 0)

        try:
            result = _analyze_single_limit_up(symbol, name, limit_time, seal_count)
            results.append(result)
        except Exception as e:
            results.append({
                "symbol": symbol, "name": name,
                "rating": "未知", "error": str(e),
            })

    # 按评级排序：强>中>弱
    rating_order = {"强": 0, "中": 1, "弱": 2, "未知": 3}
    results.sort(key=lambda x: rating_order.get(x.get("rating", "未知"), 3))
    return results


def _analyze_single_limit_up(symbol: str, name: str, limit_time: str, seal_count: int) -> dict:
    """单只涨停股分析。"""
    # 获取K线
    klines = get_klines(symbol, period="daily", count=60)
    chan_signal = analyze_stock(symbol, klines)

    # 获取消息面
    news = get_all_news_for_stock(symbol)
    all_news = news.get("announcements", []) + news.get("em_news", [])
    news_analysis = analyze_news_sentiment(all_news, symbol, name)

    # 封板强度评估
    seal_strength = _eval_seal_strength(limit_time, seal_count)

    # 仓位检查（按15%单股上限估算）
    from backend.core.config import TOTAL_CAPITAL, MAX_SINGLE_STOCK_RATIO
    amount = TOTAL_CAPITAL * MAX_SINGLE_STOCK_RATIO
    position_check = check_can_buy(symbol, amount)
    position_check["current_ratio"] = 0  # 快速检查不查实时价格

    # 综合评级
    rating = _calc_rating(seal_strength, news_analysis, chan_signal)

    # 生成交易决策
    decision = generate_trade_decision(chan_signal, news_analysis, position_check)

    # 涨停股次日操作性修正：若买点已过或非可操作，调整决策
    entry = decision.get("entry_price")
    current = chan_signal.price
    actionable = chan_signal.actionable
    actionable_note = chan_signal.actionable_note
    if entry and current and entry < current * 0.9:
        actionable = False
        actionable_note = f"建议买入价¥{entry}距现价¥{current}偏离过大，等回调"

    return {
        "symbol": symbol,
        "name": name,
        "limit_time": limit_time,
        "seal_count": seal_count,
        "seal_strength": seal_strength,
        "chan_signal": chan_signal.signal_type,
        "chan_direction": chan_signal.direction,
        "chan_reason": chan_signal.reason,
        "news_sentiment": news_analysis.get("sentiment", "中性"),
        "news_impact": news_analysis.get("impact", ""),
        "news_key_points": news_analysis.get("key_points", []),
        "rating": rating,
        "action": decision.get("action", "观察"),
        "entry_price": entry if actionable else None,
        "stop_loss": decision.get("stop_loss"),
        "target_price": decision.get("target_price"),
        "hold_period": decision.get("hold_period", "1-3天"),
        "reasoning": decision.get("reasoning", ""),
        "risks": decision.get("risks", ""),
        "current_price": current,
        "actionable": actionable,
        "actionable_note": actionable_note,
    }


def _eval_seal_strength(limit_time: str, seal_count: int) -> str:
    """封板强度：早封+未被打开=强。"""
    try:
        if ":" in str(limit_time):
            h, m = str(limit_time).split(":")[:2]
            minutes_from_open = (int(h) - 9) * 60 + int(m) - 30
        else:
            minutes_from_open = 999

        if minutes_from_open < 30 and seal_count == 0:
            return "强"
        elif minutes_from_open < 90 and seal_count <= 1:
            return "中"
        else:
            return "弱"
    except Exception:
        return "中"


def _calc_rating(seal_strength: str, news_analysis: dict, chan_signal) -> str:
    """综合评级。"""
    score = 0
    if seal_strength == "强":
        score += 2
    elif seal_strength == "中":
        score += 1

    sentiment = news_analysis.get("sentiment", "中性")
    if sentiment == "利好":
        score += 2
    elif sentiment == "中性":
        score += 1

    if "买" in chan_signal.signal_type:
        score += 2
    elif chan_signal.direction == "多":
        score += 1

    if score >= 5:
        return "强"
    elif score >= 3:
        return "中"
    else:
        return "弱"
