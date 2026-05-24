"""
股票名称缓存 — 全局symbol→name映射，解决"只展示ID"问题。

数据来源（优先级）：
  1. 关注列表DB（watchlist）
  2. 持仓DB（positions）
  3. 本地names缓存DB（stock_names表）
  4. baostock行业分类（含全市场名称）
  5. AkShare实时接口（慢，最后兜底）
"""
import logging
from sqlalchemy import Column, String, DateTime
from sqlalchemy.sql import func
from backend.core.database import Base, engine, SessionLocal

logger = logging.getLogger(__name__)


class StockName(Base):
    __tablename__ = "stock_names"
    symbol     = Column(String(10), primary_key=True)
    name       = Column(String(30), nullable=False)
    market     = Column(String(5), default="A")
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


Base.metadata.create_all(engine)

# ─── 读取 ────────────────────────────────────────────────────

def get_stock_name(symbol: str) -> str:
    """
    获取股票名称。快速路径：DB缓存→关注列表→持仓。
    若均无，返回symbol本身并异步更新缓存。
    """
    symbol = str(symbol).strip()

    # 1. 本地缓存DB
    db = SessionLocal()
    try:
        row = db.query(StockName).filter_by(symbol=symbol).first()
        if row:
            return row.name

        # 2. 关注列表
        from backend.core.watchlist import WatchStock
        w = db.query(WatchStock).filter_by(symbol=symbol, active=True).first()
        if w:
            _write_cache(symbol, w.name, w.market, db)
            return w.name

        # 3. 持仓DB
        from backend.core.position_manager import _get_holdings
        holdings = _get_holdings()
        if symbol in holdings:
            name = holdings[symbol].get("name", symbol)
            _write_cache(symbol, name, "A", db)
            return name
    finally:
        db.close()

    # 4. 尝试从baostock缓存（如果有K线缓存顺带查名）
    name = _lookup_baostock(symbol)
    if name and name != symbol:
        save_name(symbol, name)
        return name

    # 5. AkShare兜底（会网络请求，有延迟）
    name = _lookup_akshare(symbol)
    if name and name != symbol:
        save_name(symbol, name)
    return name or symbol


def get_names_batch(symbols: list[str]) -> dict[str, str]:
    """批量获取名称，减少DB查询次数。"""
    if not symbols:
        return {}
    db = SessionLocal()
    try:
        rows = db.query(StockName).filter(StockName.symbol.in_(symbols)).all()
        result = {r.symbol: r.name for r in rows}

        # 未命中的从watchlist查
        missing = [s for s in symbols if s not in result]
        if missing:
            from backend.core.watchlist import WatchStock
            ws = db.query(WatchStock).filter(
                WatchStock.symbol.in_(missing), WatchStock.active == True).all()
            for w in ws:
                result[w.symbol] = w.name
                _write_cache(w.symbol, w.name, w.market, db)

        db.commit()
    finally:
        db.close()

    # 剩余未找到的用symbol本身
    for s in symbols:
        if s not in result:
            result[s] = s
    return result


def save_name(symbol: str, name: str, market: str = "A"):
    """外部调用：保存/更新名称。"""
    db = SessionLocal()
    try:
        _write_cache(symbol, name, market, db)
        db.commit()
    finally:
        db.close()


def save_names_batch(items: list[tuple]):
    """批量保存 [(symbol, name, market), ...]"""
    if not items:
        return
    db = SessionLocal()
    try:
        for symbol, name, market in items:
            _write_cache(symbol, name, market, db)
        db.commit()
    finally:
        db.close()


# ─── 内部 ────────────────────────────────────────────────────

def _write_cache(symbol: str, name: str, market: str, db):
    row = db.query(StockName).filter_by(symbol=symbol).first()
    if row:
        row.name = name
        row.market = market
    else:
        db.add(StockName(symbol=symbol, name=name, market=market))


def _lookup_baostock(symbol: str) -> str | None:
    """从baostock行业分类查名称（已有缓存数据时免网络）。"""
    try:
        import baostock as bs
        lg = bs.login()
        rs = bs.query_stock_basic(code=f"sh.{symbol}" if symbol.startswith("6") else f"sz.{symbol}")
        name = None
        while rs.error_code == "0" and rs.next():
            row = rs.get_row_data()
            if len(row) >= 2:
                name = row[1]
                break
        bs.logout()
        return name
    except Exception:
        return None


def _lookup_akshare(symbol: str) -> str | None:
    """AkShare查名称（最慢，仅兜底）。"""
    try:
        import akshare as ak
        # 港股
        if len(symbol) <= 5 and symbol.isdigit() and int(symbol) < 10000:
            try:
                df = ak.stock_hk_spot_em()
                row = df[df["代码"] == symbol]
                if not row.empty:
                    return str(row.iloc[0].get("名称", symbol))
            except Exception:
                pass
            return None

        # A股：从现有缓存数据取（比请求快）
        info = ak.stock_individual_info_em(symbol=symbol)
        for _, r in info.iterrows():
            if r["item"] == "股票简称":
                return str(r["value"])
    except Exception:
        pass
    return None


def bulk_import_from_limit_up():
    """从今日涨停板批量导入名称（启动时调用）。"""
    try:
        import datetime
        import akshare as ak
        df = ak.stock_zt_pool_em(date=datetime.date.today().strftime("%Y%m%d"))
        items = [(str(r.get("代码", "")), str(r.get("名称", "")), "A")
                 for _, r in df.iterrows()
                 if r.get("代码") and r.get("名称")]
        if items:
            save_names_batch(items)
            logger.info(f"从涨停板导入{len(items)}个股票名称")
    except Exception as e:
        logger.debug(f"涨停板名称导入失败: {e}")


def bulk_import_all_from_baostock():
    """
    从baostock一次性导入全市场A股名称（约5500只）。
    冷启动后在后台运行一次，之后DB查询直接返回名称。
    """
    db = SessionLocal()
    try:
        existing_count = db.query(StockName).count()
    finally:
        db.close()

    if existing_count >= 1000:
        logger.debug("名称缓存已充足，跳过全量导入")
        return

    try:
        import baostock as bs
        lg = bs.login()
        rs = bs.query_stock_industry()
        items = []
        while rs.error_code == "0" and rs.next():
            row = rs.get_row_data()
            if len(row) >= 3 and row[1] and row[2]:
                # row: [updateDate, code, code_name, industry, classification]
                code = row[1].split(".")[-1]  # sh.600001 → 600001
                name = row[2]
                items.append((code, name, "A"))
        bs.logout()

        if items:
            save_names_batch(items)
            logger.info(f"baostock全量导入 {len(items)} 个股票名称")
    except Exception as e:
        logger.warning(f"baostock全量名称导入失败: {e}")


def bulk_import_from_watchlist():
    """从关注列表批量导入名称。"""
    try:
        from backend.core.watchlist import get_watchlist
        items = [(w["symbol"], w["name"], w["market"]) for w in get_watchlist()]
        save_names_batch(items)
    except Exception:
        pass
