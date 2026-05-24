"""
回测框架 — 在历史K线上回放缠论信号，统计买卖点胜率。

策略：
  - 信号：检测到背驰买点1/买点2 → 开多
  - 止损：亏损超过STOP_LOSS_RATIO退出
  - 止盈：目标价达到或出现卖点 → 退出
  - 持有上限：20个交易日强制平仓
"""
import datetime
import pandas as pd
import json
from dataclasses import dataclass, asdict
from backend.data.market_data import get_klines
from backend.core.config import STOP_LOSS_RATIO


@dataclass
class Trade:
    symbol: str
    entry_date: str
    entry_price: float
    exit_date: str
    exit_price: float
    exit_reason: str   # "目标价" / "止损" / "卖点" / "超时平仓"
    pnl_pct: float
    hold_days: int


@dataclass
class BacktestReport:
    symbol: str
    name: str
    period: str
    total_trades: int
    win_count: int
    loss_count: int
    win_rate: float
    avg_pnl: float
    max_drawdown: float
    total_return: float
    trades: list[dict]


def backtest_symbol(symbol: str, name: str = "", months: int = 12) -> BacktestReport:
    """
    对单只股票做缠论策略回测。
    months: 回测历史长度（月）
    """
    # 拉取足够长的历史
    count = months * 22 + 200  # 额外200根用于缠论计算
    df = get_klines(symbol, period="daily", count=count)

    if len(df) < 100:
        return _empty_report(symbol, name, months)

    trades = _run_strategy(symbol, df, months)

    if not trades:
        return _empty_report(symbol, name, months)

    pnls = [t.pnl_pct for t in trades]
    wins = [t for t in trades if t.pnl_pct > 0]

    # 最大回撤（基于权益曲线）
    equity = 1.0
    peak = 1.0
    max_dd = 0.0
    for t in trades:
        equity *= (1 + t.pnl_pct / 100)
        peak = max(peak, equity)
        dd = (peak - equity) / peak * 100
        max_dd = max(max_dd, dd)

    start_date = df["date"].iloc[0].strftime("%Y-%m-%d")
    end_date = df["date"].iloc[-1].strftime("%Y-%m-%d")

    return BacktestReport(
        symbol=symbol, name=name,
        period=f"{start_date}~{end_date}",
        total_trades=len(trades),
        win_count=len(wins),
        loss_count=len(trades) - len(wins),
        win_rate=round(len(wins) / len(trades) * 100, 1),
        avg_pnl=round(sum(pnls) / len(pnls), 2),
        max_drawdown=round(max_dd, 2),
        total_return=round((sum(pnls)), 2),
        trades=[asdict(t) for t in trades],
    )


