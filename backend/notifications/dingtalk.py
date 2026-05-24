"""钉钉Webhook通知（可选）。"""
import httpx
from backend.core.config import DINGTALK_WEBHOOK


def send_text(message: str, title: str = "股票分析提醒"):
    if not DINGTALK_WEBHOOK:
        return False
    try:
        payload = {
            "msgtype": "markdown",
            "markdown": {"title": title, "text": f"## {title}\n\n{message}"}
        }
        resp = httpx.post(DINGTALK_WEBHOOK, json=payload, timeout=5)
        return resp.status_code == 200
    except Exception:
        return False


def send_stop_loss_alert(symbol: str, name: str, loss_ratio: float, current_price: float, cost: float):
    msg = f"**⚠️ 止损预警**\n\n- 股票：{symbol} {name}\n- 成本价：¥{cost:.2f}\n- 当前价：¥{current_price:.2f}\n- 亏损：**{abs(loss_ratio)*100:.1f}%**\n\n**建议立即检查是否止损！**"
    return send_text(msg, "止损预警")


def send_daily_report_ready():
    msg = "今日板块涨跌报告已生成，请访问系统查看。"
    return send_text(msg, "每日报告")
