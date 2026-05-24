"""我的关注列表 — 支持A股+港股，优先下载历史数据。"""
import datetime
from sqlalchemy import Column, String, DateTime, Boolean
from sqlalchemy.sql import func
from backend.core.database import Base, engine, SessionLocal

class WatchStock(Base):
    __tablename__ = "watchlist"
    symbol     = Column(String(10), primary_key=True)
    name       = Column(String(20), nullable=False)
    market     = Column(String(5), default="A")   # "A" / "HK"
    note       = Column(String(100), default="")
    added_at   = Column(DateTime, server_default=func.now())
    active     = Column(Boolean, default=True)

Base.metadata.create_all(engine)

# ─── 默认关注列表 ──────────────────────────────────────────
DEFAULT_WATCHLIST = [
    ("002594", "比亚迪",   "A"),
    ("300750", "宁德时代", "A"),
    ("300383", "光环新网", "A"),
    ("03690",  "美团-W",   "HK"),
]

def _seed_defaults():
    db = SessionLocal()
    try:
        if db.query(WatchStock).count() == 0:
            for sym, name, mkt in DEFAULT_WATCHLIST:
                db.add(WatchStock(symbol=sym, name=name, market=mkt))
            db.commit()
    finally:
        db.close()

_seed_defaults()  # 模块加载时写入默认值

# ─── CRUD ────────────────────────────────────────────────
def get_watchlist() -> list[dict]:
    db = SessionLocal()
    try:
        rows = db.query(WatchStock).filter_by(active=True).order_by(WatchStock.added_at).all()
        return [{"symbol": r.symbol, "name": r.name, "market": r.market,
                 "note": r.note, "added_at": str(r.added_at)} for r in rows]
    finally:
        db.close()

def add_to_watchlist(symbol: str, name: str, market: str = "A", note: str = "") -> bool:
    db = SessionLocal()
    try:
        row = db.query(WatchStock).filter_by(symbol=symbol).first()
        if row:
            row.active = True
            row.name = name
        else:
            db.add(WatchStock(symbol=symbol, name=name, market=market, note=note))
        db.commit()
        return True
    finally:
        db.close()

def remove_from_watchlist(symbol: str) -> bool:
    db = SessionLocal()
    try:
        row = db.query(WatchStock).filter_by(symbol=symbol).first()
        if row:
            row.active = False
            db.commit()
            return True
        return False
    finally:
        db.close()

def is_hk_stock(symbol: str) -> bool:
    db = SessionLocal()
    try:
        row = db.query(WatchStock).filter_by(symbol=symbol, market="HK").first()
        return row is not None
    finally:
        db.close()
