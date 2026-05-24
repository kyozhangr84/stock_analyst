"""
服务端TTL缓存 — 内存+SQLite双层。

内存层：热数据，进程内毫秒级读取（TTL短）
SQLite层：跨重启持久化，盘中缓存（TTL长）

TTL设计：
  板块涨跌    60分钟（盘中变化慢）
  涨停板      30分钟
  个股分析    15分钟
  推荐扫描    120分钟（计算最重）
  板块快览    60分钟
"""
import json
import time
import threading
import datetime
from pathlib import Path
from sqlalchemy import Column, String, Text, Float, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker
from backend.core.config import CACHE_DIR

# ─── SQLite持久化层 ───────────────────────────────────────────
_CACHE_DB = CACHE_DIR / "api_cache.db"
_engine = create_engine(f"sqlite:///{_CACHE_DB}", connect_args={"check_same_thread": False})
_Session = sessionmaker(bind=_engine)
_Base = declarative_base()


class CacheEntry(_Base):
    __tablename__ = "api_cache"
    key       = Column(String(128), primary_key=True)
    value     = Column(Text)
    expire_at = Column(Float)   # unix timestamp


_Base.metadata.create_all(_engine)

# ─── 内存层 ───────────────────────────────────────────────────
_mem: dict[str, tuple[float, any]] = {}   # key → (expire_at, value)
_lock = threading.Lock()

# ─── TTL常量（秒） ────────────────────────────────────────────
TTL_SECTOR_RANK    = 3600   # 板块涨跌
TTL_LIMIT_UP       = 1800   # 涨停板
TTL_STOCK_ANALYSIS = 900    # 个股分析
TTL_RECOMMEND      = 7200   # 推荐扫描（计算最重）
TTL_HOT_SECTORS    = 3600   # 板块快览
TTL_SECTOR_REPORT  = 3600   # 每日报告


def get(key: str) -> any:
    """读缓存。返回None表示未命中或已过期。"""
    now = time.time()

    # 内存层优先
    with _lock:
        if key in _mem:
            expire_at, val = _mem[key]
            if now < expire_at:
                return val
            del _mem[key]

    # SQLite层
    db = _Session()
    try:
        row = db.query(CacheEntry).filter_by(key=key).first()
        if row and now < row.expire_at:
            val = json.loads(row.value)
            # 回填内存层
            with _lock:
                _mem[key] = (row.expire_at, val)
            return val
        if row:
            db.delete(row)
            db.commit()
    finally:
        db.close()
    return None


def set(key: str, value: any, ttl: int):
    """写缓存。同时写内存和SQLite。"""
    expire_at = time.time() + ttl
    serialized = json.dumps(value, ensure_ascii=False, default=str)

    with _lock:
        _mem[key] = (expire_at, value)

    db = _Session()
    try:
        row = db.query(CacheEntry).filter_by(key=key).first()
        if row:
            row.value = serialized
            row.expire_at = expire_at
        else:
            db.add(CacheEntry(key=key, value=serialized, expire_at=expire_at))
        db.commit()
    finally:
        db.close()


def invalidate(key: str):
    """强制失效某个key。"""
    with _lock:
        _mem.pop(key, None)
    db = _Session()
    try:
        db.query(CacheEntry).filter_by(key=key).delete()
        db.commit()
    finally:
        db.close()


def invalidate_prefix(prefix: str):
    """失效所有以prefix开头的key。"""
    with _lock:
        keys = [k for k in _mem if k.startswith(prefix)]
        for k in keys:
            del _mem[k]
    db = _Session()
    try:
        from sqlalchemy import like
        db.query(CacheEntry).filter(CacheEntry.key.like(f"{prefix}%")).delete()
        db.commit()
    finally:
        db.close()


def cache_stats() -> dict:
    """缓存统计。"""
    now = time.time()
    with _lock:
        live_mem = sum(1 for _, (exp, _) in _mem.items() if now < exp)
    db = _Session()
    try:
        live_db = db.query(CacheEntry).filter(CacheEntry.expire_at > now).count()
        total_db = db.query(CacheEntry).count()
    finally:
        db.close()
    return {"memory_live": live_mem, "db_live": live_db, "db_total": total_db}


def cached(key_fn, ttl: int):
    """
    装饰器：自动缓存函数结果。
    key_fn: lambda *args, **kwargs: str  — 生成缓存key
    """
    def decorator(fn):
        def wrapper(*args, **kwargs):
            key = key_fn(*args, **kwargs)
            hit = get(key)
            if hit is not None:
                return hit
            result = fn(*args, **kwargs)
            if result is not None:
                set(key, result, ttl)
            return result
        wrapper.__wrapped__ = fn
        return wrapper
    return decorator
