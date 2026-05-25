"""主应用入口。"""
import datetime
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pathlib import Path
import uvicorn

from contextlib import asynccontextmanager
from backend.analysis.daily_report import generate_sector_report
from backend.analysis.limit_up_analyzer import analyze_limit_up_stocks
from backend.analysis.stock_scanner import daily_recommendation_scan, get_hot_sector_analysis
from backend.analysis.multi_timeframe import analyze_multi_timeframe
from backend.core.position_manager import get_portfolio, get_portfolio_with_pnl, add_position, remove_position, check_can_buy, check_stop_loss
from backend.core.tracker import get_stats, get_pending_recommendations, update_result, save_recommendations
from backend.core.scheduler import start_scheduler, stop_scheduler
from backend.analysis.backtester import backtest_symbol, batch_backtest
from backend.trading.broker_interface import get_broker
from backend.core import cache
from backend.core.watchlist import get_watchlist, add_to_watchlist, remove_from_watchlist
from backend.analysis.trend_predictor import predict_trend
from backend.core.stock_name import get_stock_name, get_names_batch, save_name
from backend.core.config import HOST, PORT


@asynccontextmanager
async def lifespan(application):
    from backend.core.database import init_db
    from backend.core.data_init import startup_data_init
    from backend.core.precompute import startup_precompute
    from backend.core.stock_name import (
        bulk_import_from_watchlist, bulk_import_from_limit_up,
        bulk_import_all_from_baostock
    )
    init_db()
    bulk_import_from_watchlist()   # 立即从关注列表预填名称
    start_scheduler()
    startup_data_init()
    startup_precompute()
    import threading
    # 延迟导入：涨停板名称（10秒后，等网络稳定）
    threading.Timer(10, bulk_import_from_limit_up).start()
    # 延迟导入：baostock全量A股名称（20秒后，后台静默）
    threading.Timer(20, bulk_import_all_from_baostock).start()
    yield
    stop_scheduler()

BASE_DIR = Path(__file__).parent.parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "frontend" / "templates"))

app = FastAPI(title="股票交易分析系统", version="0.2.0", lifespan=lifespan)

# ─── Web页面 ───────────────────────────────────────────────

@app.get("/_common.js")
async def common_js():
    return FileResponse(str(BASE_DIR / "frontend" / "templates" / "_common.js"),
                        media_type="application/javascript")


@app.get("/guide", response_class=HTMLResponse)
async def guide_page(request: Request):
    return templates.TemplateResponse(request, "guide.html")


@app.get("/api/dashboard")
async def api_dashboard():
    """
    首页智能仪表盘数据 — 并行聚合所有关键信息。
    告诉用户：今天该做什么。
    """
    import asyncio
    from backend.core.watchlist import get_watchlist
    from backend.core.position_manager import get_portfolio

    key = "dashboard"
    hit = cache.get(key)
    if hit:
        return {**hit, "_cached": True}

    # 1. 持仓（快，读DB）
    portfolio = get_portfolio()

    # 2. 关注列表（快，读DB）
    watchlist = get_watchlist()

    # 3. 关注股票信号（从缓存读，不实时计算）
    watch_signals = []
    for w in watchlist[:8]:
        sym = w["symbol"]
        cached_sig = cache.get(f"watch_analysis_{sym}") or cache.get(f"stock_full_{sym}")
        if cached_sig:
            watch_signals.append({
                "symbol": sym,
                "name": w["name"],
                "market": w["market"],
                "signal": cached_sig.get("chan", cached_sig.get("multi_timeframe", {})).get(
                    "signal_type", "未分析"),
                "actionable": cached_sig.get("chan", {}).get("actionable", True),
                "price": cached_sig.get("current_price"),
                "action": cached_sig.get("decision", {}).get("action", "-"),
            })
        else:
            watch_signals.append({
                "symbol": sym, "name": w["name"],
                "market": w["market"], "signal": "待分析",
                "actionable": None, "price": None, "action": "-",
            })

    # 4. 止损预警（从持仓算）
    stop_alerts = []
    for sym, h in portfolio.get("holdings", {}).items():
        if h.get("stop_triggered"):
            stop_alerts.append({
                "symbol": sym, "name": h.get("name", sym),
                "pnl_pct": h.get("pnl_pct", 0),
                "current": h.get("current_price", 0),
                "cost": h.get("cost", 0),
            })

    # 5. 快速板块（从缓存读）
    sectors_cache = cache.get("hot_sectors") or cache.get("sector_report")
    top3_sectors = []
    if sectors_cache:
        gains = sectors_cache.get("top_sectors", sectors_cache.get("top_gain", []))
        top3_sectors = gains[:3]

    result = {
        "date": str(datetime.date.today()),
        "generated_at": datetime.datetime.now().strftime("%H:%M"),
        "portfolio": {
            "position_ratio": portfolio["position_ratio"],
            "cash": portfolio["cash"],
            "stock_count": portfolio["stock_count"],
            "total_cost": portfolio["total_cost"],
        },
        "stop_alerts": stop_alerts,
        "watch_signals": watch_signals,
        "top3_sectors": top3_sectors,
        "action_items": _build_action_items(portfolio, watch_signals, stop_alerts),
    }
    cache.set(key, result, 300)  # 5分钟缓存
    return result


