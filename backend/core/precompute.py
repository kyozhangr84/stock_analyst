"""
后台预计算 — 主动刷新慢接口，用户请求时直接返回缓存。

策略：
  - 应用启动 → 异步触发预计算（不阻塞启动）
  - APScheduler 每天收盘后重算推荐
  - 用户请求时：命中缓存直接返回，未命中则实时计算并存缓存
"""
import threading
import logging
from backend.core import cache

logger = logging.getLogger(__name__)


def precompute_sector_report():
    """后台计算每日板块报告，写入缓存。"""
    key = "sector_report"
    try:
        from backend.analysis.daily_report import generate_sector_report
        data = generate_sector_report.__wrapped__() if hasattr(generate_sector_report, '__wrapped__') else generate_sector_report()
        # 直接调用原始函数（绕过缓存装饰器，再写回）
        from backend.data.market_data import get_sector_rank
        from backend.analysis.ai_analyzer import summarize_daily_sectors
        import datetime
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
        logger.info("板块报告预计算完成")
    except Exception as e:
        logger.warning(f"板块报告预计算失败: {e}")


def precompute_hot_sectors():
    """后台计算热点板块快览。"""
    key = "hot_sectors"
    try:
        from backend.analysis.stock_scanner import get_hot_sector_analysis
        result = get_hot_sector_analysis()
        cache.set(key, result, cache.TTL_HOT_SECTORS)
        logger.info("热点板块预计算完成")
    except Exception as e:
        logger.warning(f"热点板块预计算失败: {e}")


def precompute_limit_up():
    """后台计算涨停板分析（收盘后）。"""
    key = "limit_up"
    try:
        from backend.analysis.limit_up_analyzer import analyze_limit_up_stocks
        stocks = analyze_limit_up_stocks()
        import datetime
        result = {"stocks": stocks, "generated_at": datetime.datetime.now().isoformat()}
        cache.set(key, result, cache.TTL_LIMIT_UP)
        logger.info(f"涨停板预计算完成: {len(stocks)}只")
    except Exception as e:
        logger.warning(f"涨停板预计算失败: {e}")


def startup_precompute():
    """
    启动时后台异步预计算。
    不阻塞主进程，2秒后开始（等待其他组件初始化）。
    """
    def _run():
        import time
        time.sleep(3)
        logger.info("开始后台预计算...")
        # 先算快的
        precompute_hot_sectors()
        # 再算慢的
        precompute_sector_report()
        # 涨停板（非交易时间可能为空）
        precompute_limit_up()
        logger.info("后台预计算全部完成，API响应将直接读缓存")

    t = threading.Thread(target=_run, daemon=True, name="startup-precompute")
    t.start()
