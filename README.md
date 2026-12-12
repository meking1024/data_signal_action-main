<div align="center">

# 📈 DSA · Data Signal Action

[![CI](https://github.com/meking1024/data_signal_action-main/actions/workflows/ci.yml/badge.svg)](https://github.com/meking1024/data_signal_action-main/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)

> 🤖 抓数据 → 算信号 → 给动作：基于 AI 大模型的 A股/港股/美股/日股/韩股/台股自选股分析系统
> 每日自动生成「决策仪表盘」，并用 T 日预测 / T+1 收盘做次日验证回测

[功能特性](#-功能特性) · [本地增强](#-相对上游的本地增强) · [快速开始](#-快速开始) · [文档](#-文档与说明)

</div>

## 🎯 这是什么

DSA 是一个本地运行的股票智能分析系统：抓取行情与新闻，让大模型输出买卖判断与风险点，再把结论推送到企业微信/飞书/Telegram/Discord/Slack/邮箱。

与只看预测不同，它还回答一个更实际的问题：**AI 上次的判断到底准不准**。每个交易日记录预测，次日用收盘价验证，回测页直接给出准确率。

> 本项目基于 [ZhuLinsen/daily_stock_analysis](https://github.com/ZhuLinsen/daily_stock_analysis) 二次开发，仓库内的本地增强见下文。

## ✨ 功能特性

| 能力 | 覆盖内容 |
|------|------|
| AI 决策报告 | 核心结论、评分、趋势、买卖点位、风险警报、催化因素、操作检查清单 |
| 多市场数据 | A股 / 港股 / 美股 / 日股 / 韩股 / 台股 / ETF，含行情、K 线、技术指标、新闻、公告、基本面 |
| Web 工作台 | 首页自选、手动分析、任务进度、历史报告、回测、持仓、决策信号、资金环境、选股、数据中心、Token 用量、设置 |
| 次日验证回测 | T 日预测 → T+1 收盘比对，输出命中率、误差与不足样本，可按日期/代码筛选 |
| Agent 策略问股 | 多轮追问，均线、缠论、波浪、趋势、热点、事件、成长、预期等内置策略 |
| 自动化推送 | 本地定时任务、FastAPI 服务、GitHub Actions、Docker，多渠道通知 |

### 技术栈与数据来源

| 类型 | 支持 |
|------|------|
| AI 模型 | OpenAI 兼容接口、Gemini、Claude、DeepSeek、通义千问、Ollama 本地模型、聚合网关（AIHubMix / Modelflare） |
| 行情数据 | 同花顺（DuckDB 离线日线 + REST）、TickPlus、Tushare、AkShare、Baostock、Pytdx、YFinance、Longbridge |
| 新闻搜索 | **SearXNG（本地自建，零成本）**、Tavily、Brave、Bocha、Anspire、SerpAPI、MiniMax |
| 存储 | SQLite（`data/stock_analysis.db`）+ 本地日志 |

免费源受上游限流与接口变动影响，长期定时或批量分析建议配置 token 型数据源。数据源优先级与 fallback 规则见 [完整指南](docs/full-guide.md)。

## 🔧 相对上游的本地增强

| 改动 | 说明 | CHANGELOG |
|------|------|-----------|
| 品牌统一为 DSA | 页面标题与 `home.pageTitle` 中英文统一为 `DSA` | ✅ |
| 自选股按建议筛选 | 首页列表按「买入 / 持有 / 观望 / 卖出 / 未分析」分类筛选，带数量与空态 | ✅ |
| 新闻准入收紧 | 剔除行情/报价/公告列表页；从 URL 还原发布日期；聚合渠道走财经媒体站点兜底 | ✅ |
| 零成本新闻链路 | 本地 Docker SearXNG（JSON 接口），不依赖付费搜索 Key | ✅ |
| 同花顺数据源 | DuckDB 离线日线（约 0.02–0.4 秒）+ 财务/涨停原因，失败自动回退 | ✅ |
| 每日强制回测 | macOS launchd，交易日 19:30 自动强制重算，非交易日跳过 | ✅ |
| macOS 启停脚本 | `scripts/start-web-macos.sh` / `stop-web-macos.sh`，含端口残留重试与健康轮询 | ✅ |

完整变更记录见 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

## 🚀 快速开始

```bash
# 1. 获取代码
git clone git@github.com:meking1024/data_signal_action-main.git
cd data_signal_action-main

# 2. 安装依赖（Python 3.10+）
pip install -r requirements.txt

# 3. 配置环境变量（至少填一个 AI Key 与一个通知渠道）
cp .env.example .env && vim .env

# 4. 启动 Web 工作台
python main.py --serve-only
# 访问 http://127.0.0.1:8000
```

macOS 上推荐用脚本启停（自动选 Python、健康检查、端口清理）：

```bash
./scripts/start-web-macos.sh
./scripts/stop-web-macos.sh
```

常用命令：

```bash
python main.py --dry-run                        # 只跑流程不调用模型
python main.py --stocks 600519,hk00700,AAPL     # 指定标的
python main.py --market-review                  # 大盘复盘
python main.py --backtest --backtest-force      # 强制回测
python main.py --serve                          # 服务 + 定时任务
```

### 零成本新闻渠道（SearXNG）

```bash
docker run -d --name searxng --restart unless-stopped -p 8080:8080 \
  -v "$PWD/docker/searxng/settings.yml:/etc/searxng/settings.yml:ro" \
  -e SEARXNG_SECRET="$(openssl rand -hex 32)" \
  searxng/searxng:latest

# .env 中加入
SEARXNG_BASE_URLS=http://127.0.0.1:8080
```

详见 [docker/searxng/README.md](docker/searxng/README.md)。该渠道不返回结构化发布时间，系统会从文章 URL 还原日期；无法判定日期的结果一律丢弃，因此部分小盘股会显示「无有效新闻」——这是刻意选择，不是故障。

### 每日自动回测（macOS）

```bash
./scripts/install-backtest-schedule-macos.sh     # 安装 19:30 交易日定时
./scripts/uninstall-backtest-schedule-macos.sh   # 卸载
```

## 🖥️ 主要入口

| 入口 | 说明 |
|------|------|
| `main.py` | 分析、回测、复盘、服务主入口 |
| `server.py` | FastAPI 服务 |
| `apps/dsa-web/` | Web 前端（React + Vite，构建到 `static/`） |
| `apps/dsa-desktop/` | Electron 桌面端 |
| `src/core/` | 主流程编排 |
| `src/services/` | 业务服务层 |
| `data_provider/` | 多数据源适配与 fallback |
| `api/` | API 路由 |
| `bot/` | 机器人接入 |
| `scripts/` | 启停、回测、构建脚本 |
| `tests/` | pytest 用例 |

## ⚙️ 常用配置

| 变量 | 说明 |
|------|------|
| `STOCK_LIST` | 自选股代码，如 `600519,hk00700,AAPL` |
| `OPENAI_API_KEY` / `OPENAI_BASE_URL` / `OPENAI_MODEL` | OpenAI 兼容模型接入 |
| `SEARXNG_BASE_URLS` | 本地新闻渠道地址 |
| `NEWS_MAX_AGE_DAYS` | 新闻时效窗口，默认 3 天 |
| `HITHINK_FINANCE_API_KEY` / `HITHINK_FINANCE_DB_PATH` | 同花顺数据源（可选） |
| `WEB_PORT` | Web 端口，默认 8000 |

完整变量、模型路由、通知模板与部署说明见 [完整配置指南](docs/full-guide.md) 与 [LLM 配置指南](docs/LLM_CONFIG_GUIDE.md)。

## 📚 文档与说明

- [完整配置与部署指南](docs/full-guide.md)
- [文档索引](docs/INDEX.md)
- [变更记录](docs/CHANGELOG.md)
- [市场支持边界](docs/market-support.md)
- [桌面端打包](docs/desktop-package.md)

## 📄 License 与归属

[MIT License](LICENSE) © 2026 ZhuLinsen

本项目为 [ZhuLinsen/daily_stock_analysis](https://github.com/ZhuLinsen/daily_stock_analysis) 的衍生版本，遵循原项目 MIT 协议，保留原始版权声明。二次开发与引用时请一并注明上游来源。

## ⚠️ 免责声明

本项目仅供学习与研究使用，不构成任何投资建议。回测结果不代表未来收益，股市有风险，投资需谨慎。作者不对使用本项目产生的任何损失负责。