def _run_strategy(symbol: str, df: pd.DataFrame, months: int) -> list[Trade]:
    """逐K线回放缠论信号，生成交易列表。"""
    from czsc import RawBar, Freq, CZSC

    # 只回测最近months个月
    cutoff = pd.Timestamp(datetime.date.today() - datetime.timedelta(days=months * 30))
    backtest_start_idx = df[df["date"] >= cutoff].index.min()
    if pd.isna(backtest_start_idx):
        backtest_start_idx = len(df) // 2

    trades = []
    in_position = False
    entry_price = entry_date = target = stop = None
    entry_idx = None

    # 预热：用回测区间之前的数据初始化CZSC
    warmup_df = df.iloc[:backtest_start_idx]
    bars = [RawBar(symbol=symbol, id=i, freq=Freq.D,
                   dt=pd.Timestamp(row["date"]),
                   open=float(row["open"]), high=float(row["high"]),
                   low=float(row["low"]), close=float(row["close"]),
                   vol=float(row["volume"]), amount=float(row.get("amount", 0)))
            for i, (_, row) in enumerate(warmup_df.iterrows())]
    c = CZSC(bars)

    for i in range(backtest_start_idx, len(df)):
        row = df.iloc[i]
        bar = RawBar(symbol=symbol, id=i, freq=Freq.D,
                     dt=pd.Timestamp(row["date"]),
                     open=float(row["open"]), high=float(row["high"]),
                     low=float(row["low"]), close=float(row["close"]),
                     vol=float(row["volume"]), amount=float(row.get("amount", 0)))
        c.update(bar)
        close = float(row["close"])
        date_str = row["date"].strftime("%Y-%m-%d")

        if not in_position:
            # 检测买点
            signal, buy_zone, sl, tgt = _detect_buy(c, close)
            if signal:
                in_position = True
                entry_price = buy_zone if buy_zone else close
                entry_date = date_str
                stop = sl if sl else entry_price * (1 - STOP_LOSS_RATIO)
                target = tgt if tgt else entry_price * 1.08
                entry_idx = i
        else:
            # 持仓中：检查止损/目标/卖点/超时
            exit_reason = None

            if close <= stop:
                exit_reason = "止损"
            elif close >= target:
                exit_reason = "目标价"
            elif _detect_sell(c):
                exit_reason = "卖点"
            elif i - entry_idx >= 20:
                exit_reason = "超时平仓"

            if exit_reason:
                pnl = (close - entry_price) / entry_price * 100
                trades.append(Trade(
                    symbol=symbol,
                    entry_date=entry_date, entry_price=round(entry_price, 3),
                    exit_date=date_str, exit_price=round(close, 3),
                    exit_reason=exit_reason,
                    pnl_pct=round(pnl, 2),
                    hold_days=i - entry_idx,
                ))
                in_position = False
                entry_price = entry_date = target = stop = entry_idx = None

    return trades


def _detect_buy(c, close: float) -> tuple:
    """返回 (signal_found, entry_price, stop_loss, target)。"""
    if len(c.bi_list) < 5:
        return False, None, None, None

    last_bi = c.bi_list[-1]
    prev_bi = c.bi_list[-3]

    if last_bi.direction.value != "向下":
        return False, None, None, None
    if not (hasattr(last_bi, "power") and hasattr(prev_bi, "power")):
        return False, None, None, None
    if last_bi.power < prev_bi.power * 0.85:
        entry = round(last_bi.low * 1.005, 3)
        stop = round(last_bi.low * (1 - STOP_LOSS_RATIO), 3)
        target = round(c.bi_list[-2].high * 0.97, 3)
        return True, entry, stop, target
    return False, None, None, None


def _detect_sell(c) -> bool:
    """检测上涨背驰（卖点）。"""
    if len(c.bi_list) < 5:
        return False
    last_bi = c.bi_list[-1]
    prev_bi = c.bi_list[-3]
    return (last_bi.direction.value == "向上"
            and hasattr(last_bi, "power") and hasattr(prev_bi, "power")
            and last_bi.power < prev_bi.power * 0.8)


def _empty_report(symbol: str, name: str, months: int) -> BacktestReport:
    return BacktestReport(
        symbol=symbol, name=name,
        period=f"近{months}月", total_trades=0,
        win_count=0, loss_count=0, win_rate=0.0,
        avg_pnl=0.0, max_drawdown=0.0, total_return=0.0, trades=[],
    )


def batch_backtest(symbols: list[dict], months: int = 6) -> list[dict]:
    """批量回测多只股票。symbols: [{"代码":"000001","名称":"平安银行"}]"""
    from dataclasses import asdict
    results = []
    for s in symbols:
        code = str(s.get("代码", s.get("symbol", "")))
        name = str(s.get("名称", s.get("name", "")))
        try:
            report = backtest_symbol(code, name, months)
            d = asdict(report)
            d.pop("trades")  # 列表太大，不传前端
            results.append(d)
        except Exception as e:
            results.append({"symbol": code, "name": name, "error": str(e)})
    results.sort(key=lambda x: x.get("win_rate", 0), reverse=True)
    return results
