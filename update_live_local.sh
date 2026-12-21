#!/usr/bin/env bash
set -euo pipefail

# 一键本地测速排序并同步到 GitHub 订阅仓库
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "=========================================="
echo "  TVBox 直播源本地测速排序 & GitHub 同步"
echo "=========================================="

echo ""
echo "[1/3] 同步远程仓库最新变更..."
git pull --rebase origin main || true

echo ""
echo "[2/3] 正在使用本机宽带实测全部源连通性与视频加载速度（约 1~2 分钟）..."
python3 main.py \
  --sources config/sources.json \
  --settings config/local_settings.json \
  --state state/local_health_state.json \
  --output dist

echo ""
echo "---- 本次本地实测结果摘要 ----"
python3 -c '
import json
d = json.load(open("dist/status.json", encoding="utf-8"))
print(f"生成时间  : {d[\"generated_at\"]}")
print(f"探测总数  : {d[\"probed_urls\"]} (冷却跳过 {d[\"skipped_cooldown\"]})")
print(f"实测有效  : {d[\"healthy_urls\"]} 条")
print(f"输出频道  : {d[\"output_channels\"]} 个频道 / {d[\"output_streams\"]} 条优选线路")
print(f"分组分布  : {d[\"group_counts\"]}")
print(f"是否发布  : {d[\"published\"]}")
if d.get("abort_reason"):
    print(f"中止原因  : {d[\"abort_reason\"]}")
'

echo ""
echo "[3/3] 提交并推送到 GitHub..."
git add dist/live.txt dist/live.m3u dist/tvbox.json dist/status.json state/local_health_state.json
if git diff --cached --quiet; then
  echo "产物无变化，无需推送。"
else
  TIMESTAMP="$(date '+%Y-%m-%d %H:%M')"
  git commit -m "chore(live): local network benchmark & sort ($TIMESTAMP)"
  git push origin main
  echo ""
  echo "同步完成！电视端订阅地址保持不变："
  echo "  https://raw.githubusercontent.com/vinchansh-lgtm/tvbox-live/main/dist/live.txt"
fi