def _build_action_items(portfolio, watch_signals, stop_alerts) -> list[dict]:
    """生成今日操作清单（优先级排序）。"""
    items = []

    # 止损优先
    for a in stop_alerts:
        items.append({
            "priority": "high",
            "type": "stop_loss",
            "icon": "🚨",
            "title": f"止损预警：{a['name']}",
            "desc": f"当前亏损 {abs(a['pnl_pct']):.1f}%，已触发止损线，建议立即处理",
            "action_label": "查看详情",
            "action_url": f"/stock/{a['symbol']}",
        })

    # 可操作买点
    for w in watch_signals:
        if w.get("actionable") and "买" in w.get("signal", ""):
            items.append({
                "priority": "high",
                "type": "buy_signal",
                "icon": "🎯",
                "title": f"买点信号：{w['name']}",
                "desc": f"{w['signal']}，现价¥{w['price']}，建议：{w['action']}",
                "action_label": "查看详情",
                "action_url": f"/stock/{w['symbol']}",
            })

    # 仓位预警
    ratio = portfolio["position_ratio"]
    if ratio > 0.45:
        items.append({
            "priority": "medium",
            "type": "position_warn",
            "icon": "⚠",
            "title": f"仓位偏高：{ratio*100:.0f}%",
            "desc": f"已接近50%上限，剩余资金{(portfolio['cash']/10000):.1f}万，谨慎加仓",
            "action_label": "仓位管理",
            "action_url": "/positions",
        })

    # 待分析提示
    unanalyzed = [w for w in watch_signals if w.get("signal") == "待分析"]
    if unanalyzed:
        items.append({
            "priority": "low",
            "type": "pending_analysis",
            "icon": "📊",
            "title": f"关注列表待分析：{len(unanalyzed)}只",
            "desc": f"{', '.join(w['name'] for w in unanalyzed[:3])} 等待分析，点击关注页更新",
            "action_label": "去分析",
            "action_url": "/watchlist",
        })

    # 空仓提示
    if ratio < 0.1 and portfolio["stock_count"] == 0:
        items.append({
            "priority": "low",
            "type": "empty_position",
            "icon": "💡",
            "title": "当前空仓",
            "desc": "可前往推荐页扫描热点板块买点，或查看关注列表",
            "action_label": "扫描推荐",
            "action_url": "/recommend",
        })

    return items


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(request, "index.html")


@app.get("/report", response_class=HTMLResponse)
async def report_page(request: Request):
    return templates.TemplateResponse(request, "report.html")


