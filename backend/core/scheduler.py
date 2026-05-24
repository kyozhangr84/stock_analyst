"""定时任务 — APScheduler驱动，A股交易日自动运行。"""
import logging
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

logger = logging.getLogger(__name__)
_scheduler = None


def _is_trade_day() -> bool:
    """简单判断是否交易日（排除周末，不排除节假日）。"""
    import datetime
    return datetime.date.today().weekday() < 5


def job_morning_report():
    """09:15 — 每日早报：涨停板预测+板块快览（用昨日收盘数据）。"""
    if not _is_trade_day():
        return
    try:
        from backend.analysis.limit_up_analyzer import analyze_limit_up_stocks
        from backend.analysis.daily_report import generate_sector_report
        from backend.notifications.dingtalk import send_text

        sector = generate_sector_report()
        limit_up = analyze_limit_up_stocks()

        strong = [s for s in limit_up if s.get("rating") == "强"]
        msg = f"**📈 每日早报 {sector['date']}**\n\n"
        msg += f"**热点行业**（涨停板统计）\n"
        for s in (sector.get("top_gain") or [])[:3]:
            cnt = s.get("zt_count", "")
            msg += f"- {s['name']} {('涨停'+str(cnt)+'只') if cnt else ''}\n"
        msg += f"\n**强评级涨停股**（共{len(strong)}只）\n"
        for s in strong[:5]:
            msg += f"- {s['name']}({s['symbol']}) {s.get('reasoning','')[:40]}\n"

        send_text(msg, "每日早报")
        logger.info("早报推送完成")
    except Exception as e:
        logger.error(f"早报任务失败: {e}")


def job_afternoon_scan():
    """15:10 — 收盘后推荐扫描（当日涨停分析+龙头信号）。"""
    if not _is_trade_day():
        return
    try:
        from backend.analysis.stock_scanner import daily_recommendation_scan
        from backend.notifications.dingtalk import send_text
        from backend.core.tracker import save_recommendations

        result = daily_recommendation_scan(top_sectors=3)
        recs = result.get("recommendations", [])
        save_recommendations(recs)  # 存入历史追踪

        if not recs:
            send_text("收盘扫描完成，今日无明确缠论买点信号。", "收盘扫描")
            return

        msg = f"**🎯 收盘扫描 {result['scan_time']}**\n\n"
        msg += f"分析{result['scanned_count']}只，信号{result['signal_count']}只\n\n"
        for r in recs[:5]:
            entry = f"¥{r['entry_price']}" if r.get("entry_price") else "-"
            stop = f"¥{r['stop_loss']}" if r.get("stop_loss") else "-"
            msg += f"**{r['name']}({r['symbol']})** 评分{r['score']}\n"
            msg += f"- {r['combined_signal']} | {r['resonance']}\n"
            msg += f"- 买入:{entry} 止损:{stop}\n\n"

        send_text(msg, "收盘扫描推荐")
        logger.info(f"收盘扫描推送完成，{len(recs)}只推荐")
    except Exception as e:
        logger.error(f"收盘扫描任务失败: {e}")


def job_daily_data_refresh():
    """15:15 — 收盘后增量更新K线 + 清除API缓存，让下次请求拿到新数据。"""
    if not _is_trade_day():
        return
    try:
        from backend.core.data_init import _daily_incremental_update
        from backend.core import cache
        _daily_incremental_update()
        # 清除今日相关缓存，触发重算
        for k in ["sector_report", "limit_up", "hot_sectors"]:
            cache.invalidate(k)
        cache.invalidate_prefix("stock_full_")
        logger.info("K线增量更新完成，API缓存已清除")
    except Exception as e:
        logger.error(f"K线增量更新失败: {e}")


def job_stop_loss_check():
    """盘中止损检查 — 每小时整点（10:00-15:00）。"""
    if not _is_trade_day():
        return
    try:
        import datetime
        hour = datetime.datetime.now().hour
        if not (10 <= hour <= 14):
            return

        from backend.core.position_manager import get_portfolio
        from backend.data.market_data import get_realtime_quote
        from backend.core.position_manager import check_stop_loss
        from backend.notifications.dingtalk import send_stop_loss_alert

        portfolio = get_portfolio()
        holdings = portfolio.get("holdings", {})
        if not holdings:
            return

        codes = list(holdings.keys())
        try:
            quotes = get_realtime_quote(codes)
            for _, row in quotes.iterrows():
                code = str(row.get("代码", ""))
                price = float(row.get("最新价", 0) or 0)
                if price <= 0:
                    continue
                result = check_stop_loss(code, price)
                if result.get("triggered"):
                    h = holdings.get(code, {})
                    send_stop_loss_alert(code, h.get("name", code), result["loss_ratio"], price, result["cost"])
                    logger.warning(f"止损预警: {code} 亏损{abs(result['loss_ratio'])*100:.1f}%")
        except Exception:
            pass
    except Exception as e:
        logger.error(f"止损检查任务失败: {e}")


def start_scheduler():
    """启动后台调度器。"""
    global _scheduler
    if _scheduler and _scheduler.running:
        return

    _scheduler = BackgroundScheduler(timezone="Asia/Shanghai")

    # 09:15 每日早报
    _scheduler.add_job(job_morning_report, CronTrigger(hour=9, minute=15, day_of_week="mon-fri"), id="morning_report")
    # 15:10 收盘扫描
    _scheduler.add_job(job_afternoon_scan, CronTrigger(hour=15, minute=10, day_of_week="mon-fri"), id="afternoon_scan")
    # 15:15 增量更新K线缓存 + 清除旧API缓存
    _scheduler.add_job(job_daily_data_refresh, CronTrigger(hour=15, minute=15, day_of_week="mon-fri"), id="daily_data_refresh")
    # 10:00-14:00 每小时止损检查
    _scheduler.add_job(job_stop_loss_check, CronTrigger(hour="10-14", minute=0, day_of_week="mon-fri"), id="stop_loss_check")

    _scheduler.start()
    logger.info("调度器已启动：早报09:15 | 收盘扫描15:10 | K线更新15:15 | 止损检查10-14点整")
    return _scheduler


def stop_scheduler():
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown()
