"""
走势预测分析 — 基于缠论结构的多情景推演。

不做价格预测（无法预测），而是：
  1. 识别当前所处的缠论结构位置
  2. 推算关键支撑/压力位
  3. 给出多头/空头情景下的目标区间
  4. 给出操作策略（何时买、止损在哪、目标在哪）
"""
from dataclasses import dataclass
from typing import Optional
import pandas as pd


@dataclass
class KeyLevel:
    price: float
    level_type: str   # "支撑" / "压力"
    source: str       # "笔高点" / "笔低点" / "中枢顶" / "中枢底"
    strength: str     # "强" / "中" / "弱"


@dataclass
class ScenarioAnalysis:
    scenario: str        # "多头" / "空头"
    condition: str       # 触发条件（"若价格站稳 XX"）
    target: float        # 目标价
    target_desc: str
    probability: str     # "高" / "中" / "低"（基于当前结构位置）


@dataclass
class TrendPrediction:
    symbol: str
    name: str
    current_price: float
    current_structure: str    # 缠论结构描述
    trend_direction: str      # "上升趋势" / "下降趋势" / "震荡"
    position_in_trend: str    # "趋势初期" / "趋势中期" / "趋势末期" / "中枢震荡"
    key_levels: list[KeyLevel]
    bull_scenario: ScenarioAnalysis
    bear_scenario: ScenarioAnalysis
    near_term_outlook: str    # 近期（5-10日）展望
    operation_guide: str      # 操作指引
    risk_warning: str
    confidence: str           # "高" / "中" / "低"


def predict_trend(symbol: str, name: str = "",
                  daily_df: pd.DataFrame = None,
                  weekly_df: pd.DataFrame = None) -> TrendPrediction:
    """
    主入口：生成走势预测报告。
    """
    from backend.data.market_data import get_klines

    if daily_df is None:
        daily_df = get_klines(symbol, period="daily", count=500)
    if weekly_df is None:
        weekly_df = get_klines(symbol, period="weekly", count=150)

    try:
        return _predict_with_czsc(symbol, name, daily_df, weekly_df)
    except Exception as e:
        return _predict_fallback(symbol, name, daily_df)


def _predict_with_czsc(symbol: str, name: str,
                       daily_df: pd.DataFrame,
                       weekly_df: pd.DataFrame) -> TrendPrediction:
    from czsc import RawBar, Freq, CZSC

    def _to_bars(df, freq):
        return [RawBar(symbol=symbol, id=i, freq=freq,
                       dt=pd.Timestamp(row["date"]),
                       open=float(row["open"]), high=float(row["high"]),
                       low=float(row["low"]), close=float(row["close"]),
                       vol=float(row["volume"]), amount=float(row.get("amount", 0)))
                for i, (_, row) in enumerate(df.iterrows())]

    c_d = CZSC(_to_bars(daily_df, Freq.D))
    c_w = CZSC(_to_bars(weekly_df, Freq.W))

    current_price = float(daily_df["close"].iloc[-1])

    # ─── 提取关键价位 ──────────────────────────────────────
    key_levels = _extract_key_levels(c_d, c_w, current_price)

    # ─── 判断结构位置 ──────────────────────────────────────
    trend_dir, position, structure_desc = _analyze_structure(c_d, c_w, current_price)

    # ─── 多空情景 ──────────────────────────────────────────
    bull, bear = _build_scenarios(c_d, c_w, current_price, key_levels)

    # ─── 近期展望 ──────────────────────────────────────────
    near_term = _near_term_outlook(c_d, current_price, trend_dir, key_levels)

    # ─── 操作指引 ──────────────────────────────────────────
    op_guide = _operation_guide(c_d, current_price, trend_dir, position, key_levels)

    # ─── 风险 ──────────────────────────────────────────────
    risk = _risk_warning(trend_dir, position)

    confidence = "高" if len(c_d.bi_list) >= 10 and len(c_w.bi_list) >= 5 else "中"

    return TrendPrediction(
        symbol=symbol, name=name, current_price=current_price,
        current_structure=structure_desc,
        trend_direction=trend_dir, position_in_trend=position,
        key_levels=key_levels,
        bull_scenario=bull, bear_scenario=bear,
        near_term_outlook=near_term,
        operation_guide=op_guide,
        risk_warning=risk,
        confidence=confidence,
    )


