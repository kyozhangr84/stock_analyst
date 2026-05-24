"""推荐历史追踪 — SQLite持久化。"""
import datetime
from backend.core.database import SessionLocal, RecommendationRecord


def save_recommendations(recommendations: list[dict]):
    if not recommendations:
        return
    db = SessionLocal()
    try:
        today = str(datetime.date.today())
        scan_time = datetime.datetime.now().isoformat()
        for r in recommendations:
            rec_id = f"{today}_{r['symbol']}"
            if db.query(RecommendationRecord).filter_by(id=rec_id).first():
                continue
            db.add(RecommendationRecord(
                id=rec_id, date=today, scan_time=scan_time,
                symbol=r["symbol"], name=r["name"],
                signal=r.get("combined_signal", ""),
                score=r.get("score", 0),
                entry_price=r.get("entry_price"),
                stop_loss=r.get("stop_loss"),
                target_price=r.get("target_price"),
                current_price_at_rec=r.get("current_price"),
            ))
        db.commit()
    finally:
        db.close()


def update_result(symbol: str, date: str, exit_price: float, result: str):
    db = SessionLocal()
    try:
        rec = db.query(RecommendationRecord).filter_by(id=f"{date}_{symbol}").first()
        if rec and rec.result is None:
            rec.exit_price = exit_price
            rec.exit_date = str(datetime.date.today())
            rec.result = result
            if rec.entry_price and exit_price:
                rec.pnl_pct = round((exit_price - rec.entry_price) / rec.entry_price * 100, 2)
            db.commit()
    finally:
        db.close()


def get_stats() -> dict:
    db = SessionLocal()
    try:
        all_recs = db.query(RecommendationRecord).order_by(RecommendationRecord.date.desc()).all()
        total = len(all_recs)
        finished = [r for r in all_recs if r.result not in (None, "持有中", "未触发")]
        wins = [r for r in finished if r.result == "成功"]
        pnls = [r.pnl_pct for r in finished if r.pnl_pct is not None]
        recent = all_recs[:20]

        return {
            "total": total,
            "finished": len(finished),
            "win_count": len(wins),
            "loss_count": len(finished) - len(wins),
            "win_rate": round(len(wins) / len(finished) * 100, 1) if finished else None,
            "avg_pnl": round(sum(pnls) / len(pnls), 2) if pnls else None,
            "recent": [_row_to_dict(r) for r in recent],
        }
    finally:
        db.close()


def get_pending_recommendations() -> list[dict]:
    db = SessionLocal()
    try:
        rows = db.query(RecommendationRecord).filter(
            RecommendationRecord.result.is_(None)
        ).order_by(RecommendationRecord.date.desc()).all()
        return [_row_to_dict(r) for r in rows]
    finally:
        db.close()


def _row_to_dict(r: RecommendationRecord) -> dict:
    return {
        "id": r.id, "date": r.date, "scan_time": r.scan_time,
        "symbol": r.symbol, "name": r.name, "signal": r.signal,
        "score": r.score, "entry_price": r.entry_price,
        "stop_loss": r.stop_loss, "target_price": r.target_price,
        "current_price_at_rec": r.current_price_at_rec,
        "result": r.result, "exit_price": r.exit_price,
        "exit_date": r.exit_date, "pnl_pct": r.pnl_pct,
    }
