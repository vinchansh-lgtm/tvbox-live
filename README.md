# TVBox 直播源自动巡检与聚合服务

基于 Python 异步探活与 GitHub Actions 定时任务的 IPTV 直播源自动巡检服务，零服务器成本，自动生成可直接供 **TVBox / FongMi / OK影视** 等 Android TV 客户端订阅的静态直播源。

## 核心能力

- **多上游聚合**：同时兼容标准 `M3U` 与 TVBox `TXT`（支持 `分类,#genre#` 及单行 `#` 多线路格式）。
- **频道归一化与自动分组**：自动清洗 `[HD]`、`4K`、`高清` 等噪声后缀，统一 `CCTV1`~`CCTV17` 及卫视命名，自动归类到 `央视频道` / `卫视频道` / `港澳台频道` 等分组。
- **真·流媒体探活**：不只看 HTTP 200，对 HLS（`.m3u8`）会自动解析 Master/Media 播放列表并拉取首个分片验证非空且非 HTML 劫持页，同时记录首包延迟（TTFB）。
- **滑动窗口评分与熔断自愈**：状态持久化在 `state/health_state.json`，综合成功率与 EWMA 延迟打分；连续失败达到阈值自动熔断冷却（默认 12 小时），冷却期满自动重新探测恢复。
- **安全发布保护**：当单次巡检有效源数量低于 `min_valid_streams_to_publish` 时，自动中止覆盖线上 `dist/live.txt` 与 `dist/live.m3u`，防止网络波动清空订阅。

## 生成产物（`dist/`）

推送到 GitHub 并运行一次 Actions 后，会在 `dist/` 目录生成：

| 文件 | 用途 |
| --- | --- |
| `dist/live.txt` | **TVBox 专用直播源**（直接填进 TVBox 直播配置） |
| `dist/live.m3u` | **通用 M3U 直播源**（带 EPG 头，适合 TiviMate / Kodi / PotPlayer 等） |
| `dist/tvbox.json` | **TVBox 一键直连配置**（自动指向当前仓库的 `dist/live.txt`） |
| `dist/status.json` | **本次巡检健康报告**（上游状态、探活数、有效数、分组统计） |

## 快速部署（GitHub Actions 零成本）

1. 将本仓库推送到你的 GitHub 仓库（公开仓库可直接通过 Raw/CDN 订阅）。
2. 打开仓库 **Settings → Actions → General → Workflow permissions**，确认勾选 **Read and write permissions**。
3. 在 **Actions** 页面手动点击 **Update IPTV Live Sources → Run workflow** 触发首次巡检（之后每 6 小时自动运行）。
4. 在 Android TV 的 TVBox / FongMi 客户端中填入订阅地址（将 `<USER>/<REPO>` 替换为你的仓库）：
   - 直连配置：`https://raw.githubusercontent.com/<USER>/<REPO>/main/dist/tvbox.json`
   - 或仅填入直播源：`https://raw.githubusercontent.com/<USER>/<REPO>/main/dist/live.txt`
   - 若国内直连 GitHub Raw 较慢，可套用任意 GitHub 加速镜像或开启 GitHub Pages 托管 `dist/`。

## 自定义配置

- **上游源列表**：编辑 `config/sources.json`，增删任意 M3U / TVBox TXT 地址，通过 `priority` 控制优先级（数字越小优先级越高）。
- **巡检策略**：编辑 `config/settings.json`，可调整：
  - `concurrency`：并发探测数（默认 `40`）
  - `max_streams_per_channel`：每个频道最多保留的优选线路数（默认 `5`）
  - `allow_ipv6`：若家庭网络不支持 IPv6，可改为 `false` 仅保留 IPv4 源
  - `verify_hls_segment`：是否校验 M3U8 首个视频分片（默认 `true`）
  - `circuit_breaker_failures` / `cooldown_hours`：熔断阈值与冷却时长

## 本地运行与测试

```bash
# 安装依赖（推荐 Python 3.11+）
pip install -r requirements.txt

# 本地试跑（不覆盖 dist/ 与 state/）
python3 main.py --dry-run

# 正式运行并输出到 dist/
python3 main.py

# 运行单元测试与端到端测试
python3 -m unittest discover -s tests -v
```
