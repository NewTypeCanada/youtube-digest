#!/bin/bash
# YouTube Daily Digest - 每日自動執行腳本
# 由 launchd 於午夜呼叫，摘要昨日發佈的影片

YESTERDAY=$(date -v-1d +%Y-%m-%d)
LOG_DIR="$HOME/youtube"
LOG_FILE="$LOG_DIR/digest.log"

mkdir -p "$LOG_DIR"

echo "======================================" >> "$LOG_FILE"
echo "$(date '+%Y-%m-%d %H:%M:%S') 開始執行" >> "$LOG_FILE"
echo "目標日期：$YESTERDAY" >> "$LOG_FILE"
echo "======================================" >> "$LOG_FILE"

python3 "$HOME/bin/youtube_digest.py" \
  "$HOME/youtube/subscriptions.csv" \
  --date "$YESTERDAY" \
  --output-dir "$HOME/youtube" \
  >> "$LOG_FILE" 2>&1

EXIT_CODE=$?
echo "$(date '+%Y-%m-%d %H:%M:%S') 完成（exit code: $EXIT_CODE）" >> "$LOG_FILE"
