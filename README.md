# YouTube Daily Digest

Automatically fetch, transcribe, and summarize yesterday's videos from your YouTube subscriptions every morning.

## What It Does

Each night at midnight, the script:

1. Reads your subscriptions (from a Google Takeout CSV or directly from your browser)
2. Fetches all videos published **yesterday** from each channel via `yt-dlp`
3. Downloads auto-generated subtitles (`.vtt`) when available
4. Falls back to Whisper transcription via the GROQ API if subtitles are missing
5. Optionally summarizes each transcript using OpenAI Codex CLI (`codex exec`)
6. Outputs one or two Markdown files per video into `~/youtube/YYYY-MM-DD/`

## Prerequisites

| Tool | Install |
|------|---------|
| Python 3.9+ | `brew install python` |
| yt-dlp | `brew install yt-dlp` |
| ffmpeg | `brew install ffmpeg` |
| GROQ API key | Optional — only needed for Whisper transcription fallback |
| OpenAI Codex CLI | Optional — only needed for AI summaries (`codex` in PATH) |

## Providing Your Subscriptions

**Option A — Google Takeout CSV (recommended):**

1. Go to [Google Takeout](https://takeout.google.com), select only **YouTube and YouTube Music → subscriptions**
2. Download and extract the zip
3. Find `subscriptions.csv` (format: `Channel Id,Channel Url,Channel Title`)
4. Place it at `~/youtube/subscriptions.csv` (or pass the path as an argument)

**Option B — Read directly from your browser:**

```bash
python3 youtube_digest.py --from-browser safari   # Safari (default)
python3 youtube_digest.py --from-browser chrome   # Chrome
```

This reads your browser's YouTube cookies to fetch your subscription list automatically. No CSV needed.

## Manual Usage

```bash
# Run with a subscriptions CSV for yesterday's videos
python3 youtube_digest.py subscriptions.csv

# Run for a specific date
python3 youtube_digest.py subscriptions.csv --date 2026-02-28

# Skip AI summaries (transcripts only)
python3 youtube_digest.py subscriptions.csv --no-summary

# Enable Whisper transcription fallback via GROQ
python3 youtube_digest.py subscriptions.csv --groq-key YOUR_GROQ_API_KEY

# Use browser cookies instead of CSV
python3 youtube_digest.py --from-browser safari
python3 youtube_digest.py --from-browser chrome
```

You can also set `GROQ_API_KEY` as an environment variable instead of passing `--groq-key`.

## Automatic Daily Run (macOS launchd)

To have it run automatically every midnight:

### 1. Install the shell wrapper

```bash
cp run_youtube_digest.sh ~/bin/
chmod +x ~/bin/run_youtube_digest.sh
```

Make sure `~/bin` exists (`mkdir -p ~/bin`).

### 2. Install the LaunchAgent

```bash
cp com.kenneth.youtube-digest.plist ~/Library/LaunchAgents/
```

### 3. Edit the plist to use your username

Open `~/Library/LaunchAgents/com.kenneth.youtube-digest.plist` in a text editor and replace every occurrence of `/Users/kenneth` with `/Users/<your-username>`. There are 3 places to update:

- `ProgramArguments` — path to `run_youtube_digest.sh`
- `StandardOutPath` — path to the log file
- `StandardErrorPath` — path to the log file

You can also rename the file and its `Label` key from `com.kenneth.youtube-digest` to `com.<yourname>.youtube-digest` (optional, cosmetic only).

### 4. Load the agent

```bash
launchctl load ~/Library/LaunchAgents/com.kenneth.youtube-digest.plist
```

To unload it later:
```bash
launchctl unload ~/Library/LaunchAgents/com.kenneth.youtube-digest.plist
```

The script runs at **00:00 local time** each day. Logs are written to `~/youtube/digest.log`.

## Output Structure

```
~/youtube/
├── digest.log                          # Run log
├── subscriptions.csv                   # Your subscription list
└── 2026-02-28/
    ├── ChannelName-VideoTitle-transcript.md   # Full transcript
    └── ChannelName-VideoTitle-analysis.md     # AI summary (if enabled)
```

Each `-transcript.md` contains the cleaned subtitle/Whisper text. Each `-analysis.md` contains the Codex-generated summary with key points and highlights.

## Notes

- If you don't have OpenAI Codex CLI, pass `--no-summary` to skip summaries and get transcripts only.
- GROQ Whisper transcription is a paid API but the free tier covers light usage. Sign up at [console.groq.com](https://console.groq.com).
- Videos with neither auto-subtitles nor a GROQ key are skipped with a warning.
- The script processes channels concurrently and is generally fast even for large subscription lists.
