"""
批量预下载A股历史K线 — 首次运行时执行，后续增量更新。

用法：
  python scripts/download_history.py                    # 下载沪深300成分股
  python scripts/download_history.py --watchlist        # 只下载自定义关注列表
  python scripts/download_history.py --symbol 000001    # 下载单只股票
  python scripts/download_history.py --years 5          # 指定年数（默认3年）

下载完后，get_klines() 自动从本地SQLite读取，无需再访问外部接口。
"""
import sys
import time
import logging
import argparse
from pathlib import Path

# 切换到项目根目录
sys.path.insert(0, str(Path(__file__).parent.parent))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


# ─── 关注列表（可自行编辑）────────────────────────────────────
WATCHLIST = [
    # 格式: (代码, 名称)
    ("000001", "平安银行"),
    ("000002", "万科A"),
    ("600000", "浦发银行"),
    ("600036", "招商银行"),
    ("600519", "贵州茅台"),
    ("000858", "五粮液"),
    ("002594", "比亚迪"),
    ("300750", "宁德时代"),
    ("601318", "中国平安"),
    ("600900", "长江电力"),
]


def get_hs300_stocks() -> list[tuple]:
    """获取沪深300成分股列表。"""
    try:
        import akshare as ak
        df = ak.index_stock_cons(symbol="000300")
        return [(str(row["品种代码"]), str(row["品种名称"]))
                for _, row in df.iterrows()]
    except Exception as e:
        logger.warning(f"获取沪深300失败: {e}，使用关注列表")
        return WATCHLIST


def download_stocks(stocks: list[tuple], years: int = 3, workers: int = 3):
    """批量下载，有进度显示。"""
    from backend.data.kline_cache import (
        download_history_baostock, get_latest_date, cache_size
    )

    total = len(stocks)
    logger.info(f"开始下载 {total} 只股票，{years}年历史数据")
    logger.info(f"预计耗时约 {total * 2 // 60 + 1} 分钟（每只约2秒）")

    success = failed = skipped = 0
    errors = []

    for i, (code, name) in enumerate(stocks, 1):
        # 检查是否已有充足缓存
        latest = get_latest_date(code, "daily")
        if latest:
            import datetime
            latest_dt = datetime.date.fromisoformat(latest)
            if (datetime.date.today() - latest_dt).days <= 3:
                skipped += 1
                if i % 20 == 0:
                    logger.info(f"进度: {i}/{total} (跳过{skipped} 成功{success} 失败{failed})")
                continue

        try:
            # 下载日线
            n_daily = download_history_baostock(code, years=years, period="daily")
            # 下载周线
            n_weekly = download_history_baostock(code, years=years, period="weekly")
            success += 1
            logger.info(f"[{i}/{total}] {name}({code}) ✓ 日线{n_daily}条 周线{n_weekly}条")
        except Exception as e:
            failed += 1
            errors.append(f"{code} {name}: {e}")
            logger.warning(f"[{i}/{total}] {name}({code}) ✗ {e}")

        # 避免baostock限流
        time.sleep(0.5)

        if i % 10 == 0:
            stats = cache_size()
            logger.info(f"进度: {i}/{total} | 缓存: {stats['symbols_cached']}只 {stats['total_bars']:,}条")

    logger.info(f"\n=== 完成 ===")
    logger.info(f"成功: {success}  失败: {failed}  跳过(已有缓存): {skipped}")
    if errors:
        logger.warning(f"失败明细:\n" + "\n".join(errors[:10]))

    stats = cache_size()
    logger.info(f"缓存总量: {stats['symbols_cached']}只股票, {stats['total_bars']:,}条K线")


def main():
    parser = argparse.ArgumentParser(description="批量下载A股历史K线到本地缓存")
    parser.add_argument("--symbol", help="单只股票代码")
    parser.add_argument("--watchlist", action="store_true", help="只下载关注列表")
    parser.add_argument("--hs300", action="store_true", help="下载沪深300全部成分股")
    parser.add_argument("--years", type=int, default=3, help="历史年数(默认3)")
    args = parser.parse_args()

    if args.symbol:
        stocks = [(args.symbol, args.symbol)]
    elif args.watchlist:
        stocks = WATCHLIST
    elif args.hs300:
        stocks = get_hs300_stocks()
    else:
        # 默认：关注列表
        stocks = WATCHLIST
        logger.info("使用默认关注列表，可用 --hs300 下载沪深300全量")

    download_stocks(stocks, years=args.years)


if __name__ == "__main__":
    main()
