"""A股行情数据层 — AkShare封装，接口统一，方便切换Tushare."""
import datetime
import time
import re
import pandas as pd
import akshare as ak
from backend.core.config import CACHE_DIR
import json
import hashlib


def clean_sector_name(raw_name: str) -> str:
    """
    清理baostock行业分类名称。
    "C39计算机、通信和其他电子设备制造业" → "计算机通信电子制造"
    """
    if not raw_name:
        return raw_name
    # 去除开头的字母数字分类码 (如 C39, J66, K70)
    name = re.sub(r'^[A-Z]\d{2}', '', raw_name).strip()
    # 缩短过长的名称
    name = (name.replace("、", "").replace("和其他", "")
                .replace("制造业", "制造").replace("服务业", "服务")
                .replace("管理业", "管理")[:12])
    return name or raw_name


def _cache_key(name: str, **kwargs) -> str:
    h = hashlib.md5(json.dumps(kwargs, sort_keys=True).encode()).hexdigest()[:8]
    return CACHE_DIR / f"{name}_{h}_{datetime.date.today()}.pkl"


def _retry(fn, retries=3, delay=3):
    """AkShare接口重试（东财限流处理）。"""
    for i in range(retries):
        try:
            return fn()
        except Exception as e:
            if i == retries - 1:
                raise
            time.sleep(delay * (i + 1))


def _bs_symbol(symbol: str) -> str:
    """转换为baostock格式: 000001 → sz.000001"""
    if symbol.startswith("6"):
        return f"sh.{symbol}"
    elif symbol.startswith(("8", "4", "9")):
        return f"bj.{symbol}"
    else:
        return f"sz.{symbol}"


