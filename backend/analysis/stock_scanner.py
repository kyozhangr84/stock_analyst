"""选股引擎 — 热点板块龙头缠论信号扫描。"""
import time
import datetime
import pandas as pd
import akshare as ak
from concurrent.futures import ThreadPoolExecutor, as_completed
from backend.analysis.multi_timeframe import analyze_multi_timeframe, MultiFrameSignal
from backend.data.market_data import get_sector_rank
from backend.data.news_data import get_cls_telegraph


def get_sector_leaders(sector_name: str, top_n: int = 8, zt_codes: list = None) -> list[dict]:
    """
    获取板块成分股龙头。
    主源：东财行业成分 → 备源：涨停板本身的股票（zt_codes）。
    """
    # 主源：东财
    try:
        df = ak.stock_board_industry_cons_em(symbol=sector_name)
        if "涨跌幅" in df.columns:
            df["涨跌幅"] = pd.to_numeric(df["涨跌幅"], errors="coerce")
            df = df.sort_values("涨跌幅", ascending=False)
        return df.head(top_n)[["代码", "名称"]].to_dict("records")
    except Exception:
        pass

    # 备源：baostock行业分类中该行业的股票
    try:
        import baostock as bs
        lg = bs.login()
        rs = bs.query_stock_industry()
        rows = []
        while rs.error_code == "0" and rs.next():
            rows.append(rs.get_row_data())
        bs.logout()
        import pandas as pd
        df = pd.DataFrame(rows, columns=["updateDate", "code", "name", "industry", "classification"])
        sector_stocks = df[df["industry"] == sector_name].head(top_n)
        return [{"代码": r["code"].split(".")[-1], "名称": r["name"]} for _, r in sector_stocks.iterrows()]
    except Exception:
        pass

    # 终极备源：如果传入了涨停股codes，直接使用
    if zt_codes:
        return [{"代码": c, "名称": c} for c in zt_codes[:top_n]]
    return []


def scan_stocks(symbols: list[dict], max_workers: int = 4) -> list[MultiFrameSignal]:
    """
    并发扫描股票列表，返回有信号的结果（score≥5）。
    symbols: [{"代码": "000001", "名称": "平安银行"}, ...]
    """
    results = []

    def _analyze(item):
        code = str(item.get("代码", item.get("code", "")))
        name = str(item.get("名称", item.get("name", "")))
        try:
            time.sleep(0.3)  # 避免东财限流
            sig = analyze_multi_timeframe(code, name)
            return sig
        except Exception as e:
            return None

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(_analyze, s): s for s in symbols}
        for future in as_completed(futures):
            result = future.result()
            if result and result.score >= 5.0:
                results.append(result)

    results.sort(key=lambda x: x.score, reverse=True)
    return results


def daily_recommendation_scan(top_sectors: int = 3) -> dict:
    """
    每日推荐扫描主流程：
    1. 取涨幅前N板块（东财限流时用涨停板反推）
    2. 每板块取龙头股
    3. 双周期缠论分析
    4. 返回评分最高的推荐列表
    """
    scan_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    # Step1: 热点板块
    sector_data = get_sector_rank(top_n=top_sectors)
    hot_sectors = sector_data.get("top_gain", [])[:top_sectors]
    data_source = sector_data.get("source", "akshare")

    all_symbols = []
    sector_map = {}  # code → sector_name

    if data_source == "limit_up_inference":
        # 备用模式：直接用涨停板股票
        try:
            zt_df = ak.stock_zt_pool_em(date=datetime.date.today().strftime("%Y%m%d"))
            # 批量注册名称
            try:
                from backend.core.stock_name import save_names_batch
                save_names_batch([(str(r.get("代码", "")), str(r.get("名称", "")), "A")
                                  for _, r in zt_df.head(30).iterrows()])
            except Exception:
                pass
            # 取前20只涨停股直接扫描
            for _, row in zt_df.head(20).iterrows():
                code = str(row.get("代码", ""))
                name = str(row.get("名称", code))
                all_symbols.append({"代码": code, "名称": name, "板块": "涨停板"})
                sector_map[code] = "涨停板"
        except Exception:
            pass
    else:
        # 正常模式：各板块龙头
        for sector in hot_sectors:
            s_name = sector["name"]
            leaders = get_sector_leaders(s_name, top_n=6)
            for stock in leaders:
                code = str(stock.get("代码", ""))
                all_symbols.append({"代码": code, "名称": stock.get("名称", ""), "板块": s_name})
                sector_map[code] = s_name

    if not all_symbols:
        return {"scan_time": scan_time, "recommendations": [], "hot_sectors": hot_sectors,
                "source": data_source}

    # Step3: 并发扫描
    signals = scan_stocks(all_symbols, max_workers=3)

    # Step4: 格式化结果
    recommendations = []
    for sig in signals[:10]:  # 最多返回10只
        entry = sig.daily.buy_zone[0] if sig.daily.buy_zone else None
        stop = sig.daily.stop_loss
        target = sig.daily.target_price

        # 若日线无买点，用周线数据（周线同样需要可操作性检查）
        if entry is None and sig.weekly.buy_zone and sig.weekly.actionable:
            entry = sig.weekly.buy_zone[0]
            stop = sig.weekly.stop_loss
            target = sig.weekly.target_price

        # 可操作性标记
        actionable = sig.daily.actionable
        actionable_note = sig.daily.actionable_note

        # 若有买入价，做最终校验：买入价不能低于现价20%（过于偏离）
        current = sig.daily.price
        if entry and entry < current * 0.8:
            actionable = False
            actionable_note = (f"买入价¥{entry}距现价¥{current}偏离{(current-entry)/current*100:.0f}%，"
                               f"追高风险高，等待价格回调")

        recommendations.append({
            "symbol": sig.symbol,
            "name": sig.name,
            "sector": sector_map.get(sig.symbol, ""),
            "score": round(sig.score, 1),
            "resonance": sig.resonance,
            "combined_signal": sig.combined_signal,
            "combined_reason": sig.combined_reason,
            "daily_signal": sig.daily.signal_type,
            "daily_direction": sig.daily.direction,
            "weekly_signal": sig.weekly.signal_type,
            "weekly_direction": sig.weekly.direction,
            "current_price": current,
            "entry_price": entry,
            "stop_loss": stop,
            "target_price": target,
            "actionable": actionable,
            "actionable_note": actionable_note,
        })

    return {
        "scan_time": scan_time,
        "hot_sectors": hot_sectors,
        "scanned_count": len(all_symbols),
        "signal_count": len(signals),
        "recommendations": recommendations,
        "data_source": data_source,
        "note": sector_data.get("note", ""),
    }


def get_hot_sector_analysis() -> dict:
    """热点板块+龙头简报（不做缠论，纯行情快览）。"""
    sector_data = get_sector_rank(top_n=5)
    news = get_cls_telegraph(count=10)

    result = {
        "date": str(datetime.date.today()),
        "top_sectors": [],
        "latest_news": news[:5],
    }

    for s in sector_data.get("top_gain", [])[:5]:
        leaders = get_sector_leaders(s["name"], top_n=3)
        result["top_sectors"].append({
            "name": s["name"],
            "pct_chg": s.get("pct_chg"),
            "main_inflow": s.get("main_inflow"),
            "leaders": [{"code": l.get("代码"), "name": l.get("名称")} for l in leaders],
        })

    return result