def _extract_key_levels(c_d, c_w, price: float) -> list[KeyLevel]:
    levels = []

    # 日线最近5笔高低点
    for bi in c_d.bi_list[-6:]:
        if bi.direction.value == "向上":
            strength = "强" if bi.power > 2 else "中"
            levels.append(KeyLevel(round(bi.high, 3), "压力", "日线笔高点", strength))
        else:
            strength = "强" if bi.power > 2 else "中"
            levels.append(KeyLevel(round(bi.low, 3), "支撑", "日线笔低点", strength))

    # 周线最近3笔
    for bi in c_w.bi_list[-4:]:
        if bi.direction.value == "向上":
            levels.append(KeyLevel(round(bi.high, 3), "压力", "周线笔高点", "强"))
        else:
            levels.append(KeyLevel(round(bi.low, 3), "支撑", "周线笔低点", "强"))

    # 简化中枢：最近3笔重叠区间
    if len(c_d.bi_list) >= 3:
        bis3 = c_d.bi_list[-3:]
        zg = round(min(b.high for b in bis3), 3)
        zd = round(max(b.low for b in bis3), 3)
        if zg > zd:
            levels.append(KeyLevel(zg, "压力", "中枢顶", "强"))
            levels.append(KeyLevel(zd, "支撑", "中枢底", "强"))

    # 去重并按价格排序，只保留当前价附近±30%的
    seen = set()
    result = []
    for lv in sorted(levels, key=lambda x: x.price):
        k = round(lv.price, 1)
        if k not in seen and abs(lv.price - price) / price < 0.30:
            seen.add(k)
            result.append(lv)
    return result


def _analyze_structure(c_d, c_w, price: float) -> tuple[str, str, str]:
    """返回 (趋势方向, 所处位置, 结构描述)"""
    if not c_d.bi_list:
        return "震荡", "数据不足", "K线不足，无法分析"

    last_d = c_d.bi_list[-1]
    d_dir = last_d.direction.value  # "向上" / "向下"

    # 周线趋势
    w_dir = "向上"
    if c_w.bi_list:
        w_dir = c_w.bi_list[-1].direction.value

    # 均线趋势辅助判断
    closes = [b.close for b in c_d.bars_raw[-60:]] if hasattr(c_d, "bars_raw") else []
    ma20 = sum(closes[-20:]) / 20 if len(closes) >= 20 else price
    ma60 = sum(closes[-60:]) / 60 if len(closes) >= 60 else price

    if w_dir == "向上" and ma20 > ma60:
        trend_dir = "上升趋势"
    elif w_dir == "向下" and ma20 < ma60:
        trend_dir = "下降趋势"
    else:
        trend_dir = "震荡"

    # 位置判断
    bi_count = len(c_d.bi_list)
    if bi_count <= 3:
        position = "趋势初期"
    elif bi_count <= 8:
        position = "趋势中期"
    else:
        # 检查最后一笔是否有背驰
        if len(c_d.bi_list) >= 5:
            last = c_d.bi_list[-1]
            prev = c_d.bi_list[-3]
            if hasattr(last, "power") and hasattr(prev, "power"):
                if last.direction == prev.direction and last.power < prev.power * 0.85:
                    position = "趋势末期"
                else:
                    position = "趋势中期"
            else:
                position = "中枢震荡"
        else:
            position = "中枢震荡"

    structure_desc = (
        f"日线{bi_count}笔，末笔{d_dir}；"
        f"周线方向{w_dir}；"
        f"MA20({ma20:.2f}){'>' if ma20>ma60 else '<'}MA60({ma60:.2f})。"
    )
    return trend_dir, position, structure_desc


def _build_scenarios(c_d, c_w, price: float,
                     key_levels: list[KeyLevel]) -> tuple[ScenarioAnalysis, ScenarioAnalysis]:
    # 找最近的支撑和压力
    supports = sorted([l for l in key_levels if l.level_type == "支撑" and l.price < price],
                      key=lambda x: x.price, reverse=True)
    resistances = sorted([l for l in key_levels if l.level_type == "压力" and l.price > price],
                         key=lambda x: x.price)

    nearest_support = supports[0].price if supports else round(price * 0.92, 3)
    nearest_resist = resistances[0].price if resistances else round(price * 1.08, 3)
    second_resist = resistances[1].price if len(resistances) > 1 else round(price * 1.15, 3)

    # 多头情景
    bull_prob = "高" if len(c_d.bi_list) >= 5 and c_d.bi_list[-1].direction.value == "向下" else "中"
    bull = ScenarioAnalysis(
        scenario="多头",
        condition=f"价格站稳 ¥{_p(nearest_support)}（支撑位）并有效突破 ¥{_p(nearest_resist)}",
        target=round(second_resist, 2),
        target_desc=f"目标看 ¥{_p(second_resist)}（次级压力），强势可看 ¥{_p(second_resist*1.05)}",
        probability=bull_prob,
    )

    bear = ScenarioAnalysis(
        scenario="空头",
        condition=f"价格有效跌破 ¥{_p(nearest_support)}（支撑失守）",
        target=round(nearest_support * 0.93, 2),
        target_desc=f"下方支撑 ¥{_p(nearest_support*0.93)}，若继续弱势则看 ¥{_p(nearest_support*0.87)}",
        probability="中",
    )
    return bull, bear


