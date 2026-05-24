"""
启动时数据初始化 — 自动检查并下载历史K线。

逻辑：
  1. 检查 klines.db 是否有足够数据
  2. 不足 → 后台线程异步下载关注列表股票
  3. 有数据 → 只做增量更新（今日新K线）
  4. 进度写入 DB，前端 /api/data-status 可查询
"""
import threading
import logging
import datetime
from backend.core.database import SessionLocal
from sqlalchemy import Column, String, Integer, Float, DateTime
from sqlalchemy.orm import declarative_base
from sqlalchemy.sql import func
from backend.core.config import CACHE_DIR

logger = logging.getLogger(__name__)

# ─── 下载进度追踪表 ──────────────────────────────────────────
from backend.core.database import Base, engine

class DataInitStatus(Base):
    __tablename__ = "data_init_status"
    id         = Column(Integer, primary_key=True, autoincrement=True)
    task       = Column(String(30), unique=True)
    status     = Column(String(20))   # "pending"/"running"/"done"/"error"
    total      = Column(Integer, default=0)
    finished   = Column(Integer, default=0)
    message    = Column(String(200))
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

Base.metadata.create_all(engine)


def _update_status(task: str, status: str, total: int = 0,
                   finished: int = 0, message: str = ""):
    db = SessionLocal()
    try:
        row = db.query(DataInitStatus).filter_by(task=task).first()
        if row:
            row.status = status
            row.total = total
            row.finished = finished
            row.message = message
        else:
            db.add(DataInitStatus(task=task, status=status,
                                  total=total, finished=finished, message=message))
        db.commit()
    finally:
        db.close()


def get_data_status() -> dict:
    """给前端 /api/data-status 用的进度查询。"""
    db = SessionLocal()
    try:
        rows = db.query(DataInitStatus).all()
        from backend.data.kline_cache import cache_size
        stats = cache_size()
        return {
            "kline_cache": stats,
            "tasks": [{"task": r.task, "status": r.status,
                       "total": r.total, "finished": r.finished,
                       "progress_pct": round(r.finished / r.total * 100, 1) if r.total else 0,
                       "message": r.message} for r in rows],
        }
    finally:
        db.close()


# ─── 关注列表（与 download_history.py 保持一致） ────────────
WATCHLIST = [
    ("000001", "平安银行"), ("000002", "万科A"),
    ("600000", "浦发银行"), ("600036", "招商银行"),
    ("600519", "贵州茅台"), ("000858", "五粮液"),
    ("002594", "比亚迪"),   ("300750", "宁德时代"),
    ("601318", "中国平安"), ("600900", "长江电力"),
    ("601288", "农业银行"), ("600016", "民生银行"),
    ("002415", "海康威视"), ("000725", "京东方A"),
    ("600276", "恒瑞医药"), ("000063", "中兴通讯"),
]


def _check_needs_download() -> bool:
    """检查是否需要全量下载（缓存中股票数 < 关注列表一半）。"""
    try:
        from backend.data.kline_cache import cache_size
        stats = cache_size()
        return stats.get("symbols_cached", 0) < len(WATCHLIST) // 2
    except Exception:
        return True