@app.get("/positions", response_class=HTMLResponse)
async def positions_page(request: Request):
    portfolio = get_portfolio()
    return templates.TemplateResponse(request, "positions.html", {"portfolio": portfolio})


@app.get("/recommend", response_class=HTMLResponse)
async def recommend_page(request: Request):
    return templates.TemplateResponse(request, "recommend.html")


@app.get("/tracker", response_class=HTMLResponse)
async def tracker_page(request: Request):
    return templates.TemplateResponse(request, "tracker.html")


@app.get("/watchlist", response_class=HTMLResponse)
async def watchlist_page(request: Request):
    return templates.TemplateResponse(request, "watchlist.html")


@app.get("/stock/{symbol}", response_class=HTMLResponse)
async def stock_detail_page(request: Request, symbol: str):
    return templates.TemplateResponse(request, "stock_detail.html", {"symbol": symbol})


@app.get("/api/stock-klines/{symbol}")
async def api_stock_klines(symbol: str, period: str = "daily", count: int = 120):
    """K线数据（供前端图表使用）。"""
    from backend.data.market_data import get_klines
    key = f"klines_{symbol}_{period}_{count}"
    hit = cache.get(key)
    if hit:
        return hit
    df = get_klines(symbol, period=period, count=count)
    data = {
        "symbol": symbol,
        "period": period,
        "dates": df["date"].dt.strftime("%Y-%m-%d").tolist(),
        "ohlcv": [[float(r.open), float(r.close), float(r.low), float(r.high)]
                  for _, r in df.iterrows()],
        "volumes": df["volume"].tolist(),
        "closes": df["close"].tolist(),
    }
    cache.set(key, data, 900)  # 15分钟缓存
    return data


@app.get("/api/stock-name/{symbol}")
async def api_stock_name(symbol: str):
    """查询股票名称（供前端使用）。"""
    return {"symbol": symbol, "name": get_stock_name(symbol)}


@app.get("/api/stock-detail/{symbol}")
async def api_stock_detail(symbol: str, name: str = "", refresh: bool = False):
    """
    股票详情全量数据：缠论+预测+消息面。
    name为空时自动从名称缓存解析。
    """
    # 自动解析名称，不再依赖调用方传参
    resolved_name = name or get_stock_name(symbol)

    key = f"stock_detail_{symbol}"
    if not refresh:
        hit = cache.get(key)
        if hit:
            hit["name"] = resolved_name  # 确保名称最新
            return {**hit, "_cached": True}

    from backend.data.market_data import get_klines
    from backend.data.news_data import get_all_news_for_stock, get_eastmoney_news
    from backend.analysis.chan_analyzer import analyze_stock
    from backend.analysis.trend_predictor import predict_trend
    from backend.analysis.ai_analyzer import analyze_news_sentiment, generate_trade_decision

    df_d = get_klines(symbol, "daily", 500)
    df_w = get_klines(symbol, "weekly", 150)

    # 缠论信号
    chan = analyze_stock(symbol, df_d)

    # 走势预测
    pred = predict_trend(symbol, resolved_name, df_d, df_w)

    # 消息面
    news_raw = get_all_news_for_stock(symbol)
    all_news = news_raw.get("announcements", []) + news_raw.get("em_news", [])
    news_analysis = analyze_news_sentiment(all_news, symbol, resolved_name)

    # 综合决策
    pos_check = check_can_buy(symbol, 30000)
    decision = generate_trade_decision(chan, news_analysis, pos_check)

    result = {
        "symbol": symbol,
        "name": resolved_name,
        "current_price": chan.price,
        "chan": {
            "signal_type": chan.signal_type,
            "direction": chan.direction,
            "reason": chan.reason,
            "buy_zone": chan.buy_zone,
            "stop_loss": chan.stop_loss,
            "target_price": chan.target_price,
            "actionable": chan.actionable,
            "actionable_note": chan.actionable_note,
            "confidence": chan.confidence,
        },
        "prediction": {
            "trend_direction": pred.trend_direction,
            "position_in_trend": pred.position_in_trend,
            "current_structure": pred.current_structure,
            "key_levels": [{"price": l.price, "type": l.level_type,
                             "source": l.source, "strength": l.strength}
                           for l in pred.key_levels],
            "bull_scenario": vars(pred.bull_scenario),
            "bear_scenario": vars(pred.bear_scenario),
            "near_term_outlook": pred.near_term_outlook,
            "operation_guide": pred.operation_guide,
            "risk_warning": pred.risk_warning,
            "confidence": pred.confidence,
        },
        "news": {**news_analysis, "items": all_news[:8]},
        "decision": decision,
        "position_check": pos_check,
    }
    cache.set(key, result, cache.TTL_STOCK_ANALYSIS)
    return result


