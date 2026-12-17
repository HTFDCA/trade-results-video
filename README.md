# Trade Results Video — a Claude skill

Turn your closed crypto trades into a **vertical results video** for TikTok, Reels, YouTube Shorts and X
(1080×1920, ~50 s) — and a ready-to-paste caption.

- Hook: *"5 trades. 4 wins."*
- One scene per trade: the entry ladder, real **Bybit 1-minute candles** redrawn, fills with a "ding",
  the trailing exit or the stop, an ROI counter and the % of the account
- Summary: wins / total and the account change (or average ROI)
- Your call to action, a disclaimer, a generated beat and sound effects
- **Honest by default:** every losing trade is always shown before the best wins

![frames](docs/frames.png)

_Frames from a test render (synthetic candles); a real render redraws the Bybit candles of each trade._

## Install

**Claude Code / Claude apps with skills:** copy the `trade-results-video` folder into your skills directory
(e.g. `~/.claude/skills/trade-results-video/`) and ask Claude: *"Make a results video from these trades"*.

**Plain Python:**

```bash
# ffmpeg must be installed and in PATH
pip install -r requirements.txt
python -m playwright install chromium
python scripts/make_video.py examples/trades_example.csv --config examples/config_example.json
```

## Input

```csv
open_time,close_time,symbol,side,entries,exit,roi_pct,balance_pct,stop,e1_market
2026-12-04 12:40,2026-12-04 12:48,SOONUSDT,short,0.2452;0.24656;0.24982;0.25420;0.26075,0.2408,8.38,0.39,0.263712,true
```

Times in UTC. `balance_pct`, `stop`, `e1_market` are optional.
The example row is a real closed trade of HTF Adaptive DCA Signals.

## Your branding

Edit a copy of `examples/config_example.json`: brand, tagline, leverage, call-to-action lines, disclaimer,
caption text and hashtags. A small *"made with trade-results-video"* line sits at the bottom of the video;
remove it with `--no-credit`.

## Options

```
--config FILE        texts / branding (JSON)
--period "Last 24h"  period text for the hook and the caption
--max-trades 5       trades shown (all losses first, then the best ROI)
--out results.mp4    output video; the caption is saved next to it (.txt)
--no-credit          remove the "made with" line
```

## Who made this

Made by **HTF Adaptive DCA Signals** — our daily results video is produced with this exact code.
Also see our [DCA backtester](https://github.com/HTFDCA/dca-backtester),
[Cornix signal builder](https://github.com/HTFDCA/cornix-signal-builder),
[AI Cornix autotrader](https://github.com/HTFDCA/ai-cornix-autotrader) and
[Telegram signal auditor](https://github.com/HTFDCA/telegram-signal-auditor) (audit any signal channel: claimed results vs candles) skills.

- Telegram channel: https://t.me/freesignalsch
- Auto-trade the signals with Cornix: https://dashboard.cornix.io/register/E2B9CD75
- Copy our account on Bybit: https://bybit.onelink.me/EhY6/w3ffhm7b?action=inviteToCopy

The Cornix and Bybit links are referral links; using them costs you nothing extra.

## Support this project

Free and open source. If it saves you time, you can support further development with USDT:

| Network | Address |
|---|---|
| BNB Smart Chain (BEP20) | `0x3824A8920199CB059a22297bfCFeDd555df093cb` |
| Ethereum (ERC20) | `0x3824A8920199CB059a22297bfCFeDd555df093cb` |
| Tron (TRC20) | `TYzVA6S7F8kUnPsQj8kebYcSc1nRobqQwB` |

Send **USDT only**, and only on the network shown next to the address. Coins sent on another network may be lost.
Starring the repository and sharing it helps too.

## Disclaimer

Not financial advice. Show your losing trades too — a results video that hides losses misleads viewers.

## License

MIT
