"""缠论分析引擎 — czsc封装，输出买卖点+原因。"""
import pandas as pd
from typing import Optional
from dataclasses import dataclass


@dataclass
class ChanSignal:
    symbol: str
    date: str
    signal_type: str        # "买点1" / "买点2" / "卖点1" / "买点已过" / "无信号"
    level: str              # "日线" / "周线"
    direction: str          # "多" / "空" / "震荡"
    reason: str             # 缠论依据说明
    price: float            # 当前价
    buy_zone: Optional[tuple] = None   # 买入区间 (low, high)
    stop_loss: Optional[float] = None  # 止损价
    target_price: Optional[float] = None  # 目标价
    confidence: str = "中"  # 高/中/低
    actionable: bool = True  # False=信号存在但价格已偏离，不可操作
    actionable_note: str = ""  # 可操作性说明


def analyze_stock(symbol: str, klines_df: pd.DataFrame) -> ChanSignal:
    """
    输入标准K线数据，输出缠论信号。
    klines_df列: date, open, high, low, close, volume
    """
    try:
        from czsc import CZSC

        bars = _df_to_raw_bars(symbol, klines_df)
        c = CZSC(bars)
        return _extract_signal(symbol, c, klines_df)
    except ImportError:
        return _fallback_signal(symbol, klines_df)
    except Exception as e:
        return ChanSignal(
            symbol=symbol,
            date=str(klines_df["date"].iloc[-1].date()),
            signal_type="无信号",
            level="日线",
            direction="震荡",
            reason=f"分析异常: {e}",
            price=float(klines_df["close"].iloc[-1]),
        )


def _df_to_raw_bars(symbol: str, df: pd.DataFrame):
    """转换为czsc RawBar格式（czsc 0.10.x）。"""
    from czsc import RawBar, Freq
    bars = []
    for i, (_, row) in enumerate(df.iterrows()):
        bar = RawBar(
            symbol=symbol,
            id=i,
            freq=Freq.D,
            dt=pd.Timestamp(row["date"]),
            open=float(row["open"]),
            high=float(row["high"]),
            low=float(row["low"]),
            close=float(row["close"]),
            vol=float(row["volume"]),
            amount=float(row.get("amount", 0)),
        )
        bars.append(bar)
    return bars


def _extract_signal(symbol: str, c, df: pd.DataFrame) -> ChanSignal:
    """从CZSC对象提取买卖点信号（czsc 0.10.x API）。"""
    last_price = float(df["close"].iloc[-1])
    last_date = str(df["date"].iloc[-1].date())

    if not c.bi_list:
        return ChanSignal(symbol=symbol, date=last_date, signal_type="无信号",
                          level="日线", direction="震荡", reason="K线不足，无法形成笔",
                          price=last_price)

    last_bi = c.bi_list[-1]
    # direction.value 返回 "向上" / "向下"
    direction = "多" if last_bi.direction.value == "向上" else "空"

    # 简化中枢：找最近3笔的高低点重叠区域
    zhongshu_info = ""
    if len(c.bi_list) >= 3:
        bis3 = c.bi_list[-3:]
        zg = min(b.high for b in bis3)
        zd = max(b.low for b in bis3)
        if zg > zd:
            zhongshu_info = f"近期中枢[{zd:.2f}-{zg:.2f}]"

    signal_type = "无信号"
    reason = f"当前走势{direction}向，最新笔力度{last_bi.power:.2f}。{zhongshu_info}"
    buy_zone = stop_loss = target = None
    actionable = True
    actionable_note = ""

    if len(c.bi_list) >= 5:
        prev_same = c.bi_list[-3]  # 同向前一笔

        if last_bi.direction.value == "向下":
            if last_bi.power < prev_same.power * 0.8:
                bi_low = last_bi.low
                zone_top = round(bi_low * 1.015, 2)
                # 可操作性：现价偏离买区顶的幅度
                deviation = (last_price - zone_top) / zone_top

                if deviation <= 0.0:
                    # 现价仍在买区内 → 标准买点
                    signal_type = "买点1"
                    buy_zone = (round(bi_low, 2), zone_top)
                    stop_loss = round(bi_low * 0.97, 2)
                    target = round(c.bi_list[-2].high * 0.98, 2)
                    actionable = True
                    actionable_note = f"现价¥{last_price}在买区内，可直接操作"
                    confidence = "中"
                elif deviation <= 0.05:
                    # 现价略高(0-5%) → 等回调
                    signal_type = "买点1"
                    buy_zone = (round(bi_low, 2), zone_top)
                    stop_loss = round(bi_low * 0.97, 2)
                    target = round(c.bi_list[-2].high * 0.98, 2)
                    actionable = True
                    actionable_note = f"现价¥{last_price}略高于买区顶¥{zone_top}({deviation*100:.1f}%)，等回调再介入"
                    confidence = "低"
                else:
                    # 现价偏离>5% → 信号已过
                    signal_type = "买点已过"
                    actionable = False
                    actionable_note = (f"买点低点¥{round(bi_low,2)}，现价¥{last_price}"
                                       f"已偏离{deviation*100:.1f}%，追高风险高，等下次回调机会")
                    confidence = "低"

                reason = (f"下跌背驰：末笔力度{last_bi.power:.2f} < 前同向笔{prev_same.power:.2f}×0.8。"
                          f"{zhongshu_info}")

            elif last_bi.power < prev_same.power:
                signal_type = "买点2候选"
                reason = f"下跌减速：末笔力度{last_bi.power:.2f} < 前同向笔{prev_same.power:.2f}，趋势弱化。{zhongshu_info}"
                actionable_note = "观察性信号，等待进一步确认"
                confidence = "低"
            else:
                confidence = "低"
        else:
            if last_bi.power < prev_same.power * 0.8:
                signal_type = "卖点1"
                reason = f"上涨背驰：末笔力度{last_bi.power:.2f} < 前同向笔{prev_same.power:.2f}×0.8。{zhongshu_info}"
                actionable_note = "持仓注意减仓风险"
                confidence = "中"
            else:
                confidence = "低"
    else:
        confidence = "低"

    return ChanSignal(
        symbol=symbol, date=last_date,
        signal_type=signal_type, level="日线",
        direction=direction, reason=reason, price=last_price,
        buy_zone=buy_zone, stop_loss=stop_loss, target_price=target,
        confidence=confidence, actionable=actionable, actionable_note=actionable_note,
    )