# ─── API接口 ───────────────────────────────────────────────

@app.get("/api/sector-report")
async def api_sector_report(refresh: bool = False):
    """板块涨跌报告（每日）。refresh=true强制重算。"""
    key = "sector_report"
    if not refresh:
        hit = cache.get(key)
        if hit:
            return {**hit, "_cached": True}
    from backend.data.market_data import get_sector_rank
    from backend.analysis.ai_analyzer import summarize_daily_sectors
    sector_data = get_sector_rank(top_n=10)
    ai_summary = summarize_daily_sectors(sector_data)
    result = {
        "date": sector_data["date"],
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "top_gain": sector_data["top_gain"],
        "top_loss": sector_data["top_loss"],
        "ai_summary": ai_summary,
    }
    cache.set(key, result, cache.TTL_SECTOR_REPORT)
    return result


@app.get("/api/limit-up")
async def api_limit_up(refresh: bool = False):
    """涨停股分析。refresh=true强制重算。"""
    key = "limit_up"
    if not refresh:
        hit = cache.get(key)
        if hit:
            return {**hit, "_cached": True}
    stocks = analyze_limit_up_stocks()
    result = {"stocks": stocks, "generated_at": datetime.datetime.now().isoformat()}
    cache.set(key, result, cache.TTL_LIMIT_UP)
    return result


@app.get("/api/portfolio")
async def api_portfolio(realtime: bool = False):
    """当前持仓。realtime=true时获取实时价格和盈亏。"""
    if realtime:
        return get_portfolio_with_pnl()
    return get_portfolio()


@app.post("/api/portfolio/buy")
async def api_buy(symbol: str, name: str, shares: int, price: float):
    """买入记录。"""
    amount = shares * price
    check = check_can_buy(symbol, amount)
    if not check["can_buy"]:
        raise HTTPException(status_code=400, detail=check["reason"])
    add_position(symbol, name, shares, price)
    return {"status": "ok", "message": f"已买入{name} {shares}股 @{price}"}


@app.post("/api/portfolio/sell")
async def api_sell(symbol: str, shares: int, price: float):
    """卖出记录。"""
    if not remove_position(symbol, shares, price):
        raise HTTPException(status_code=404, detail=f"持仓中没有{symbol}")
    return {"status": "ok", "message": f"已卖出{symbol} {shares}股 @{price}"}


@app.get("/api/stop-loss-check/{symbol}")
async def api_stop_loss(symbol: str, current_price: float):
    """止损检查。"""
    return check_stop_loss(symbol, current_price)


