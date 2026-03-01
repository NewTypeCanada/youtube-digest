#!/usr/bin/env python3
"""YouTube Daily Digest - 自動摘要今日 YouTube 訂閱影片

用法:
    python3 youtube_digest.py subscriptions.csv
    python3 youtube_digest.py subscriptions.csv --date 2026-02-28
    python3 youtube_digest.py subscriptions.csv --no-summary
    python3 youtube_digest.py subscriptions.csv --groq-key YOUR_KEY   # 啟用 Whisper 後備轉錄
    python3 youtube_digest.py --from-browser           # 用 Safari（預設）
    python3 youtube_digest.py --from-browser safari    # 明確指定 Safari
    python3 youtube_digest.py --from-browser chrome    # 用 Chrome
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ──────────────────────────────────────────────
# Step 1: 解析 Google Takeout subscriptions.csv
# ──────────────────────────────────────────────

def parse_subscriptions(csv_path: str) -> list[dict]:
    """讀取 Google Takeout CSV，返回頻道列表。

    CSV 格式:
        Channel Id,Channel Url,Channel Title
        UCxxxxxx,http://www.youtube.com/channel/UCxxxxxx,Channel Name
    """
    channels = []
    path = Path(csv_path).expanduser()
    if not path.exists():
        print(f"[錯誤] 找不到 CSV 檔案：{path}", file=sys.stderr)
        sys.exit(1)

    with path.open(encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            channel_id = row.get("Channel Id", "").strip()
            channel_url = row.get("Channel Url", "").strip()
            channel_title = row.get("Channel Title", "").strip()
            if channel_id:
                channels.append({
                    "id": channel_id,
                    "url": channel_url or f"https://www.youtube.com/channel/{channel_id}",
                    "title": channel_title or channel_id,
                })

    print(f"[資訊] 讀取到 {len(channels)} 個訂閱頻道")
    return channels


# ──────────────────────────────────────────────
# Step 1b: 從瀏覽器 Cookies 取得訂閱列表
# ──────────────────────────────────────────────

def fetch_subscriptions_from_browser(browser: str = "safari") -> list[dict]:
    """用 yt-dlp + 瀏覽器 cookies 取得已訂閱頻道列表。

    Args:
        browser: 瀏覽器名稱（safari / chrome / firefox）

    Returns:
        頻道列表，格式與 parse_subscriptions() 相同：
        [{"id": "UCxxxx", "url": "...", "title": "..."}]
    """
    browser = browser.lower()
    SUPPORTED_BROWSERS = {"safari", "chrome", "firefox", "edge", "opera", "chromium"}
    if browser not in SUPPORTED_BROWSERS:
        print(f"[錯誤] 不支援的瀏覽器：{browser}，請選擇：{', '.join(sorted(SUPPORTED_BROWSERS))}", file=sys.stderr)
        sys.exit(1)

    print(f"[資訊] 從 {browser} cookies 讀取 YouTube 訂閱...")

    cmd = [
        "yt-dlp",
        "--cookies-from-browser", browser,
        "--dump-json",
        "--flat-playlist",
        "--no-warnings",
        "https://www.youtube.com/feed/channels",
    ]

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=120,
        )
    except subprocess.TimeoutExpired:
        print("[錯誤] 讀取訂閱逾時，請確認網絡正常", file=sys.stderr)
        sys.exit(1)
    except FileNotFoundError:
        print("[錯誤] 找不到 yt-dlp，請確認已安裝", file=sys.stderr)
        sys.exit(1)

    if result.returncode != 0:
        print("[錯誤] yt-dlp 執行失敗", file=sys.stderr)
        if result.stderr:
            print(f"  yt-dlp 錯誤：{result.stderr[:500]}", file=sys.stderr)
        sys.exit(1)

    channels = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            info = json.loads(line)
        except json.JSONDecodeError:
            continue

        channel_id = info.get("id", "").strip()
        if not channel_id:
            continue

        channel_url = info.get("url") or info.get("channel_url") or f"https://www.youtube.com/channel/{channel_id}"
        if channel_url and not channel_url.startswith("http"):
            channel_url = f"https://www.youtube.com{channel_url}"
        channel_title = info.get("title") or info.get("channel") or channel_id

        channels.append({
            "id": channel_id,
            "url": channel_url,
            "title": channel_title,
        })

    if not channels:
        print("[錯誤] 取得到 0 個頻道。請確認：", file=sys.stderr)
        print(f"  1. 已在 {browser.capitalize()} 登入 YouTube", file=sys.stderr)
        print("  2. yt-dlp 版本夠新（yt-dlp -U 升級）", file=sys.stderr)
        if result.stderr:
            print(f"  yt-dlp 錯誤：{result.stderr[:300]}", file=sys.stderr)
        sys.exit(1)

    print(f"[資訊] 讀取到 {len(channels)} 個訂閱頻道")

    # Save to ~/youtube/subscriptions.csv
    save_path = Path.home() / "youtube" / "subscriptions.csv"
    save_path.parent.mkdir(parents=True, exist_ok=True)
    with save_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["Channel Id", "Channel Url", "Channel Title"])
        writer.writeheader()
        for ch in channels:
            writer.writerow({"Channel Id": ch["id"], "Channel Url": ch["url"], "Channel Title": ch["title"]})
    print(f"[資訊] 訂閱列表已儲存至 {save_path}")

    return channels


# ──────────────────────────────────────────────
# Step 2: 取得今日影片
# ──────────────────────────────────────────────

def get_today_videos(channel: dict, target_date: str) -> list[dict]:
    """用 yt-dlp 取得頻道今日發佈的影片列表。

    Args:
        channel: 頻道資訊 dict（id, url, title）
        target_date: 目標日期，格式 YYYYMMDD

    Returns:
        今日影片列表，每個 dict 包含 id, title, duration, url
    """
    channel_url = f"https://www.youtube.com/channel/{channel['id']}/videos"
    cmd = [
        "yt-dlp",
        channel_url,
        "--dump-json",
        "--no-warnings",
        "--dateafter", target_date,   # yt-dlp 內建日期篩選（格式：YYYYMMDD）
        "--datebefore", target_date,  # 只取目標日期當日
        "--playlist-end", "20",       # 安全上限：最多看最近 20 支
    ]

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        print(f"  [逾時] {channel['title']} 頻道列表讀取逾時，跳過", file=sys.stderr)
        return []
    except FileNotFoundError:
        print("[錯誤] 找不到 yt-dlp，請確認已安裝", file=sys.stderr)
        sys.exit(1)

    videos = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            info = json.loads(line)
        except json.JSONDecodeError:
            continue

        video_id = info.get("id", "")
        if not video_id:
            continue

        duration_secs = info.get("duration") or 0
        duration_str = _format_duration(int(duration_secs))

        videos.append({
            "id": video_id,
            "title": info.get("title", video_id),
            "duration": duration_str,
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "channel_title": channel["title"],
        })

    return videos


def _format_duration(seconds: int) -> str:
    """把秒數格式化為 HH:MM:SS 或 MM:SS。"""
    if seconds <= 0:
        return "未知"
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


# ──────────────────────────────────────────────
# Step 3: 下載 VTT 字幕 + Whisper 後備轉錄
# ──────────────────────────────────────────────

# 優先語言順序（單次呼叫，參照 video skill 模式）
SUBTITLE_LANGS = "en,zh-Hant,zh-Hans,zh"


def download_subtitles(video: dict, tmp_dir: str) -> tuple[str | None, str | None]:
    """下載影片的自動字幕，返回 (vtt_內容, 使用的語言)。

    用單次 yt-dlp 呼叫（comma-separated langs），失敗時嘗試加 cookies。
    無字幕返回 (None, None)。
    """
    video_url = video["url"]
    out_template = os.path.join(tmp_dir, f"{video['id']}.%(ext)s")

    def _run_yt_dlp(extra_args: list[str] | None = None) -> bool:
        if extra_args is None:
            extra_args = []
        cmd = [
            "yt-dlp",
            video_url,
            "--write-auto-subs",
            "--sub-format", "vtt",
            "--sub-langs", SUBTITLE_LANGS,
            "--skip-download",
            "--no-warnings",
            "-o", out_template,
        ] + extra_args
        try:
            subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            return True
        except subprocess.TimeoutExpired:
            return False

    # 第一次嘗試（無 cookies）
    ok = _run_yt_dlp()
    if not ok:
        print(f"    [逾時] 字幕下載逾時", file=sys.stderr)
        return None, None

    vtt_path = _find_vtt_file(tmp_dir, video["id"])

    # 若失敗，嘗試加 cookies（處理 YouTube bot 偵測）
    if not vtt_path:
        _run_yt_dlp(["--cookies-from-browser", "chrome"])
        vtt_path = _find_vtt_file(tmp_dir, video["id"])

    if vtt_path:
        # 從檔名推斷實際語言（e.g. "VIDEO_ID.en.vtt"）
        detected_lang = _detect_lang_from_filename(vtt_path)
        with open(vtt_path, encoding="utf-8") as f:
            content = f.read()
        os.remove(vtt_path)
        return content, detected_lang

    return None, None


def _find_vtt_file(directory: str, video_id: str) -> str | None:
    """在目錄中尋找指定影片的 .vtt 檔案。"""
    for fname in os.listdir(directory):
        if fname.startswith(video_id) and fname.endswith(".vtt"):
            return os.path.join(directory, fname)
    return None


def _detect_lang_from_filename(vtt_path: str) -> str:
    """從 VTT 檔名推斷語言（e.g. VIDEO_ID.en.vtt → 'en'）。"""
    name = os.path.basename(vtt_path)  # e.g. "dQw4w9WgXcQ.en.vtt"
    parts = name.rsplit(".", 2)  # ["dQw4w9WgXcQ", "en", "vtt"]
    if len(parts) >= 3:
        return parts[-2]
    return "unknown"


# ──────────────────────────────────────────────
# Step 3b: GROQ Whisper 後備轉錄（groq-voice-transcriber 模式）
# ──────────────────────────────────────────────

_GROQ_MAX_BYTES = 24 * 1024 * 1024        # 24 MB GROQ 上限
_CHUNK_SECS     = 600                      # 10 分鐘每段
_OVERLAP_SECS   = 1                        # 重疊 1 秒（合併去重用）
_WHISPER_MODEL  = "whisper-large-v3-turbo"


def _compress_audio(src: str, dst: str) -> bool:
    """用 ffmpeg 壓縮成 mono 16kHz MP3（大幅減細，參照 groq-voice-transcriber）。"""
    result = subprocess.run(
        ["ffmpeg", "-y", "-i", src,
         "-ac", "1", "-ar", "16000", "-b:a", "64k",
         dst],
        capture_output=True, timeout=120,
    )
    return result.returncode == 0 and os.path.exists(dst)


def _chunk_audio(src: str, tmp_dir: str, video_id: str) -> list[str]:
    """將音頻分成帶重疊的 10 分鐘段落，返回段落路徑列表。"""
    # 取得總時長
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", src],
        capture_output=True, text=True, timeout=30,
    )
    try:
        duration = float(probe.stdout.strip())
    except ValueError:
        return []

    chunks = []
    start = 0.0
    idx = 0
    while start < duration:
        chunk_path = os.path.join(tmp_dir, f"{video_id}_chunk{idx}.mp3")
        subprocess.run(
            ["ffmpeg", "-y", "-i", src,
             "-ss", str(start), "-t", str(_CHUNK_SECS + _OVERLAP_SECS),
             "-ac", "1", "-ar", "16000", "-b:a", "64k",
             chunk_path],
            capture_output=True, timeout=120,
        )
        if os.path.exists(chunk_path):
            chunks.append(chunk_path)
        start += _CHUNK_SECS
        idx += 1

    return chunks


def _groq_transcribe_file(audio_path: str, groq_key: str) -> str | None:
    """呼叫 GROQ Whisper API 轉錄單一音頻檔，返回文字。"""
    result = subprocess.run(
        [
            "curl", "-s", "-X", "POST",
            "https://api.groq.com/openai/v1/audio/transcriptions",
            "-H", f"Authorization: Bearer {groq_key}",
            "-F", f"file=@{audio_path}",
            "-F", f"model={_WHISPER_MODEL}",
            "-F", "response_format=json",
        ],
        capture_output=True, text=True, timeout=300,
    )
    try:
        return json.loads(result.stdout).get("text", "").strip()
    except (json.JSONDecodeError, AttributeError):
        return None


def _merge_chunks(texts: list[str]) -> str:
    """合併分段 transcript，去除重疊部分（參照 groq-voice-transcriber merge_text_chunks）。"""
    if not texts:
        return ""
    merged = texts[0]
    for nxt in texts[1:]:
        # 嘗試在結尾找重疊
        overlap_found = False
        for size in range(min(80, len(merged), len(nxt)), 10, -1):
            if merged.endswith(nxt[:size]):
                merged += nxt[size:]
                overlap_found = True
                break
        if not overlap_found:
            merged += " " + nxt
    return merged.strip()


def transcribe_with_whisper(video: dict, tmp_dir: str, groq_key: str) -> str | None:
    """用 GROQ Whisper 轉錄影片音頻，參照 groq-voice-transcriber 模式：
    1. yt-dlp 下載原始音頻
    2. ffmpeg 壓縮成 mono 16kHz MP3（大幅減細）
    3. 若仍 >24MB 則分段處理
    4. 逐段呼叫 GROQ API，合併結果
    """
    raw_path  = os.path.join(tmp_dir, f"{video['id']}_raw.m4a")
    comp_path = os.path.join(tmp_dir, f"{video['id']}_comp.mp3")

    # 1. 下載原始音頻
    dl_result = subprocess.run(
        [
            "yt-dlp", video["url"],
            "--cookies-from-browser", "safari",
            "-f", "ba[ext=m4a]/ba/b",
            "--extract-audio", "--audio-format", "m4a",
            "--no-warnings", "-o", raw_path,
        ],
        capture_output=True, text=True, timeout=180,
    )
    if dl_result.returncode != 0 or not os.path.exists(raw_path):
        return None

    # 2. ffmpeg 壓縮（mono 16kHz 64kbps MP3）
    if not _compress_audio(raw_path, comp_path):
        return None
    os.remove(raw_path)

    file_size = os.path.getsize(comp_path)
    print(f"    [Whisper] 壓縮後大小：{file_size // 1024}KB", file=sys.stderr)

    # 3. 直接傳送 或 分段處理
    try:
        if file_size <= _GROQ_MAX_BYTES:
            text = _groq_transcribe_file(comp_path, groq_key)
            os.remove(comp_path)
            return text
        else:
            print(f"    [Whisper] 檔案過大，分段處理...", file=sys.stderr)
            chunks = _chunk_audio(comp_path, tmp_dir, video["id"])
            os.remove(comp_path)
            texts = []
            for i, chunk in enumerate(chunks):
                print(f"    [Whisper] 轉錄段落 {i+1}/{len(chunks)}...", file=sys.stderr)
                t = _groq_transcribe_file(chunk, groq_key)
                if t:
                    texts.append(t)
                os.remove(chunk)
            return _merge_chunks(texts) or None
    except Exception:
        for f in [comp_path, raw_path]:
            if os.path.exists(f):
                os.remove(f)
        return None


# ──────────────────────────────────────────────
# Step 4: 解析 VTT → 純文字
# ──────────────────────────────────────────────

def parse_vtt(vtt_content: str) -> str:
    """清理 VTT 格式，返回去重後的純文字 transcript。"""
    lines = vtt_content.splitlines()
    text_lines = []

    # 移除 WEBVTT 頭部、時間戳行、NOTE、空行
    timestamp_re = re.compile(
        r"^\d{2}:\d{2}:\d{2}\.\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}\.\d{3}"
    )
    tag_re = re.compile(r"<[^>]+>")  # 移除 HTML/VTT 標籤如 <c>, <00:00:01>

    skip_next = False
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if line.startswith("WEBVTT") or line.startswith("NOTE") or line.startswith("Kind:") or line.startswith("Language:"):
            continue
        if timestamp_re.match(line):
            skip_next = False
            continue
        if re.match(r"^\d+$", line):  # cue index
            continue

        # 清理 VTT inline 標籤
        clean = tag_re.sub("", line).strip()
        if clean:
            text_lines.append(clean)

    # 去重：移除連續重複行（auto-sub 特性）
    deduped = []
    prev = None
    for ln in text_lines:
        if ln != prev:
            deduped.append(ln)
            prev = ln

    return " ".join(deduped)


# ──────────────────────────────────────────────
# Step 5: 用 Claude CLI 整理摘要
# ──────────────────────────────────────────────

def analyze_with_codex(video: dict, transcript: str) -> str:
    """呼叫 codex exec，用 analyzer skill 格式生成繁體中文分析。"""
    prompt = (
        f"Analyze the following YouTube video transcript in English. "
        f"Only output sections with actual content — skip empty ones.\n\n"
        f"## 📖 Summary\n"
        f"[1-3 sentence core thesis]\n\n"
        f"## 💡 Key Insights\n\n"
        f"### 🎯 Core Arguments\n"
        f"- **Thesis**: [Main argument or finding]\n"
        f"- **Evidence**: [Supporting data or reasoning]\n\n"
        f"### 🤖 Tools & Methods (if any)\n"
        f"- **What**: [Tools, frameworks, or techniques mentioned]\n"
        f"- **How**: [How they're used]\n\n"
        f"### ⚠️ Risks & Warnings (if any)\n"
        f"- [Explicitly mentioned risks or blind spots]\n\n"
        f"### 🧠 Mental Model Shifts (if any)\n"
        f"- **Before**: [Common assumption]\n"
        f"- **After**: [New understanding]\n\n"
        f"### 🔬 Critical Challenge\n"
        f"- **Core claim**: [What is actually being asserted, in one sentence?]\n"
        f"- **Evidence offered**: [What does the author cite as proof?]\n"
        f"- **Counter-evidence**: [What contradicts this? What would a skeptic raise?]\n"
        f"- **Hidden assumptions**: [What must be silently true for this to hold?]\n"
        f"- **Weakest link**: [Where does the argument crack under pressure?]\n\n"
        f"### 🧪 Feynman Test\n"
        f"**Plain explanation**: [Core idea in 2-3 sentences a curious non-expert would understand]\n"
        f"**Where it breaks**: [What was hard to explain simply — that's where understanding is shallow]\n"
        f"**Best analogy**: [What everyday thing does this resemble?]\n"
        f"**Still unclear**: [Honest gaps remaining after reading]\n\n"
        f"### ❓ Socratic Questions\n"
        f"- [Question challenging a core assumption]\n"
        f"- [Question about what was omitted or glossed over]\n"
        f"- [Question about practical applicability or what would falsify the claim]\n\n"
        f"## ✅ Action Items\n\n"
        f"### Quick Wins (< 30 min)\n"
        f"- [ ] [Action] — Impact: ★★★★ | Effort: Easy\n\n"
        f"### Deeper Work\n"
        f"- [ ] [Action] — Impact: ★★★ | Effort: Medium\n\n"
        f"---\n"
        f"Video title: {video['title']}\n"
        f"Channel: {video['channel_title']}\n\n"
        f"Transcript:\n{transcript[:8000]}"
    )

    out_file = f"/tmp/codex_analysis_{video['id']}.txt"
    # 去除 CLAUDECODE 環境變數，避免 "nested session" 錯誤
    env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}

    try:
        result = subprocess.run(
            [
                "codex", "exec",
                "--skip-git-repo-check",
                "-m", "gpt-5.2",
                "-c", 'model_reasoning_effort="high"',
                "-o", out_file,
                "-",  # 從 stdin 讀取 prompt
            ],
            input=prompt,
            capture_output=True,
            text=True,
            timeout=600,
            cwd=str(Path.home() / "Documents"),
            env=env,
        )
        output_path = Path(out_file)
        if output_path.exists():
            content = output_path.read_text(encoding="utf-8").strip()
            output_path.unlink(missing_ok=True)
            if content:
                return content
        err = result.stderr.strip()
        return f"_（分析生成失敗：{err[:200] if err else '未知錯誤'}）_"
    except subprocess.TimeoutExpired:
        return "_（分析生成逾時，超過 10 分鐘）_"
    except FileNotFoundError:
        return "_（找不到 codex CLI，請確認已安裝：npm i -g @openai/codex）_"


# ──────────────────────────────────────────────
# Step 6: 輸出 Markdown 檔案（transcript + analysis 兩個檔案）
# ──────────────────────────────────────────────

def _safe_name(s: str) -> str:
    """清理字串為合法檔名。"""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", s)[:60].strip()


def _base_filepath(video: dict, output_dir: Path, suffix: str) -> Path:
    """返回不重複的輸出路徑，suffix 如 '-transcript' 或 '-analysis'。"""
    channel_name = _safe_name(video["channel_title"])
    video_title = _safe_name(video["title"])
    path = output_dir / f"{channel_name}-{video_title}{suffix}.md"
    if path.exists():
        path = output_dir / f"{channel_name}-{video_title}-{video['id']}{suffix}.md"
    return path


def write_transcript_markdown(
    video: dict,
    transcript: str,
    date_str: str,
    output_dir: Path,
) -> Path:
    """輸出原始字幕 transcript 到 *-transcript.md。"""
    output_dir.mkdir(parents=True, exist_ok=True)
    filepath = _base_filepath(video, output_dir, "-transcript")
    date_display = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:]}"

    content = f"""---