def _fallback_signal(symbol: str, df: pd.DataFrame) -> ChanSignal:
    """czsc未安装时的降级方案：MA+成交量简单趋势判断。"""
    close = df["close"]
    vol = df["volume"]
    ma5 = close.rolling(5).mean()
    ma20 = close.rolling(20).mean()
    ma60 = close.rolling(60).mean()
    last_price = float(close.iloc[-1])
    last_date = str(df["date"].iloc[-1].date())

    if ma5.iloc[-1] > ma20.iloc[-1] > ma60.iloc[-1]:
        direction = "多"
        # 金叉且量能放大
        if close.iloc[-1] > ma5.iloc[-1] and vol.iloc[-1] > vol.rolling(5).mean().iloc[-1] * 1.2:
            signal_type = "趋势做多"
            reason = f"MA5({ma5.iloc[-1]:.2f})>MA20({ma20.iloc[-1]:.2f})>MA60({ma60.iloc[-1]:.2f})，量能放大{vol.iloc[-1]/vol.rolling(5).mean().iloc[-1]:.1f}倍（注：czsc未安装，使用均线降级分析）"
            buy_zone = (round(ma5.iloc[-1], 2), round(last_price, 2))
            stop_loss = round(ma20.iloc[-1] * 0.98, 2)
            target = round(last_price * 1.08, 2)
        else:
            signal_type = "无信号"
            reason = f"多头排列但量能不足（降级分析）"
            buy_zone = stop_loss = target = None
    elif ma5.iloc[-1] < ma20.iloc[-1]:
        direction = "空"
        signal_type = "无信号"
        reason = f"空头排列，MA5({ma5.iloc[-1]:.2f})<MA20({ma20.iloc[-1]:.2f})，建议回避（降级分析）"
        buy_zone = stop_loss = target = None
    else:
        direction = "震荡"
        signal_type = "无信号"
        reason = "均线纠缠震荡，无明确方向（降级分析）"
        buy_zone = stop_loss = target = None

    return ChanSignal(
        symbol=symbol,
        date=last_date,
        signal_type=signal_type,
        level="日线",
        direction=direction,
        reason=reason,
        price=last_price,
        buy_zone=buy_zone,
        stop_loss=stop_loss,
        target_price=target,
        confidence="低",
    )


def get_trend_summary(signals: list[ChanSignal]) -> str:
    """多只股票信号汇总文字。"""
    buy_signals = [s for s in signals if "买" in s.signal_type]
    sell_signals = [s for s in signals if "卖" in s.signal_type]
    return f"共分析{len(signals)}只，买点信号{len(buy_signals)}只，卖点信号{len(sell_signals)}只"