@app.get("/api/stock-analysis/{symbol}")
async def api_stock_analysis(symbol: str):
    """单股分析（缠论+消息+建议）。"""
    from backend.data.market_data import get_klines
    from backend.data.news_data import get_all_news_for_stock
    from backend.analysis.chan_analyzer import analyze_stock
    from backend.analysis.ai_analyzer import analyze_news_sentiment, generate_trade_decision

    klines = get_klines(symbol, period="daily", count=120)
    signal = analyze_stock(symbol, klines)
    news = get_all_news_for_stock(symbol)
    all_news = news.get("announcements", []) + news.get("em_news", [])
    news_analysis = analyze_news_sentiment(all_news, symbol)
    amount_estimate = 30000
    position_check = check_can_buy(symbol, amount_estimate)
    decision = generate_trade_decision(signal, news_analysis, position_check)

    return {
        "symbol": symbol,
        "chan": {
            "signal_type": signal.signal_type,
            "direction": signal.direction,
            "reason": signal.reason,
            "price": signal.price,
            "buy_zone": signal.buy_zone,
            "stop_loss": signal.stop_loss,
            "target_price": signal.target_price,
        },
        "news": news_analysis,
        "decision": decision,
        "position_check": position_check,
    }


@app.get("/api/watchlist")
async def api_watchlist():
    """获取关注列表。"""
    return {"stocks": get_watchlist()}


@app.post("/api/watchlist")
async def api_watchlist_add(symbol: str, name: str, market: str = "A", note: str = ""):
    """添加关注。"""
    add_to_watchlist(symbol, name, market, note)
    return {"status": "ok", "message": f"已添加 {name}({symbol})"}


@app.delete("/api/watchlist/{symbol}")
async def api_watchlist_remove(symbol: str):
    """移除关注。"""
    remove_from_watchlist(symbol)
    return {"status": "ok"}


@app.get("/api/watchlist/analysis")
async def api_watchlist_analysis(refresh: bool = False):
    """
    关注列表批量分析（缠论+走势预测）。
    每只股票缓存2小时。
    """
    stocks = get_watchlist()
    results = []
    for s in stocks:
        sym, name = s["symbol"], s["name"]
        key = f"watch_analysis_{sym}"
        if not refresh:
            hit = cache.get(key)
            if hit:
                results.append(hit)
                continue
        try:
            from backend.data.market_data import get_klines
            df_d = get_klines(sym, "daily", 500)
            df_w = get_klines(sym, "weekly", 150)
            pred = predict_trend(sym, name, df_d, df_w)
            item = {
                "symbol": sym, "name": name, "market": s["market"],
                "current_price": pred.current_price,
                "trend_direction": pred.trend_direction,
                "position_in_trend": pred.position_in_trend,
                "current_structure": pred.current_structure,
                "key_levels": [{"price": l.price, "type": l.level_type,
                                 "source": l.source, "strength": l.strength}
                                for l in pred.key_levels],
                "bull_scenario": {
                    "condition": pred.bull_scenario.condition,
                    "target": pred.bull_scenario.target,
                    "target_desc": pred.bull_scenario.target_desc,
                    "probability": pred.bull_scenario.probability,
                },
                "bear_scenario": {
                    "condition": pred.bear_scenario.condition,
                    "target": pred.bear_scenario.target,
                    "target_desc": pred.bear_scenario.target_desc,
                    "probability": pred.bear_scenario.probability,
                },
                "near_term_outlook": pred.near_term_outlook,
                "operation_guide": pred.operation_guide,
                "risk_warning": pred.risk_warning,
                "confidence": pred.confidence,
            }
            cache.set(key, item, 7200)
            results.append(item)
        except Exception as e:
            results.append({"symbol": sym, "name": name, "market": s["market"],
                             "error": str(e)})
    return {"analysis": results, "count": len(results)}


@app.get("/api/watchlist/trend/{symbol}")
async def api_watchlist_trend(symbol: str, name: str = "", refresh: bool = False):
    """单股走势预测详情。"""
    from dataclasses import asdict
    key = f"watch_analysis_{symbol}"
    if not refresh:
        hit = cache.get(key)
        if hit:
            return {**hit, "_cached": True}
    from backend.data.market_data import get_klines
    df_d = get_klines(symbol, "daily", 500)
    df_w = get_klines(symbol, "weekly", 150)
    pred = predict_trend(symbol, name, df_d, df_w)
    result = {
        "symbol": symbol, "name": name,
        "current_price": pred.current_price,
        "trend_direction": pred.trend_direction,
        "position_in_trend": pred.position_in_trend,
        "current_structure": pred.current_structure,
        "key_levels": [vars(l) for l in pred.key_levels],
        "bull_scenario": vars(pred.bull_scenario),
        "bear_scenario": vars(pred.bear_scenario),
        "near_term_outlook": pred.near_term_outlook,
        "operation_guide": pred.operation_guide,
        "risk_warning": pred.risk_warning,
        "confidence": pred.confidence,
    }
    cache.set(key, result, 7200)
    return result


