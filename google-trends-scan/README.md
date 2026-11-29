# Google Trends 每日需求扫描

## 目的
每日自动扫描 Google Trends，识别值得关注的软件/产品需求信号。
- **关注领域**：视频/剪辑工具，以及更广泛的软件需求。
- **地区优先级**：US, CA, GB, DE, FR, NL, SE。
- **排除**：亚洲地区（有意不看）。

## 文件结构
- `trends_scan.py`: 核心脚本（仅使用 Python 标准库，需 `python3`）。
- `watchlist.json`: 配置文件（可编辑）：
  - `geos`: 目标地区列表。
  - `anchor_geo`: 基准地区（通常为 US）。
  - `timeframe`: 时间范围（如 `"today 3-m"`）。
  - `sleep_seconds`: 请求间隔随机等待范围 `[4, 8]`。
  - `mover_threshold_pct`: 动量词阈值（如 `15`）。
  - `max_geo_compare_terms`: 每次地区对比的最大词数（如 `12`）。
  - `groups.video` / `groups.software`: 分类词组。
- `run_daily.sh`: 每日执行入口脚本。
- `reports/YYYY-MM-DD.md` + `.json`: 每日生成的报告。
- `cache/YYYY-MM-DD/`: 当日缓存（同日重跑不再请求 Google）。
- `run.log`: 运行日志。
- `dev/`: 开发用提示词及版本记录。

## 流水线 (Pipeline)
1. **官方 RSS**: 获取各地区的每日热搜 (`https://trends.google.com/trending/rss?geo=XX`)。
2. **模型筛选**: 本地 Qwen 模型（通过 `hk-router` 的 `local` 模型）过滤掉体育、名人、政治、新闻，仅保留可能的软件/产品信号。
   - *注意*：若检测到非本地后端，脚本将中止。
3. **Explore 非官方接口**:
   - 接口：`/trends/api/explore` + `widgetdata/multiline` + `widgetdata/relatedsearches`。
   - 数据：每个词在 US 的 90 天日数据。
   - 指标：近 7 天 vs 前 7 天、近 30 天 vs 前 30 天、90 天均值、峰值日、上升相关搜索/话题。
4. **地区对比**:
   - 对象：动量词（|变化| ≥ 阈值 或 Breakout）。
   - 限制：Google 一次最多对比 5 个地区。
   - 分组：
     - Group 1: `[US, CA, GB, DE, FR]`
     - Group 2: `[US, NL, SE]`
   - *注意*：相对值仅在组内可比。
5. **模型解读**: 本地 Qwen 生成中文解读。

## 标签与定义
- 【官方 RSS】
- 【Google Trends Explore 非官方接口，相对指数 0-100】
- 【模型筛选】
- 【模型解读】
- **指数含义**：相对热度，非绝对搜索量。
- **低量定义**：空数据天数 > 20% 或 90 天均值 < 5。此类数据不计入涨跌判断。

## 速率限制与退出码
- **等待策略**：每次未缓存请求前随机等待 `sleep_seconds`。
- **429 处理**：
  - 首次 429：等待 60 秒重试一次。
  - 再次 429：停止本次所有 Explore 调用，报告照常生成（包含 RSS 及已获取数据），退出码 `2`。
- **退出码**：
  - `0`: 正常完成。
  - `2`: Explore 被限流。
  - `1`: 未写出报告。
- **资源消耗**：一次完整运行约 150 次 Google 请求，耗时约 15-25 分钟。

## 运行方式
- **每日运行**:
  ```bash
  ./run_daily.sh
  ```
- **指定日期**:
  ```bash
  ./run_daily.sh 2026-11-29
  ```
- **调试模式** (限制词数):
  ```bash
  python3 trends_scan.py --date test --max-terms 2
  ```
- **仅跑 RSS** (跳过 Explore):
  ```bash
  python3 trends_scan.py --skip-explore
  ```
- **不调用模型** (跳过 LLM 筛选/解读):
  ```bash
  python3 trends_scan.py --skip-llm
  ```

## 调度说明
- **无内置定时器**：未安装 systemd timer 或 cron。
- **外部调度**：请通过外部工具（如 Grok Bot routine）调用 `./run_daily.sh`。
- **冲突避免**：请勿与 06:00 的 site-scan 任务同时运行，因为两者都依赖本地 Qwen 模型，可能导致资源竞争或限流。
