"""Phase 0验证脚本 — 验证数据源和缠论引擎。"""
import sys

def test_akshare():
    print("测试 AkShare 数据源...")
    import akshare as ak
    # 获取000001 (平安银行) 最近20天日线
    df = ak.stock_zh_a_hist(symbol="000001", period="daily", adjust="qfq")
    df = df.tail(20)
    print(f"  ✓ 获取000001日线数据 {len(df)}条，最新收盘价: {df['收盘'].iloc[-1]}")
    return df


def test_sector_data():
    print("测试板块数据...")
    import akshare as ak
    df = ak.stock_board_industry_name_em()
    print(f"  ✓ 获取行业板块 {len(df)} 个")


def test_limit_up():
    print("测试涨停板数据...")
    import akshare as ak
    import datetime
    today = datetime.date.today().strftime("%Y%m%d")
    try:
        df = ak.stock_zt_pool_em(date=today)
        print(f"  ✓ 今日涨停板 {len(df)} 只")
    except Exception as e:
        print(f"  ⚠ 涨停板数据: {e}（非交易时间可能为空）")


def test_czsc():
    print("测试 czsc 缠论引擎...")
    import czsc
    print(f"  ✓ czsc {czsc.__version__} 已安装")
    from czsc import RawBar, Freq, CZSC
    import pandas as pd, numpy as np
    np.random.seed(1)
    dates = pd.date_range("2024-01-02", periods=60, freq="B")
    prices = 10 + np.cumsum(np.random.randn(60) * 0.3)
    bars = [RawBar(symbol="T", id=i, freq=Freq.D, dt=dates[i],
                   open=float(prices[i]*0.99), high=float(prices[i]*1.01),
                   low=float(prices[i]*0.985), close=float(prices[i]),
                   vol=float(2e6), amount=float(prices[i]*2e6)) for i in range(60)]
    c = CZSC(bars)
    bi_count = len(c.bi_list)
    print(f"  ✓ 60根K线生成{bi_count}笔，缠论引擎正常")
    if bi_count > 0:
        bi = c.bi_list[-1]
        print(f"  ✓ 最新笔方向: {bi.direction.value}，力度: {bi.power:.2f}")


def test_news():
    print("测试消息面数据（财联社电报）...")
    import akshare as ak
    try:
        df = ak.stock_info_global_cls(symbol="全部")
        first = df.iloc[0].to_dict() if len(df) else {}
        content = next((str(v) for k, v in first.items() if "content" in k.lower() or "内容" in k), "")
        print(f"  ✓ 财联社电报 {len(df)} 条，首条摘要: {content[:40]}...")
    except Exception as e:
        print(f"  ⚠ 财联社电报: {e}")


if __name__ == "__main__":
    print("=" * 50)
    print("Phase 0 环境验证")
    print("=" * 50)
    errors = []
    for fn in [test_akshare, test_sector_data, test_limit_up, test_czsc, test_news]:
        try:
            fn()
        except Exception as e:
            errors.append(f"{fn.__name__}: {e}")
            print(f"  ✗ 失败: {e}")

    print("=" * 50)
    if errors:
        print(f"⚠ {len(errors)} 项测试失败，请检查安装")
        sys.exit(1)
    else:
        print("✅ 所有验证通过，环境就绪！")