def _download_watchlist():
    """后台下载关注列表 + 涨停板热股 3年历史数据。"""
    import time
    from backend.data.kline_cache import (
        download_history_baostock, incremental_update, get_latest_date
    )
    from backend.core.watchlist import get_watchlist

    # 1. 【优先】用户关注列表（含港股）
    user_watchlist = get_watchlist()
    priority_stocks = [(w["symbol"], w["name"], w["market"]) for w in user_watchlist]

    # 先下载关注列表
    _update_status("history_download", "running",
                   total=len(priority_stocks), finished=0,
                   message=f"优先下载关注列表{len(priority_stocks)}只...")
    for i, (code, name, market) in enumerate(priority_stocks):
        try:
            if market == "HK":
                from backend.data.hk_data import download_hk_history_to_cache
                n_d = download_hk_history_to_cache(code, years=3, period="daily")
                n_w = download_hk_history_to_cache(code, years=3, period="weekly")
            else:
                n_d = download_history_baostock(code, years=3, period="daily")
                n_w = download_history_baostock(code, years=3, period="weekly")
            _update_status("history_download", "running",
                           total=len(priority_stocks), finished=i+1,
                           message=f"[关注] {name}({code}) ✓ {n_d}日+{n_w}周")
        except Exception as e:
            logger.warning(f"关注列表下载失败 {code}: {e}")
        time.sleep(0.5)

    # 2. 默认关注列表（WATCHLIST常量，A股）
    stocks = [(s, n, "A") for s, n in WATCHLIST if s not in {p[0] for p in priority_stocks}]

    # 2. 补充今日涨停板热股
    try:
        import akshare as ak
        zt_df = ak.stock_zt_pool_em(
            date=datetime.date.today().strftime("%Y%m%d"))
        for _, row in zt_df.head(20).iterrows():
            code = str(row.get("代码", ""))
            name = str(row.get("名称", ""))
            if code and code not in {s[0] for s in stocks}:
                stocks.append((code, name, "A"))
    except Exception:
        pass

    total = len(stocks)
    _update_status("history_download", "running", total=total, finished=0,
                   message=f"开始下载{total}只股票历史数据")

    success = 0
    for i, (code, name, market) in enumerate(stocks):
        try:
            if market == "HK":
                # 港股走AkShare，不支持baostock
                from backend.data.hk_data import download_hk_history_to_cache
                n_d = download_hk_history_to_cache(code, years=3, period="daily")
                n_w = download_hk_history_to_cache(code, years=3, period="weekly")
                success += 1
                _update_status("history_download", "running",
                               total=total, finished=i+1,
                               message=f"[{i+1}/{total}] {name}({code}) ✓ HK {n_d}日+{n_w}周")
                time.sleep(0.5)
                continue

            # A股：有数据则只增量
            latest = get_latest_date(code, "daily")
            if latest:
                n = incremental_update(code, "daily")
                incremental_update(code, "weekly")
                if n == 0:
                    _update_status("history_download", "running",
                                   total=total, finished=i+1,
                                   message=f"[{i+1}/{total}] {name} 已是最新")
                    continue

            n_d = download_history_baostock(code, years=3, period="daily")
            n_w = download_history_baostock(code, years=3, period="weekly")
            success += 1
            _update_status("history_download", "running",
                           total=total, finished=i+1,
                           message=f"[{i+1}/{total}] {name}({code}) ✓ {n_d}日+{n_w}周")
        except Exception as e:
            logger.warning(f"下载失败 {code}: {e}")
            _update_status("history_download", "running",
                           total=total, finished=i+1,
                           message=f"[{i+1}/{total}] {name} 失败: {e}")
        time.sleep(0.3)

    _update_status("history_download", "done",
                   total=total, finished=total,
                   message=f"完成：{success}/{total}只，数据已就绪")
    logger.info(f"历史数据下载完成: {success}/{total}")


def _daily_incremental_update():
    """每日交易结束后增量更新所有已缓存股票。"""
    from backend.data.kline_cache import cache_size, incremental_update, _Session, KLine
    from sqlalchemy import func as sqlfunc
    import time

    db = _Session()
    try:
        symbols = [r[0] for r in db.query(KLine.symbol).distinct().all()]
    finally:
        db.close()

    if not symbols:
        return

    _update_status("daily_update", "running", total=len(symbols),
                   message="增量更新K线...")
    updated = 0
    for i, sym in enumerate(symbols):
        try:
            n = incremental_update(sym, "daily")
            incremental_update(sym, "weekly")
            if n > 0:
                updated += 1
        except Exception:
            pass
        time.sleep(0.2)

    _update_status("daily_update", "done", total=len(symbols), finished=len(symbols),
                   message=f"增量更新完成：{updated}只有新数据")


def startup_data_init():
    """
    应用启动时调用。后台线程异步执行，不阻塞启动。
    """
    def _run():
        import time
        time.sleep(5)  # 等待应用完全启动

        if _check_needs_download():
            logger.info("K线缓存不足，开始后台下载历史数据（约10-20分钟）")
            logger.info("下载期间系统可正常使用，进度见 /api/data-status")
            _download_watchlist()
        else:
            logger.info("K线缓存充足，执行增量更新")
            _daily_incremental_update()

    t = threading.Thread(target=_run, daemon=True, name="data-init")
    t.start()
    logger.info("后台数据初始化已启动")
