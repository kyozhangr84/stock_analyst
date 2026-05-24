"""Phase 1 模块1: 每日板块涨跌前10报告."""
import datetime
from backend.data.market_data import get_sector_rank
from backend.analysis.ai_analyzer import summarize_daily_sectors


def generate_sector_report() -> dict:
    """
    生成当日板块涨跌报告。
    每个工作日9:15前或收盘后运行。
    """
    sector_data = get_sector_rank(top_n=10)
    ai_summary = summarize_daily_sectors(sector_data)

    return {
        "date": sector_data["date"],
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "top_gain": sector_data["top_gain"],
        "top_loss": sector_data["top_loss"],
        "ai_summary": ai_summary,
    }
