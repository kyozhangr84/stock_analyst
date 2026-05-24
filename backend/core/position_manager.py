"""仓位管理 — SQLite持久化，硬约束禁止全仓。"""
import datetime
from backend.core.config import (
    TOTAL_CAPITAL, MAX_POSITION_RATIO, MAX_SINGLE_STOCK_RATIO,
    MAX_STOCK_COUNT, STOP_LOSS_RATIO,
)
from backend.core.database import SessionLocal, Position, CashRecord


# ─── 内部读写 ────────────────────────────────────────────────

def _get_cash() -> tuple[float, float]:
    """返回 (cash, total_capital)。"""
    db = SessionLocal()
    try:
        rec = db.query(CashRecord).order_by(CashRecord.updated_at.desc()).first()
        if rec:
            return rec.cash, rec.total_capital
        return TOTAL_CAPITAL, TOTAL_CAPITAL
    finally:
        db.close()


def _set_cash(cash: float, total_capital: float):
    db = SessionLocal()
    try:
        rec = db.query(CashRecord).first()
        if rec:
            rec.cash = cash
            rec.total_capital = total_capital
        else:
            db.add(CashRecord(cash=cash, total_capital=total_capital))
        db.commit()
    finally:
        db.close()


def _get_holdings() -> dict:
    db = SessionLocal()
    try:
        rows = db.query(Position).all()
        return {r.symbol: {"name": r.name, "shares": r.shares,
                           "cost": r.cost, "buy_date": r.buy_date} for r in rows}
    finally:
        db.close()


# ─── 公共接口 ────────────────────────────────────────────────

def get_portfolio() -> dict:
    holdings = _get_holdings()
    cash, total_capital = _get_cash()
    total_cost = sum(h["cost"] * h["shares"] for h in holdings.values())
    position_ratio = total_cost / total_capital if total_capital > 0 else 0
    return {
        "holdings": holdings,
        "cash": round(cash, 2),
        "total_capital": total_capital,
        "total_cost": round(total_cost, 2),
        "position_ratio": round(position_ratio, 4),
        "stock_count": len(holdings),
    }


def check_can_buy(symbol: str, amount: float) -> dict:
    portfolio = get_portfolio()
    total_capital = portfolio["total_capital"]
    current_ratio = portfolio["position_ratio"]
    stock_count = portfolio["stock_count"]
    cash = portfolio["cash"]

    if current_ratio >= MAX_POSITION_RATIO:
        return {"can_buy": False,
                "reason": f"总仓位{current_ratio*100:.0f}%已达上限{MAX_POSITION_RATIO*100:.0f}%，禁止加仓",
                "max_amount": 0}

    if stock_count >= MAX_STOCK_COUNT and symbol not in portfolio["holdings"]:
        return {"can_buy": False,
                "reason": f"持股数量{stock_count}只已达上限{MAX_STOCK_COUNT}只",
                "max_amount": 0}

    max_single = total_capital * MAX_SINGLE_STOCK_RATIO
    existing = portfolio["holdings"].get(symbol, {})
    existing_val = existing.get("cost", 0) * existing.get("shares", 0)
    remaining_single = max_single - existing_val
    remaining_total = total_capital * MAX_POSITION_RATIO - portfolio["total_cost"]
    max_amount = max(0, min(remaining_single, remaining_total, cash))

    if amount > max_amount:
        return {"can_buy": False,
                "reason": f"买入金额{amount:.0f}超过允许上限{max_amount:.0f}（单股15%/总仓50%限制）",
                "max_amount": max_amount}

    return {"can_buy": True,
            "reason": f"仓位检查通过，当前仓位{current_ratio*100:.0f}%，买入后约{(portfolio['total_cost']+amount)/total_capital*100:.0f}%",
            "max_amount": max_amount}


def add_position(symbol: str, name: str, shares: int, cost_price: float):
    db = SessionLocal()
    try:
        amount = shares * cost_price
        existing = db.query(Position).filter_by(symbol=symbol).first()
        if existing:
            total_shares = existing.shares + shares
            existing.cost = round((existing.cost * existing.shares + amount) / total_shares, 4)
            existing.shares = total_shares
        else:
            db.add(Position(symbol=symbol, name=name, shares=shares,
                            cost=cost_price, buy_date=str(datetime.date.today())))
        cash, total_capital = _get_cash()
        _set_cash(cash - amount, total_capital)
        db.commit()
    finally:
        db.close()


def remove_position(symbol: str, shares: int, sell_price: float) -> bool:
    db = SessionLocal()
    try:
        pos = db.query(Position).filter_by(symbol=symbol).first()
        if not pos:
            return False
        amount = shares * sell_price
        if shares >= pos.shares:
            db.delete(pos)
        else:
            pos.shares -= shares
        cash, total_capital = _get_cash()
        _set_cash(cash + amount, total_capital)
        db.commit()
        return True
    finally:
        db.close()


def get_portfolio_with_pnl() -> dict:
    portfolio = get_portfolio()
    holdings = portfolio.get("holdings", {})
    if not holdings:
        return {**portfolio, "total_pnl": 0, "total_pnl_pct": 0, "market_value": 0}

    try:
        from backend.data.market_data import get_realtime_quote
        quotes = get_realtime_quote(list(holdings.keys()))
        price_map = {str(r["代码"]): float(r["最新价"] or 0)
                     for _, r in quotes.iterrows() if float(r.get("最新价") or 0) > 0}
    except Exception:
        price_map = {}

    enriched = {}
    total_cost = total_market_value = total_pnl = 0

    for code, h in holdings.items():
        cost, shares = h["cost"], h["shares"]
        current = price_map.get(code, cost)
        pos_cost = cost * shares
        mkt_val = current * shares
        pnl = mkt_val - pos_cost
        pnl_pct = (current - cost) / cost * 100 if cost > 0 else 0
        stop_price = cost * (1 - STOP_LOSS_RATIO)

        enriched[code] = {**h,
            "current_price": round(current, 3),
            "market_value": round(mkt_val, 2),
            "pnl": round(pnl, 2),
            "pnl_pct": round(pnl_pct, 2),
            "stop_loss_price": round(stop_price, 3),
            "stop_triggered": current <= stop_price,
        }
        total_cost += pos_cost
        total_market_value += mkt_val
        total_pnl += pnl

    total_pnl_pct = total_pnl / total_cost * 100 if total_cost > 0 else 0
    total_capital = portfolio["total_capital"]

    return {**portfolio,
        "holdings": enriched,
        "total_cost": round(total_cost, 2),
        "market_value": round(total_market_value, 2),
        "total_pnl": round(total_pnl, 2),
        "total_pnl_pct": round(total_pnl_pct, 2),
        "position_ratio": round(total_cost / total_capital, 4) if total_capital else 0,
    }


def check_stop_loss(symbol: str, current_price: float) -> dict:
    holdings = _get_holdings()
    holding = holdings.get(symbol)
    if not holding:
        return {"triggered": False}
    loss_ratio = (current_price - holding["cost"]) / holding["cost"]
    triggered = loss_ratio <= -STOP_LOSS_RATIO
    return {
        "triggered": triggered,
        "loss_ratio": round(loss_ratio, 4),
        "cost": holding["cost"],
        "current": current_price,
        "message": (f"亏损{abs(loss_ratio)*100:.1f}%，触发止损预警！建议立即处理"
                    if triggered else f"当前亏损{abs(loss_ratio)*100:.1f}%，未触发止损"),
    }
