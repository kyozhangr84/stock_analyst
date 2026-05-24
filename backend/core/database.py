"""SQLite数据库层 — 替换positions.json和recommendation_history.json。"""
from sqlalchemy import (
    create_engine, Column, String, Integer, Float,
    Boolean, DateTime, Text, Index
)
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.sql import func
from pathlib import Path
from backend.core.config import CACHE_DIR

DB_PATH = CACHE_DIR / "stock_analyst.db"
engine = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
Base = declarative_base()


class Position(Base):
    __tablename__ = "positions"
    symbol   = Column(String(10), primary_key=True)
    name     = Column(String(20))
    shares   = Column(Integer, default=0)
    cost     = Column(Float, default=0.0)
    buy_date = Column(String(10))
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class CashRecord(Base):
    __tablename__ = "cash_record"
    id           = Column(Integer, primary_key=True, autoincrement=True)
    cash         = Column(Float)
    total_capital = Column(Float)
    updated_at   = Column(DateTime, server_default=func.now())


class RecommendationRecord(Base):
    __tablename__ = "recommendations"
    id                    = Column(String(30), primary_key=True)  # YYYY-MM-DD_symbol
    date                  = Column(String(10), index=True)
    scan_time             = Column(String(25))
    symbol                = Column(String(10))
    name                  = Column(String(20))
    signal                = Column(String(30))
    score                 = Column(Float)
    entry_price           = Column(Float, nullable=True)
    stop_loss             = Column(Float, nullable=True)
    target_price          = Column(Float, nullable=True)
    current_price_at_rec  = Column(Float, nullable=True)
    result                = Column(String(10), nullable=True)
    exit_price            = Column(Float, nullable=True)
    exit_date             = Column(String(10), nullable=True)
    pnl_pct               = Column(Float, nullable=True)


class BacktestResult(Base):
    __tablename__ = "backtest_results"
    id           = Column(Integer, primary_key=True, autoincrement=True)
    run_date     = Column(String(10))
    symbol       = Column(String(10))
    name         = Column(String(20))
    period       = Column(String(20))   # e.g. "2024-01-01~2025-01-01"
    total_trades = Column(Integer)
    win_count    = Column(Integer)
    win_rate     = Column(Float)
    avg_pnl      = Column(Float)
    max_drawdown = Column(Float)
    total_return = Column(Float)
    details      = Column(Text)          # JSON详情


Index("idx_rec_date", RecommendationRecord.date)
Index("idx_rec_symbol", RecommendationRecord.symbol)


def init_db():
    """建表（若不存在）并从JSON迁移旧数据。"""
    Base.metadata.create_all(engine)
    _migrate_from_json()


def _migrate_from_json():
    """一次性从旧JSON文件迁移数据。"""
    import json
    from datetime import datetime

    db = SessionLocal()
    try:
        # 迁移持仓
        pos_json = CACHE_DIR / "positions.json"
        if pos_json.exists() and db.query(Position).count() == 0:
            data = json.loads(pos_json.read_text())
            for sym, h in data.get("holdings", {}).items():
                db.merge(Position(
                    symbol=sym, name=h.get("name", sym),
                    shares=h.get("shares", 0), cost=h.get("cost", 0),
                    buy_date=h.get("buy_date"),
                ))
            cash = data.get("cash", 0)
            total = data.get("total_capital", 0)
            if cash or total:
                db.add(CashRecord(cash=cash, total_capital=total))

        # 迁移推荐历史
        hist_json = CACHE_DIR / "recommendation_history.json"
        if hist_json.exists() and db.query(RecommendationRecord).count() == 0:
            records = json.loads(hist_json.read_text())
            for r in records:
                db.merge(RecommendationRecord(**{
                    k: v for k, v in r.items()
                    if k in RecommendationRecord.__table__.columns.keys()
                }))
        db.commit()
    except Exception as e:
        db.rollback()
    finally:
        db.close()
