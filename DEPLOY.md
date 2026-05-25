# 部署指南

## 代码托管（GitHub/Gitee）

### 首次推送到远程仓库

```bash
# 1. 在 GitHub/Gitee 新建仓库（私有）
#    推荐：https://gitee.com → 新建仓库 → 私有

# 2. 添加远程源
cd /Users/zhangrui/Documents/Project/__test/stock_analyst
git remote add origin https://gitee.com/<你的用户名>/stock_analyst.git
# 或 GitHub:
# git remote add origin https://github.com/<你的用户名>/stock_analyst.git

# 3. 推送
git push -u origin main
```

### 日常工作流

```bash
# 开发 → 提交 → 推送
git add -A
git commit -m "feat: 描述改动"
git push

# 在另一台电脑同步
git pull
```

---

## 多台电脑部署

### 方案A：Python直接运行（推荐开发/个人使用）

```bash
# 每台电脑首次：
git clone https://gitee.com/<你的用户名>/stock_analyst.git
cd stock_analyst
bash install.sh      # 自动安装依赖
cp .env.example .env # 填入 ANTHROPIC_API_KEY 和 TOTAL_CAPITAL

# 启动服务：
bash run.sh
# 访问 http://localhost:8888
```

### 方案B：Docker（推荐多机/稳定运行）

```bash
# 任意有Docker的电脑：
git clone <仓库地址>
cd stock_analyst
cp .env.example .env   # 填配置

docker compose up -d   # 后台启动
docker compose logs -f # 查看日志
docker compose down    # 停止
```

---

## 数据目录持久化

**重要**：以下目录包含你的个人数据，不应提交到git：

```
data/cache/stock_analyst.db   ← 持仓 + 推荐历史
data/cache/klines.db          ← K线历史缓存（较大，约100MB）
data/cache/api_cache.db       ← API缓存
.env                          ← 密钥和配置
```

### 多机数据同步策略

**持仓数据**（`stock_analyst.db`）—— 需要同步：
```bash
# 选项1: iCloud Drive（Mac用户最简单）
mv data ~/Library/Mobile\ Documents/com~apple~CloudDocs/stock_analyst_data
ln -s ~/Library/Mobile\ Documents/com~apple~CloudDocs/stock_analyst_data data

# 选项2: Syncthing（推荐，P2P，无云服务器）
# 安装：brew install syncthing
# 只同步 data/cache/stock_analyst.db 和 .env

# 选项3: 服务器模式（最简单）
# 一台电脑固定跑服务，其他电脑浏览器访问 http://服务器IP:8888
```

**K线数据**（`klines.db`）—— 无需同步：
- 每台电脑独立运行，首次启动自动下载（约15分钟）
- baostock 免费，无限制

---

## 服务器/NAS部署（局域网多设备访问）

```bash
# 在服务器/NAS上：
git clone <仓库地址>
cd stock_analyst

# 修改 .env：
HOST=0.0.0.0   # 监听所有网卡
PORT=8888

bash run.sh   # 或 docker compose up -d

# 其他设备访问：
# http://192.168.x.x:8888   （替换为服务器IP）
```

### 开机自启（Linux/Mac）

```bash
# Mac: 创建 launchd 服务
cat > ~/Library/LaunchAgents/com.stock.analyst.plist << 'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.stock.analyst</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>/Users/zhangrui/Documents/Project/__test/stock_analyst/run.sh</string>
  </array>
  <key>WorkingDirectory</key>
  <string>/Users/zhangrui/Documents/Project/__test/stock_analyst</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>/tmp/stock_analyst.log</string>
  <key>StandardErrorPath</key><string>/tmp/stock_analyst_err.log</string>
</dict>
</plist>
EOF
launchctl load ~/Library/LaunchAgents/com.stock.analyst.plist
```

---

## 数据更新频率说明

| 数据类型 | 更新频率 | 说明 |
|---------|---------|------|
| K线历史 | 每交易日15:15自动增量 | 由APScheduler触发 |
| 板块报告 | 每交易日15:15清缓存 | 下次访问时重新生成 |
| 实时价格 | 开市时30秒/休市时1小时 | 前端轮询市场状态API |
| 涨停板 | 收盘后一次 | 15:10任务 |
| 推荐扫描 | 手动触发或每日15:10 | 缓存2小时 |

**注意**：周末/节假日显示上一个交易日收盘价，这是正确行为（A股无盘外交易）。
系统会在价格旁显示"XXXX-XX-XX收盘价"以明确数据时效。

---

## 版本管理规范

```
主分支: main
功能开发: feat/xxx
bug修复: fix/xxx
```

提交信息格式：
```
feat: 添加走势预测功能
fix: 修复涨停板名称显示问题
perf: 优化首页加载速度
docs: 更新部署文档
```

当前版本：`v0.3.1`
