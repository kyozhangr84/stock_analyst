"""消息面数据抓取 — 三层数据源."""
import datetime
import pandas as pd
import akshare as ak


def get_cls_telegraph(count: int = 50) -> list[dict]:
    """财联社电报（最新实时消息）。AkShare 1.18+ 用 stock_info_global_cls。"""
    try:
        df = ak.stock_info_global_cls(symbol="全部")
        records = df.head(count).to_dict("records")
        # 字段名因版本而异，兼容处理
        result = []
        for r in records:
            content = r.get("content", r.get("内容", r.get("摘要", str(r))))
            time_ = r.get("time", r.get("发布时间", r.get("时间", "")))
            result.append({"source": "财联社", "time": str(time_), "content": str(content)})
        return result
    except Exception:
        return []


def get_eastmoney_news(symbol: str = None, count: int = 30) -> list[dict]:
    """东方财富新闻，可指定股票代码。"""
    try:
        if symbol:
            df = ak.stock_news_em(symbol=symbol)
        else:
            df = ak.stock_hot_rank_em()
            return []
        df = df.head(count)
        return [{"source": "东方财富", "time": r.get("发布时间", ""), "title": r.get("新闻标题", ""), "url": r.get("新闻链接", "")} for r in df.to_dict("records")]
    except Exception:
        return []


def get_official_announcements(symbol: str, count: int = 10) -> list[dict]:
    """巨潮资讯官方公告。"""
    try:
        df = ak.stock_notice_report(symbol=symbol)
        return df.head(count).to_dict("records")
    except Exception:
        return []


def get_interactive_qa(symbol: str, count: int = 10) -> list[dict]:
    """互动易问答（投资者提问+公司回复）。"""
    try:
        df = ak.stock_irm_ans_szse(symbol=symbol)
        return df.head(count).to_dict("records")
    except Exception:
        return []


def get_sector_news(sector_name: str, count: int = 20) -> list[dict]:
    """板块相关新闻（东方财富板块新闻）。"""
    try:
        df = ak.stock_board_industry_info_em(symbol=sector_name)
        return df.head(count).to_dict("records")
    except Exception:
        return []


def get_all_news_for_stock(symbol: str) -> dict:
    """聚合单只股票所有消息面数据。"""
    return {
        "announcements": get_official_announcements(symbol),
        "em_news": get_eastmoney_news(symbol),
        "interactive_qa": get_interactive_qa(symbol),
    }
