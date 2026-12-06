---
name: trade-results-video
description: Make a vertical results video (TikTok / Reels / Shorts / X, 1080x1920) from closed crypto trades - entry ladder, real Bybit candles, fills, trailing exit or stop, ROI counter, summary, call to action, generated beat - plus a short post caption. Use when the user wants a video or reel of their trading or signal-channel results.
---

# Trade results video

Script: `scripts/make_video.py` with the canvas scene `scripts/scene.html`.
Candles come from the public Bybit API (USDT perpetuals, no API key).

## 1. Check the tools first

Needs `ffmpeg` in PATH and `pip install requests numpy scipy playwright` + `python -m playwright install chromium`.
For the call-to-action icons a colour-emoji font helps (e.g. Noto Color Emoji); Inter font recommended.
The script stops with a clear message if something is missing - tell the user exactly what to install.

## 2. Get the closed trades into the input format

CSV or JSONL, one closed trade per row - see `examples/trades_example.csv`:
`open_time`, `close_time` (UTC), `symbol` (e.g. `SOONUSDT`), `side` (long / short), `entries` (E1..En, `;`-separated),
`exit` (average exit price), `roi_pct` (result in % of margin, negative for losses).
Optional: `balance_pct` (% of the account; then the summary shows the account change), `stop` (drawn on losing trades),
`e1_market` (default true).

- If the user pastes trade reports (exchange, Cornix, Telegram posts), parse them, show the table, ask to confirm.
- Times must be UTC. Never ask for exchange API keys.
- Include losing trades. The script always shows every loss before the best wins; do not filter losses out
  to make the video look better, and say so if the user asks to.

## 3. Texts and branding

Copy `examples/config_example.json` and edit: `brand`, `tagline`, `period_label`, `leverage`, `trade_note`,
`cta_title`, `cta` (3 lines with an emoji), `disclaimer`, `caption_tail`, `hashtags`. Keep a disclaimer.

## 4. Render

```bash
python3 scripts/make_video.py trades.csv --config my_brand.json --period "Last 24h" --max-trades 5 --out results.mp4
```

About 1 minute per 50 s of video. Output: `results.mp4` and `results.txt` (caption, <= 280 chars).
A small "made with trade-results-video" line is at the bottom; `--no-credit` removes it.

Before a long render you can check one frame: render with `--max-trades 1` first.

## Tests

`python3 tests/test_video.py` (offline; the render test runs only when ffmpeg and playwright are installed).