def _near_term_outlook(c_d, price: float, trend_dir: str,
                       key_levels: list[KeyLevel]) -> str:
    if not c_d.bi_list:
        return "数据不足"
    last_bi = c_d.bi_list[-1]
    d = last_bi.direction.value
    power = last_bi.power if hasattr(last_bi, "power") else 1.0

    if d == "向下" and power < 1.5:
        return f"末笔下跌力度较弱（{power:.2f}），短期可能出现反弹，关注能否形成新的向上笔。"
    elif d == "向下" and power >= 1.5:
        return f"末笔下跌力度较强（{power:.2f}），短期仍有下行压力，不建议轻易抄底。"
    elif d == "向上" and power < 1.5:
        return f"末笔上涨力度偏弱（{power:.2f}），上方压力较大，注意高位减仓风险。"
    else:
        return f"末笔上涨力度较强（{power:.2f}），短期动能尚在，持仓关注压力位能否突破。"


def _p(v: float) -> str:
    """格式化价格为2位小数字符串，避免浮点精度问题。"""
    return f"{round(float(v), 2):.2f}"


def _operation_guide(c_d, price: float, trend_dir: str,
                     position: str, key_levels: list[KeyLevel]) -> str:
    supports = [l for l in key_levels if l.level_type == "支撑" and l.price < price]
    stop = round(supports[0].price * 0.97, 2) if supports else round(price * 0.92, 2)
    target_val = next((l.price for l in key_levels if l.level_type == "压力" and l.price > price),
                      round(price * 1.08, 2))

    if not c_d.bi_list:
        return "数据不足，无法给出操作指引"

    last_bi = c_d.bi_list[-1]
    if last_bi.direction.value == "向下":
        if position == "趋势末期":
            return (f"末笔下跌背驰，潜在买点区域。"
                    f"激进：可在 ¥{_p(last_bi.low*1.005)} 附近分批试仓；"
                    f"止损设 ¥{_p(last_bi.low*0.97)}（末笔低点-3%）；"
                    f"目标看 ¥{_p(target_val)}。")
        else:
            return "当前下跌走势尚未结束，建议观望，等待企稳信号后再介入。"
    else:
        if position in ("趋势末期",):
            pullback = _p(supports[0].price if supports else price * 0.95)
            return (f"上涨背驰信号，建议逐步减仓。"
                    f"激进空仓者可等待回调 ¥{pullback} 附近再考虑介入。")
        pullback = _p(supports[0].price if supports else price * 0.95)
        return (f"趋势向上，持有跟涨。"
                f"已持仓者止损上移至 ¥{_p(stop)}；"
                f"未持仓者等待回调至 ¥{pullback} 附近介入，"
                f"目标 ¥{_p(target_val)}。")


def _risk_warning(trend_dir: str, position: str) -> str:
    warnings = ["本分析基于历史K线结构推演，不构成投资建议。"]
    if trend_dir == "下降趋势":
        warnings.append("整体趋势偏空，多头操作风险较高。")
    if position == "趋势末期":
        warnings.append("当前处于趋势末期，力度衰减，注意反转风险。")
    warnings.append("港股/A股受政策、外部事件影响大，设好止损后操作。")
    return " ".join(warnings)


def _predict_fallback(symbol: str, name: str,
                      daily_df: pd.DataFrame) -> TrendPrediction:
    """czsc失败时的降级方案（纯均线）。"""
    price = float(daily_df["close"].iloc[-1])
    closes = daily_df["close"].values
    ma20 = float(closes[-20:].mean()) if len(closes) >= 20 else price
    ma60 = float(closes[-60:].mean()) if len(closes) >= 60 else price

    trend_dir = "上升趋势" if ma20 > ma60 else "下降趋势"
    lv_support = KeyLevel(round(ma20 * 0.97, 3), "支撑", "MA20", "中")
    lv_resist = KeyLevel(round(ma20 * 1.05, 3), "压力", "MA20*1.05", "中")

    return TrendPrediction(
        symbol=symbol, name=name, current_price=price,
        current_structure=f"MA20={ma20:.2f}, MA60={ma60:.2f}（降级分析，缠论未能运行）",
        trend_direction=trend_dir, position_in_trend="未知",
        key_levels=[lv_support, lv_resist],
        bull_scenario=ScenarioAnalysis("多头", f"站稳MA20({ma20:.2f})", round(price*1.08,3), "", "中"),
        bear_scenario=ScenarioAnalysis("空头", f"跌破MA20({ma20:.2f})", round(price*0.92,3), "", "中"),
        near_term_outlook=f"{'上方MA20压制' if ma20 > price else '上方趋势支撑'}，等待更多K线形成信号。",
        operation_guide=f"止损参考MA20({ma20:.2f})下方3%，目标参考近期高点。",
        risk_warning="缠论分析未能运行（数据不足），请谨慎参考。",
        confidence="低",
    )