@app.get("/api/tracker/stats")
async def api_tracker_stats():
    """推荐历史准确率统计。"""
    return get_stats()


@app.get("/api/tracker/pending")
async def api_tracker_pending():
    """待跟踪的推荐列表。"""
    return {"pending": get_pending_recommendations()}


@app.post("/api/tracker/update")
async def api_tracker_update(symbol: str, date: str, exit_price: float, result: str):
    """更新推荐结果（复盘时调用）。result: 成功/止损/未触发"""
    update_result(symbol, date, exit_price, result)
    return {"status": "ok"}


@app.get("/api/recommend")
async def api_recommend(top_sectors: int = 3, refresh: bool = False):
    """
    每日推荐扫描（最重接口，约60-120秒）。
    有缓存时直接返回，refresh=true强制重算。
    """
    key = f"recommend_{top_sectors}"
    if not refresh:
        hit = cache.get(key)
        if hit:
            return {**hit, "_cached": True}
    result = daily_recommendation_scan(top_sectors=top_sectors)
    cache.set(key, result, cache.TTL_RECOMMEND)
    return result


@app.get("/api/hot-sectors")
async def api_hot_sectors(refresh: bool = False):
    """热点板块快览。"""
    key = "hot_sectors"
    if not refresh:
        hit = cache.get(key)
        if hit:
            return {**hit, "_cached": True}
    result = get_hot_sector_analysis()
    cache.set(key, result, cache.TTL_HOT_SECTORS)
    return result


@app.get("/api/stock-analysis-full/{symbol}")
async def api_stock_analysis_full(symbol: str, name: str = "", refresh: bool = False):
    """单股完整分析：日线+周线双周期缠论+消息面+决策。缓存15分钟。"""
    key = f"stock_full_{symbol}"
    if not refresh:
        hit = cache.get(key)
        if hit:
            return {**hit, "_cached": True}

    from backend.data.news_data import get_all_news_for_stock
    from backend.analysis.ai_analyzer import analyze_news_sentiment, generate_trade_decision

    mf = analyze_multi_timeframe(symbol, name)

    # 消息面
    news = get_all_news_for_stock(symbol)
    all_news = news.get("announcements", []) + news.get("em_news", [])
    news_analysis = analyze_news_sentiment(all_news, symbol, name)

    # 决策
    amount_est = 30000
    position_check = check_can_buy(symbol, amount_est)
    decision = generate_trade_decision(mf.daily, news_analysis, position_check)

    result = {
        "symbol": symbol,
        "name": name,
        "multi_timeframe": {
            "resonance": mf.resonance,
            "combined_signal": mf.combined_signal,
            "combined_reason": mf.combined_reason,
            "score": mf.score,
            "daily": {
                "signal_type": mf.daily.signal_type,
                "direction": mf.daily.direction,
                "reason": mf.daily.reason,
                "price": mf.daily.price,
                "buy_zone": mf.daily.buy_zone,
                "stop_loss": mf.daily.stop_loss,
                "target_price": mf.daily.target_price,
            },
            "weekly": {
                "signal_type": mf.weekly.signal_type,
                "direction": mf.weekly.direction,
                "reason": mf.weekly.reason,
            },
        },
        "news": news_analysis,
        "decision": decision,
        "position_check": position_check,
    }
    cache.set(key, result, cache.TTL_STOCK_ANALYSIS)
    return result