date: {date_display}
channel: {video['channel_title']}
video_id: {video['id']}
tags: [youtube-digest, transcript]
---

# {video['title']} — Transcript

**頻道**: {video['channel_title']}
**發佈日期**: {date_display}
**連結**: {video['url']}
**時長**: {video['duration']}

---

{transcript}

---
*由 YouTube Daily Digest 自動生成*
"""
    filepath.write_text(content, encoding="utf-8")
    return filepath


def write_analysis_markdown(
    video: dict,
    analysis: str,
    date_str: str,
    output_dir: Path,
    no_subtitle: bool = False,
) -> Path:
    """輸出 Claude analyzer 格式分析到 *-analysis.md。"""
    output_dir.mkdir(parents=True, exist_ok=True)
    filepath = _base_filepath(video, output_dir, "-analysis")
    date_display = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:]}"

    analysis_section = (
        "_（此影片無可用字幕，略過分析）_" if no_subtitle else analysis
    )

    content = f"""---
date: {date_display}
channel: {video['channel_title']}
video_id: {video['id']}
tags: [youtube-digest, analysis]
---

# {video['title']} — Analysis

**頻道**: {video['channel_title']}
**發佈日期**: {date_display}
**連結**: {video['url']}
**時長**: {video['duration']}

---

{analysis_section}