def _get_klines_baostock(symbol: str, period: str, count: int) -> pd.DataFrame:
    """baostock备用数据源（东财限流时启用）。"""
    import baostock as bs
    freq_map = {"daily": "d", "weekly": "w", "monthly": "m", "60": "60", "30": "30", "15": "15", "5": "5"}
    freq = freq_map.get(period, "d")
    start = (datetime.date.today() - datetime.timedelta(days=count * 2)).strftime("%Y-%m-%d")
    bs_sym = _bs_symbol(symbol)

    lg = bs.login()
    rs = bs.query_history_k_data_plus(
        bs_sym,
        "date,open,high,low,close,volume,amount",
        start_date=start,
        frequency=freq,
        adjustflag="2",  # 前复权
    )
    rows = []
    while rs.error_code == "0" and rs.next():
        rows.append(rs.get_row_data())
    bs.logout()

    if not rows:
        raise ValueError(f"baostock返回空数据: {bs_sym}")

    df = pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "volume", "amount"])
    for col in ["open", "high", "low", "close", "volume", "amount"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["date"] = pd.to_datetime(df["date"])
    return df.dropna(subset=["close"]).tail(count).reset_index(drop=True)


def get_klines(symbol: str, period: str = "daily", count: int = 500) -> pd.DataFrame:
    """
    获取个股K线数据。优先本地缓存，降级顺序：AkShare → baostock。
    period: daily/weekly/monthly/60/30/15/5
    返回标准列: date, open, high, low, close, volume
    """
    # 日/周线走缓存层（A股+港股）
    if period in ("daily", "weekly"):
        try:
            from backend.data.kline_cache import get_klines_smart
            return get_klines_smart(symbol, period, count)
        except Exception:
            pass

    # 港股兜底：直接AkShare
    if len(symbol) <= 5 and symbol.isdigit() and (len(symbol) == 5 or int(symbol) < 1000):
        try:
            from backend.data.hk_data import get_hk_klines
            return get_hk_klines(symbol, period, count)
        except Exception:
            pass
    period_map = {"daily": "daily", "weekly": "weekly", "monthly": "monthly",
                  "60": "60", "30": "30", "15": "15", "5": "5"}
    ak_period = period_map.get(period, "daily")

    # 主源：AkShare
    try:
        df = _retry(lambda: ak.stock_zh_a_hist(symbol=symbol, period=ak_period, adjust="qfq"), retries=2, delay=2).tail(count)
        df = df.rename(columns={"日期": "date", "开盘": "open", "最高": "high",
                                 "最低": "low", "收盘": "close", "成交量": "volume",
                                 "成交额": "amount", "涨跌幅": "pct_chg"})
        df["date"] = pd.to_datetime(df["date"])
        return df.reset_index(drop=True)
    except Exception:
        pass

    # 备用源：baostock
    return _get_klines_baostock(symbol, period, count)


def get_sector_rank(top_n: int = 10) -> dict:
    """
    板块涨跌幅排行。
    主源：AkShare东财（可能限流）→ 备源：涨停板反推热点行业。
    """
    # 主源
    try:
        df = _retry(lambda: ak.stock_board_industry_name_em(), retries=2, delay=3)
        df = df.rename(columns={"板块名称": "name", "涨跌幅": "pct_chg", "主力净流入-净额": "main_inflow"})
        df["pct_chg"] = pd.to_numeric(df["pct_chg"], errors="coerce")
        df = df.dropna(subset=["pct_chg"]).sort_values("pct_chg", ascending=False)
        return {
            "top_gain": df.head(top_n)[["name", "pct_chg", "main_inflow"]].to_dict("records"),
            "top_loss": df.tail(top_n)[["name", "pct_chg", "main_inflow"]].to_dict("records"),
            "date": str(datetime.date.today()),
            "source": "akshare",
        }
    except Exception:
        pass

    # 备源：涨停板反推热点行业
    return _sector_rank_from_limit_up(top_n)


def _sector_rank_from_limit_up(top_n: int = 10) -> dict:
    """备用：统计涨停板中各行业出现次数，推断热点板块。"""
    import baostock as bs

    # 获取涨停板
    try:
        zt_df = ak.stock_zt_pool_em(date=datetime.date.today().strftime("%Y%m%d"))
        codes = zt_df["代码"].astype(str).tolist()[:50]  # 取前50只
    except Exception:
        return {"top_gain": [], "top_loss": [], "date": str(datetime.date.today()), "source": "fallback"}

    # 查行业分类
    lg = bs.login()
    rs = bs.query_stock_industry()
    ind_rows = []
    while rs.error_code == "0" and rs.next():
        ind_rows.append(rs.get_row_data())
    bs.logout()

    ind_df = pd.DataFrame(ind_rows, columns=["updateDate", "code", "name", "industry", "classification"])
    # baostock code: sh.600001 → 600001
    ind_df["pure_code"] = ind_df["code"].str.split(".").str[1]

    # 统计涨停板股票行业分布
    merged = pd.merge(pd.DataFrame({"pure_code": codes}), ind_df[["pure_code", "name", "industry"]], on="pure_code", how="left")
    industry_count = merged["industry"].value_counts().reset_index()
    industry_count.columns = ["name", "count"]
    industry_count = industry_count[industry_count["name"].notna() & (industry_count["name"] != "")]

    top = industry_count.head(top_n)
    result = [{"name": clean_sector_name(r["name"]), "pct_chg": None,
               "main_inflow": None, "zt_count": int(r["count"])}
              for _, r in top.iterrows()]

    return {
        "top_gain": result,
        "top_loss": [],
        "date": str(datetime.date.today()),
        "source": "limit_up_inference",
        "note": "涨停板行业分布推断（东财接口限流时启用）",
    }


def get_limit_up_stocks() -> pd.DataFrame:
    """当日涨停板股票列表。"""
    df = ak.stock_zt_pool_em(date=datetime.date.today().strftime("%Y%m%d"))
    return df


def get_sector_top_stocks(sector_name: str, top_n: int = 5) -> pd.DataFrame:
    """获取板块龙头股。"""
    df = ak.stock_board_industry_cons_em(symbol=sector_name)
    return df.head(top_n)


def get_stock_info(symbol: str) -> dict:
    """个股基本信息。"""
    df = ak.stock_individual_info_em(symbol=symbol)
    return dict(zip(df["item"], df["value"]))


def get_realtime_quote(symbols: list) -> pd.DataFrame:
    """实时行情（批量）。"""
    df = ak.stock_zh_a_spot_em()
    return df[df["代码"].isin(symbols)]