# ─── 数据状态 ─────────────────────────────────────────────────

@app.get("/api/data-status")
async def api_data_status():
    """K线缓存和数据初始化进度。"""
    from backend.core.data_init import get_data_status
    return get_data_status()


@app.get("/api/cache-stats")
async def api_cache_stats():
    """API缓存统计。"""
    return cache.cache_stats()


@app.post("/api/cache/invalidate")
async def api_cache_invalidate(prefix: str = ""):
    """强制清除缓存（调试用）。"""
    if prefix:
        cache.invalidate_prefix(prefix)
    else:
        for k in ["sector_report", "limit_up", "hot_sectors", "recommend_3"]:
            cache.invalidate(k)
    return {"status": "ok", "message": f"缓存已清除（prefix={prefix or 'all'}）"}


# ─── 回测 ──────────────────────────────────────────────────

@app.get("/backtest", response_class=HTMLResponse)
async def backtest_page(request: Request):
    return templates.TemplateResponse(request, "backtest.html")


@app.get("/api/backtest/{symbol}")
async def api_backtest(symbol: str, name: str = "", months: int = 6):
    """单股缠论策略回测。months: 回测月数（默认6）。"""
    from dataclasses import asdict
    report = backtest_symbol(symbol, name, months)
    return asdict(report)


@app.post("/api/backtest/batch")
async def api_backtest_batch(symbols: list[dict], months: int = 6):
    """批量回测。body: [{"代码":"000001","名称":"平安银行"}]"""
    return {"results": batch_backtest(symbols, months)}


# ─── 交易接口 ─────────────────────────────────────────────

@app.get("/api/broker/account")
async def api_broker_account():
    """账户信息（模拟盘或实盘）。"""
    broker = get_broker()
    return broker.get_account_info()


@app.post("/api/broker/buy")
async def api_broker_buy(symbol: str, shares: int, price: float = 0):
    """下买单（模拟盘自动记录，实盘需配置QMT）。"""
    check = check_can_buy(symbol, shares * price)
    if not check["can_buy"]:
        raise HTTPException(status_code=400, detail=check["reason"])
    broker = get_broker()
    from dataclasses import asdict
    order = broker.buy(symbol, shares, price)
    return asdict(order)


@app.post("/api/broker/sell")
async def api_broker_sell(symbol: str, shares: int, price: float = 0):
    """下卖单。"""
    broker = get_broker()
    from dataclasses import asdict
    order = broker.sell(symbol, shares, price)
    return asdict(order)


@app.get("/api/market-status")
async def api_market_status():
    """A股市场状态：开市/休市/午休，价格说明，数据刷新建议。"""
    from backend.core.market_hours import get_market_status
    return get_market_status()


# ─── 系统健康 ─────────────────────────────────────────────

@app.get("/api/health")
async def api_health():
    """系统健康检查。"""
    import datetime as dt
    from backend.core.database import DB_PATH
    checks = {}

    # 数据库
    checks["database"] = "ok" if DB_PATH.exists() else "missing"

    # AkShare
    try:
        import akshare as ak
        checks["akshare"] = "ok"
    except Exception:
        checks["akshare"] = "error"

    # czsc
    try:
        import czsc
        checks["czsc"] = czsc.__version__
    except Exception:
        checks["czsc"] = "error"

    # Claude API
    from backend.analysis.ai_analyzer import _API_ENABLED
    checks["claude_api"] = "configured" if _API_ENABLED else "not_configured"

    # baostock
    try:
        import baostock
        checks["baostock"] = "ok"
    except Exception:
        checks["baostock"] = "error"

    return {
        "status": "ok",
        "version": "0.3.0",
        "time": dt.datetime.now().isoformat(),
        "checks": checks,
    }


if __name__ == "__main__":
    uvicorn.run("backend.api.main:app", host=HOST, port=PORT, reload=True)
