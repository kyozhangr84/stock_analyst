"""多周期缠论分析 — 日线+周线共振，提升信号质量。"""
import pandas as pd
from dataclasses import dataclass
from backend.data.market_data import get_klines
from backend.analysis.chan_analyzer import analyze_stock, ChanSignal


@dataclass
class MultiFrameSignal:
    symbol: str
    name: str
    daily: ChanSignal
    weekly: ChanSignal
    resonance: str       # "强共振" / "同向" / "分歧" / "反向"
    combined_signal: str # 最终综合信号
    combined_reason: str
    score: float         # 0-10 综合得分


def analyze_multi_timeframe(symbol: str, name: str = "") -> MultiFrameSignal:
    """日线+周线双周期缠论分析。"""
    daily_df = get_klines(symbol, period="daily", count=500)
    weekly_df = get_klines(symbol, period="weekly", count=150)

    daily = analyze_stock(symbol, daily_df)
    weekly = analyze_stock(symbol, weekly_df)

    resonance, combined_signal, combined_reason, score = _combine(daily, weekly)

    return MultiFrameSignal(
        symbol=symbol, name=name,
        daily=daily, weekly=weekly,
        resonance=resonance,
        combined_signal=combined_signal,
        combined_reason=combined_reason,
        score=score,
    )


def _is_buy_signal(sig: str) -> bool:
    """判断是否有效买点（排除已过期信号）。"""
    return "买" in sig and "已过" not in sig


def _combine(daily: ChanSignal, weekly: ChanSignal) -> tuple:
    d_sig = daily.signal_type
    w_sig = weekly.signal_type
    d_dir = daily.direction
    w_dir = weekly.direction

    # 非可操作信号 → 强制降分
    d_actionable = daily.actionable
    w_actionable = weekly.actionable

    # 双周期买点共振（最强信号）
    if _is_buy_signal(d_sig) and _is_buy_signal(w_sig) and d_actionable:
        resonance = "强共振"
        combined_signal = f"日线{d_sig}+周线{w_sig}"
        combined_reason = (f"【强共振】周线{w_sig}确认趋势，日线{d_sig}给出精确介入点。"
                           f"日线依据：{daily.reason}。周线依据：{weekly.reason}")
        score = 9.0

    # 日线买点+周线同向多
    elif _is_buy_signal(d_sig) and w_dir == "多" and d_actionable:
        resonance = "同向"
        combined_signal = d_sig
        combined_reason = (f"【日线买点+周线多头】周线方向向上支撑，日线出{d_sig}介入机会。"
                           f"日线：{daily.reason}。周线：{weekly.reason}")
        score = 7.5

    # 周线买点+日线等待
    elif _is_buy_signal(w_sig) and d_dir in ("多", "震荡"):
        resonance = "同向"
        combined_signal = "周线买点-日线等待"
        combined_reason = (f"【周线买点形成】等待日线确认入场。"
                           f"周线：{weekly.reason}。日线当前：{daily.reason}")
        score = 6.5

    # 卖点共振
    elif "卖" in d_sig and "卖" in w_sig:
        resonance = "强共振"
        combined_signal = f"日线{d_sig}+周线{w_sig}"
        combined_reason = (f"【卖出共振】双周期卖点，建议减仓/止盈。"
                           f"日线：{daily.reason}。周线：{weekly.reason}")
        score = 2.0

    # 日线卖+周线空
    elif "卖" in d_sig and w_dir == "空":
        resonance = "同向"
        combined_signal = d_sig
        combined_reason = f"空头结构，日线{d_sig}，建议回避。"
        score = 2.5

    # 方向一致无信号
    elif d_dir == w_dir:
        resonance = "同向"
        combined_signal = "无信号"
        combined_reason = f"双周期同为{d_dir}向，暂无买卖点，持续观察。日线：{daily.reason}"
        score = 4.0 if d_dir == "多" else 3.0

    # 日线买点已过（信号存在但价格已偏离）
    elif d_sig == "买点已过":
        resonance = "信号过期"
        combined_signal = "买点已过-等待回调"
        combined_reason = (f"【买点已过】{daily.actionable_note}。"
                           f"若价格回调至买区，可重新考虑介入。")
        score = 2.5  # 低分，不进入推荐列表

    # 分歧
    else:
        resonance = "分歧"
        combined_signal = "无信号"
        combined_reason = f"日线{d_dir}向，周线{w_dir}向，方向分歧，等待明确后再操作。"
        score = 3.0

    return resonance, combined_signal, combined_reason, score