---
*由 YouTube Daily Digest 自動生成*
"""
    filepath.write_text(content, encoding="utf-8")
    return filepath


# ──────────────────────────────────────────────
# Main
# ──────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="YouTube Daily Digest - 自動摘要今日 YouTube 訂閱影片"
    )
    parser.add_argument(
        "csv_path",
        nargs="?",
        default=None,
        help="Google Takeout subscriptions.csv 的路徑（與 --from-browser 二選一）",
    )
    parser.add_argument(
        "--from-browser",
        metavar="BROWSER",
        default=None,
        const="safari",
        nargs="?",
        help="從瀏覽器 cookies 取得訂閱（safari/chrome/firefox，預設 safari）",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="指定日期（格式：YYYY-MM-DD），預設為今日",
    )
    parser.add_argument(
        "--output-dir",
        default=str(Path.home() / "Documents" / "youtube"),
        help="輸出根目錄（預設：~/Documents/youtube）",
    )
    parser.add_argument(
        "--no-summary",
        action="store_true",
        help="跳過 Claude 摘要步驟（只輸出影片資訊）",
    )
    parser.add_argument(
        "--groq-key",
        default=os.environ.get("GROQ_API_KEY", ""),
        help="GROQ API Key（用於 Whisper 後備轉錄，也可設定 GROQ_API_KEY 環境變數）",
    )
    args = parser.parse_args()

    # 驗證：csv_path 或 --from-browser 必須提供其一
    if not args.csv_path and not args.from_browser:
        parser.error("請提供 csv_path 或 --from-browser（例如：--from-browser safari）")
    if args.csv_path and args.from_browser:
        parser.error("csv_path 與 --from-browser 不能同時使用")

    # 決定目標日期
    if args.date:
        try:
            dt = datetime.strptime(args.date, "%Y-%m-%d")
        except ValueError:
            print(f"[錯誤] 日期格式錯誤，請用 YYYY-MM-DD", file=sys.stderr)
            sys.exit(1)
    else:
        dt = datetime.now()

    target_date = dt.strftime("%Y%m%d")
    date_display = dt.strftime("%Y-%m-%d")
    output_dir = Path(args.output_dir).expanduser() / date_display

    groq_key = args.groq_key
    whisper_available = bool(groq_key)

    print(f"[開始] YouTube Daily Digest — {date_display}")
    print(f"[輸出] {output_dir}")
    if whisper_available:
        print(f"[Whisper] 已啟用 GROQ Whisper 後備轉錄")

    # 解析訂閱（CSV 或瀏覽器 cookies）
    if args.from_browser:
        channels = fetch_subscriptions_from_browser(args.from_browser)
    else:
        channels = parse_subscriptions(args.csv_path)

    # 建立暫存資料夾
    total_videos = 0
    total_written = 0

    with tempfile.TemporaryDirectory(prefix="yt_digest_") as tmp_dir:
        for channel in channels:
            print(f"\n[頻道] {channel['title']}")

            videos = get_today_videos(channel, target_date)
            if not videos:
                print(f"  （今日無新影片）")
                continue

            print(f"  找到 {len(videos)} 支今日影片")
            total_videos += len(videos)

            for video in videos:
                print(f"  ▶ {video['title']}")

                # 下載字幕
                vtt_content, lang = download_subtitles(video, tmp_dir)

                transcript = None

                if vtt_content:
                    print(f"    [字幕] 語言：{lang}")
                    transcript = parse_vtt(vtt_content)
                elif whisper_available:
                    print(f"    [Whisper] 無字幕，嘗試 Whisper 轉錄...")
                    transcript = transcribe_with_whisper(video, tmp_dir, groq_key)
                    if transcript:
                        print(f"    [Whisper] 轉錄成功（{len(transcript)} 字元）")
                    else:
                        print(f"    [Whisper] 轉錄失敗，略過")
                else:
                    print(f"    [警告] 無可用字幕（提示：加 --groq-key 啟用 Whisper 後備）")

                if transcript:
                    # 檔案 1：原始 transcript
                    t_path = write_transcript_markdown(
                        video=video,
                        transcript=transcript,
                        date_str=target_date,
                        output_dir=output_dir,
                    )
                    print(f"    [字幕稿] {t_path.name}")

                    # 檔案 2：Claude analyzer 分析
                    if args.no_summary:
                        analysis = "_（已略過分析）_"
                    else:
                        print(f"    [分析] 呼叫 Codex (gpt-5.3-codex)...")
                        analysis = analyze_with_codex(video, transcript)

                    a_path = write_analysis_markdown(
                        video=video,
                        analysis=analysis,
                        date_str=target_date,
                        output_dir=output_dir,
                        no_subtitle=False,
                    )
                    print(f"    [分析稿] {a_path.name}")
                    total_written += 2
                else:
                    # 無字幕：只輸出分析檔（標注無字幕）
                    a_path = write_analysis_markdown(
                        video=video,
                        analysis="",
                        date_str=target_date,
                        output_dir=output_dir,
                        no_subtitle=True,
                    )
                    print(f"    [分析稿] {a_path.name}（無字幕）")
                    total_written += 1

    print(f"\n[完成] 共處理 {total_videos} 支影片，輸出 {total_written} 個 Markdown 檔案")
    print(f"[位置] {output_dir}")


if __name__ == "__main__":
    main()
