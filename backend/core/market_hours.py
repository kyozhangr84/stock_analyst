"""A股市场状态：判断当前是否开市，获取最近交易日。"""
import datetime


def get_market_status() -> dict:
    """
    返回当前市场状态。
    """
    now = datetime.datetime.now()
    today = now.date()
    weekday = today.weekday()  # 0=周一 ... 6=周日

    # 简化判断（不含法定节假日，后续可接入交易日历API）
    is_weekday = weekday < 5
    hour = now.hour
    minute = now.minute
    total_min = hour * 60 + minute

    # A股交易时间：09:30-11:30, 13:00-15:00
    morning_open  = 9 * 60 + 30   # 570
    morning_close = 11 * 60 + 30  # 690
    afternoon_open  = 13 * 60     # 780
    afternoon_close = 15 * 60     # 900

    is_trading_time = is_weekday and (
        (morning_open <= total_min <= morning_close) or
        (afternoon_open <= total_min <= afternoon_close)
    )

    # 最近交易日
    last_trading_day = _last_trading_day(today)
    next_trading_day = _next_trading_day(today)

    if not is_weekday:
        status = "休市（周末）"
        status_en = "closed_weekend"
        price_note = f"显示{last_trading_day}收盘价"
    elif total_min < morning_open:
        status = f"未开盘（{last_trading_day}收盘价）"
        status_en = "pre_market"
        price_note = f"显示{last_trading_day}收盘价"
    elif total_min > afternoon_close:
        status = "今日已收盘"
        status_en = "after_market"
        price_note = f"显示今日收盘价"
    elif morning_close < total_min < afternoon_open:
        status = "午休（11:30-13:00）"
        status_en = "lunch_break"
        price_note = "上午收盘价"
    else:
        status = "交易中"
        status_en = "trading"
        price_note = "实时价格"

    return {
        "status": status,
        "status_en": status_en,
        "is_trading": is_trading_time,
        "is_weekday": is_weekday,
        "today": str(today),
        "last_trading_day": str(last_trading_day),
        "next_trading_day": str(next_trading_day),
        "price_note": price_note,
        "update_interval_sec": 30 if is_trading_time else 3600,
    }


def _last_trading_day(date: datetime.date) -> datetime.date:
    """最近交易日（倒推，跳过周末）。"""
    d = date
    while d.weekday() >= 5:
        d -= datetime.timedelta(days=1)
    # 若今天是交易日但收盘后，返回今天
    # 若今天是交易日且开盘前，返回上个交易日
    if d == date:
        now = datetime.datetime.now()
        total_min = now.hour * 60 + now.minute
        if total_min < 9 * 60 + 30:
            # 开盘前，返回上一个交易日
            d -= datetime.timedelta(days=1)
            while d.weekday() >= 5:
                d -= datetime.timedelta(days=1)
    return d


def _next_trading_day(date: datetime.date) -> datetime.date:
    d = date + datetime.timedelta(days=1)
    while d.weekday() >= 5:
        d += datetime.timedelta(days=1)
    return d
