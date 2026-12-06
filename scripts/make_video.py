#!/usr/bin/env python3
"""
make_video.py - vertical results video (TikTok / Reels / Shorts / X, 1080x1920, 30 fps) from closed trades.

Scenes: hook "N trades. W wins." -> one 9 s scene per trade (entry ladder, candles from Bybit, fills,
trailing exit / stop, ROI counter) -> summary -> call to action. Generated beat + sound effects.
Also writes a short caption (<= 280 chars) for X / TikTok.

Input: CSV or JSONL, one CLOSED trade per row:
  open_time   UTC, e.g. "2026-12-04 12:40"     close_time  UTC
  symbol      Bybit USDT perpetual, e.g. SOONUSDT
  side        long / short
  entries     ladder prices E1..En (CSV: ';'-separated, JSONL: list); a single price is fine
  exit        average exit price
  roi_pct     result in % of margin (ROI), negative for a loss
  optional:   balance_pct (result in % of the account), stop (drawn for losing trades),
              e1_market (true = E1 at market at open_time, default true)

Texts (brand, tagline, call to action, notes, credit) come from a JSON config, see examples/config_example.json.

Needs: ffmpeg in PATH, pip install requests numpy scipy playwright, python -m playwright install chromium
(+ a font with emoji for the call-to-action icons, e.g. Noto Color Emoji; Inter font recommended).

Usage:
  python3 make_video.py trades.csv
  python3 make_video.py trades.csv --config my_brand.json --max-trades 5 --period "Last 24h"
  python3 make_video.py trades.csv --no-credit --out results.mp4

Not financial advice. Show losing trades too: the default selection always includes every loss.
"""
from __future__ import annotations

import argparse
import base64
import csv
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
SCENE_HTML = HERE / "scene.html"
KLINE_URL = "https://api.bybit.com/v5/market/kline"
FPS = 30
HOOK, TD, SUM_D, CTA_D = 4.5, 9.0, 5.0, 4.5
MIN_MS = 60_000
INTERVALS = [1, 3, 5, 15, 30, 60, 120, 240]
MAX_TRADE_CANDLES = 32
MAX_CANDLES = 48
CREDIT = "made with trade-results-video · github.com/HTFDCA"

DEFAULT_CONFIG = {
    "brand": "",
    "tagline": "",
    "period_label": "RESULTS",
    "hook_sub": "",
    "leverage": None,
    "trade_note": "",
    "cta_title": ["Follow", "our results"],
    "cta": [["📡", "Live signals"], ["📊", "Every trade posted"], ["🔗", "Link in bio"]],
    "disclaimer": "Not financial advice. Crypto trading is risky.",
    "caption_tail": "Link in bio. NFA",
    "hashtags": "#crypto #trading",
}


def num(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def parse_time(v):
    s = str(v).strip()
    if s.replace(".", "", 1).isdigit():
        x = float(s)
        return datetime.fromtimestamp(x / 1000 if x > 1e11 else x, timezone.utc)
    s = s.replace("Z", "+00:00").replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S%z", "%Y-%m-%d %H:%M%z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            d = datetime.strptime(s, fmt)
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def load_trades(path):
    path = Path(path)
    if path.suffix.lower() in (".jsonl", ".ndjson"):
        raw = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    elif path.suffix.lower() == ".json":
        raw = json.loads(path.read_text(encoding="utf-8"))
    else:
        with path.open(encoding="utf-8-sig", newline="") as f:
            raw = list(csv.DictReader(f))
    out = []
    for i, r in enumerate(raw, 1):
        try:
            ent = r["entries"]
            if isinstance(ent, str):
                ent = [x for x in ent.replace("|", ";").split(";") if x.strip()]
            entries = [float(x) for x in ent]
            side = str(r["side"]).strip().lower()
            side = {"buy": "long", "sell": "short"}.get(side, side)
            assert side in ("long", "short"), f"side {r['side']}"
            t0, t1 = parse_time(r["open_time"]), parse_time(r["close_time"])
            assert t1 > t0, "close_time must be after open_time"
            e1m = str(r.get("e1_market", "true")).strip().lower() not in ("0", "false", "no", "limit")
            out.append({"symbol": str(r["symbol"]).strip().upper(), "side": side, "entries": entries,
                        "exit": float(r["exit"]), "roi": float(r["roi_pct"]), "bal": num(r.get("balance_pct")),
                        "stop": num(r.get("stop")), "e1_market": e1m,
                        "sig_ms": int(t0.timestamp() * 1000), "close_ms": int(t1.timestamp() * 1000)})
        except Exception as e:
            print(f"[INPUT] row {i} skipped: {e}", file=sys.stderr)
    out.sort(key=lambda t: t["close_ms"])
    return out


def pick(trades, max_n):
    """Every losing trade first, then the best ROI; shown in time order."""
    losses = sorted([t for t in trades if t["roi"] < 0], key=lambda t: t["roi"])
    wins = sorted([t for t in trades if t["roi"] >= 0], key=lambda t: -t["roi"])
    return sorted((losses + wins)[:max_n], key=lambda t: t["sig_ms"])


def check_tools():
    missing = []
    if not shutil.which("ffmpeg"):
        missing.append("ffmpeg (install it and make sure it is in PATH)")
    for mod, hint in (("numpy", "pip install numpy"), ("scipy", "pip install scipy"),
                      ("playwright", "pip install playwright && python -m playwright install chromium")):
        try:
            __import__(mod)
        except ImportError:
            missing.append(f"{mod} ({hint})")
    if missing:
        raise SystemExit("Missing: " + "; ".join(missing))


# ---------- candles (public Bybit API)
def get_1m(session, symbol, start_ms, end_ms):
    """1m klines [start_ms, end_ms] oldest first: {ts: [o, h, l, c]}."""
    out, cur = {}, start_ms
    while cur <= end_ms:
        stop = min(end_ms, cur + 999 * MIN_MS)
        data = None
        for attempt in range(4):
            try:
                data = session.get(KLINE_URL, params={"category": "linear", "symbol": symbol, "interval": "1",
                                                      "start": cur, "end": stop, "limit": 1000}, timeout=15).json()
                if data.get("retCode") == 0:
                    break
            except Exception as e:
                data = {"retMsg": str(e)}
            time.sleep(0.7 * (attempt + 1))
        if not data or data.get("retCode") != 0:
            raise RuntimeError(f"{symbol} klines: {(data or {}).get('retMsg')}")
        for k in (data.get("result") or {}).get("list") or []:
            out[int(k[0])] = [float(k[1]), float(k[2]), float(k[3]), float(k[4])]
        cur = stop + MIN_MS
        time.sleep(0.15)
    return out


def build_candles(session, tr):
    """Aggregated candles around the trade: entry index = signal candle, last = close candle."""
    sig_m = tr["sig_ms"] // MIN_MS * MIN_MS
    close_m = tr["close_ms"] // MIN_MS * MIN_MS
    span = max(1, (close_m - sig_m) // MIN_MS + 1)
    iv = next((i for i in INTERVALS if math.ceil(span / i) + 1 <= MAX_TRADE_CANDLES), INTERVALS[-1])
    ivms = iv * MIN_MS
    b_sig = sig_m // ivms * ivms
    b_close = close_m // ivms * ivms
    n_trade = (b_close - b_sig) // ivms + 1
    pre = int(max(8, min(MAX_CANDLES - n_trade, round(0.6 * n_trade))))
    b0 = b_sig - pre * ivms
    m1 = get_1m(session, tr["symbol"], b0, close_m)
    candles, last_c = [], None
    for b in range(b0, b_close + ivms, ivms):
        mins = [m1[t] for t in sorted(m1) if b <= t < b + ivms and t <= close_m]
        if mins:
            c = [mins[0][0], max(m[1] for m in mins), min(m[2] for m in mins), mins[-1][3]]
        elif last_c is not None:
            c = [last_c, last_c, last_c, last_c]
        else:
            continue
        candles.append(c)
        last_c = c[3]
    if len(candles) < 3:
        raise RuntimeError(f"{tr['symbol']}: too few candles")
    entry_i = max(0, len(candles) - n_trade)
    return candles, entry_i, iv



# ---------- scenes
def fmt_dur(ms):
    m = max(1, int(ms // MIN_MS))
    d, rem = divmod(m, 1440)
    h, mm = divmod(rem, 60)
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {mm}m"
    return f"{mm} min"


def cpath(c):
    o, h, l, cc = c
    return [o, l, h, cc] if cc >= o else [o, h, l, cc]


def trade_data(session, tr, t0):
    side = tr["side"].upper()
    short = side == "SHORT"
    C, e, iv = tr.get("cd") or build_candles(session, tr)
    n, x_i = len(C), len(C) - 1
    E = tr["entries"]
    exitp = tr["exit"] or C[-1][3]
    loss = tr["roi"] < 0
    sl = tr["stop"] if loss else None
    lo = min([c[2] for c in C] + E + [exitp] + ([sl] if sl else []))
    hi = max([c[1] for c in C] + E + [exitp] + ([sl] if sl else []))
    pad = (hi - lo) * 0.04 or hi * 0.01
    rv = {}
    pre_t = min(2.0, 0.3 * e) if e else 0.0
    for i in range(e):
        rv[i] = (t0 + 0.8 + i * (pre_t / e), max(0.06, min(0.25, pre_t / e)))
    te = t0 + 0.9 + pre_t
    rv[e] = (te, 0.6)
    after = list(range(e + 1, n))
    dur = min(3.6, 0.45 * len(after))
    for k, i in enumerate(after):
        rv[i] = (te + 0.75 + k * (dur / len(after)), max(0.05, min(0.4, dur / len(after))))
    events = [{"t": t0 + 0.6, "type": "level"}, {"t": te, "type": "signal"}]
    fills = []
    market_e1 = tr["e1_market"]
    for k, price in enumerate(E):
        if k == 0 and market_e1:
            fills.append({"k": 0, "t": round(te, 3), "i": e})
            continue
        hit = None
        for i in range(e, x_i + 1):
            a, dd = rv[i]
            pts = cpath(C[i])
            for s in range(3):
                p0, p1 = pts[s], pts[s + 1]
                if (short and p0 < price <= p1) or (not short and p0 > price >= p1):
                    hit = (a + dd * (s + (price - p0) / (p1 - p0)) / 3, i)
                    break
            if hit:
                break
        if not hit:
            break                                    # later entries cannot fill before this one
        fills.append({"k": k, "t": round(hit[0], 3), "i": hit[1]})
        events.append({"t": round(hit[0], 3), "type": "fill"})
    a, dd = rv[x_i]
    exit_t = round(a + dd, 3)
    events.append({"t": exit_t, "type": "stop" if loss else "exit"})
    d = datetime.fromtimestamp(tr["sig_ms"] / 1000, timezone.utc)
    sym = tr["symbol"][:-4] if tr["symbol"].endswith("USDT") else tr["symbol"]
    return {"sym": sym, "side": side, "time": f"{d.day} {d:%b} · {d:%H:%M} UTC",
            "dur": fmt_dur(tr["close_ms"] - tr["sig_ms"]), "res": round(tr["roi"], 2),
            "bal": round(tr["bal"], 2) if tr["bal"] is not None else None, "C": [[round(z, 10) for z in c] for c in C],
            "E": E, "sl": sl, "entry": e, "exit": x_i, "exitp": exitp, "rng": [lo - pad, hi + pad],
            "t0": t0, "rv": [rv[i] for i in range(n)], "fills": fills, "exit_t": exit_t,
            "interval": iv}, events




def build_data(session, shown, all_trades, cfg, period, credit):
    T, ev = [], [{"t": 0.2, "type": "whoosh"}]
    for j, tr in enumerate(shown):
        t0 = HOOK + j * TD
        d, e = trade_data(session, tr, t0)
        T.append(d)
        ev += e
    S = HOOK + len(T) * TD
    for k in range(len(T)):
        ev.append({"t": S + 0.8 + 0.45 * k, "type": "tick"})
    ev.append({"t": S + 2.9, "type": "signal"})
    ev.append({"t": S + SUM_D + 0.1, "type": "whoosh"})
    ev.sort(key=lambda z: z["t"])
    total = len(all_trades)
    wins = sum(1 for t in all_trades if t["roi"] > 0)
    if all(t["bal"] is not None for t in all_trades):
        acc = 1.0
        for t in all_trades:
            acc *= 1 + t["bal"] / 100
        total_label, total_value = "Account · all trades", round((acc - 1) * 100, 2)
    else:
        total_label, total_value = "Average ROI per trade", round(sum(t["roi"] for t in all_trades) / total, 2)
    a = datetime.fromtimestamp(min(t["sig_ms"] for t in all_trades) / 1000, timezone.utc)
    b = datetime.fromtimestamp(max(t["close_ms"] for t in all_trades) / 1000, timezone.utc)
    days = f"{b.day} {b:%b}" if a.date() == b.date() else (
        f"{a.day}–{b.day} {b:%b}" if a.month == b.month else f"{a.day} {a:%b} – {b.day} {b:%b}")
    foot = (f"{len(T)} of {total} trades shown (all losses included)" if len(T) < total else f"all {total} trades")
    if cfg.get("leverage"):
        foot += f" · {cfg['leverage']}x"
    sub = cfg.get("hook_sub") or f"{period} · {days}"
    return {"T": T, "HOOK": HOOK, "TD": TD, "SUM": S, "CTA": S + SUM_D, "DUR": S + SUM_D + CTA_D, "events": ev,
            "hook": [f"{total} trade{'s' if total != 1 else ''}.", f"{wins} win{'s' if wins != 1 else ''}."],
            "hooksub": sub, "wins": wins, "total": total, "total_label": total_label, "total_value": total_value,
            "foot": foot, "lev": cfg.get("leverage"), "brand": cfg.get("brand", ""), "tagline": cfg.get("tagline", ""),
            "period_label": cfg.get("period_label") or period.upper(), "trade_note": cfg.get("trade_note", ""),
            "cta_title": cfg.get("cta_title") or ["", ""], "cta": cfg.get("cta") or [],
            "disclaimer": cfg.get("disclaimer", ""), "credit": CREDIT if credit else ""}


def caption(D, cfg, period):
    best = max(D["T"], key=lambda tr: tr["res"])
    t = (f"{period} on our trading system: {D['total']} trade{'s' if D['total'] != 1 else ''}, "
         f"{D['wins']} win{'s' if D['wins'] != 1 else ''}")
    if D["total_label"].startswith("Account"):
        t += f", account {D['total_value']:+.2f}%"
    if best["res"] > 0:
        t += f" (best: ${best['sym']} {best['res']:+.2f}% ROI)"
    t += "."
    tail = cfg.get("caption_tail", "")
    tags = cfg.get("hashtags", "")
    for extra in (tail, tags):
        if extra and len(t) + 1 + len(extra) <= 280:
            t += "\n" + extra
    return t[:280]


# ---------- sound
def make_audio(D, out_wav):
    import numpy as np
    from scipy.signal import butter, sosfilt
    from scipy.io import wavfile

    SR = 44100
    rng = np.random.default_rng(3)
    DUR = D["DUR"]
    N = int(SR * DUR)
    L, R, beat_bus, sfx = np.zeros(N), np.zeros(N), np.zeros(N), np.zeros(N)

    def t_arr(d): return np.arange(int(SR * d)) / SR

    def add(buf, sig, t0, gain=1.0):
        i = int(max(0, t0) * SR)
        if i >= N:
            return
        j = min(N, i + len(sig))
        buf[i:j] += sig[:j - i] * gain

    def bp(sig, lo, hi): return sosfilt(butter(2, [lo, hi], btype="band", fs=SR, output="sos"), sig)
    def hp(sig, f): return sosfilt(butter(2, f, btype="high", fs=SR, output="sos"), sig)
    def lp(sig, f): return sosfilt(butter(2, f, btype="low", fs=SR, output="sos"), sig)
    def note(n): return 440.0 * 2 ** ((n - 69) / 12)

    B = 60 / 100
    BAR = 4 * B

    def kick():
        t = t_arr(0.45)
        f = 45 + 85 * np.exp(-t * 28)
        ph = 2 * np.pi * np.cumsum(f) / SR
        return np.tanh(1.6 * np.sin(ph) * np.exp(-t * 7.5)) + 0.25 * np.exp(-t * 200) * rng.uniform(-1, 1, len(t))

    def clap():
        t = t_arr(0.3)
        n = rng.uniform(-1, 1, len(t))
        env = np.exp(-t * 18) + 0.6 * np.exp(-((t - 0.012) ** 2) / 1e-5)
        return bp(n, 900, 5000) * env * 1.4 + 0.25 * np.sin(2 * np.pi * 190 * t) * np.exp(-t * 30)

    def hat(open_=False):
        t = t_arr(0.25 if open_ else 0.06)
        return hp(rng.uniform(-1, 1, len(t)), 7000) * np.exp(-t * (14 if open_ else 70))

    K, CL, HC, HO = kick(), clap(), hat(), hat(True)
    chords = [[57, 60, 64], [53, 57, 60], [48, 52, 55], [55, 59, 62]]
    roots = [45, 41, 36, 43]

    def pad(ch, d):
        t = t_arr(d)
        s = np.zeros(len(t))
        for n in ch:
            for det in (-0.08, 0.08):
                f = note(n + 12) * (1 + det / 100)
                s += np.sin(2 * np.pi * f * t) + 0.3 * np.sin(4 * np.pi * f * t)
        env = np.minimum(1, t / 0.4) * np.minimum(1, (d - t) / 0.4)
        return lp(s, 1800) * env / 6

    def bass(n, d):
        t = t_arr(d)
        return np.tanh(2 * np.sin(2 * np.pi * note(n) * t)) * np.exp(-t * 2.2) * np.minimum(1, t / 0.005)

    drop, bar, tb = 5.0, 0, 0.0
    while tb < DUR:
        ci = bar % 4
        p_ = pad(chords[ci], BAR)
        add(L, p_, tb, 0.33)
        add(R, p_, tb, 0.33)
        for s16 in range(16):
            ts = tb + s16 * B / 4
            if ts >= DUR:
                break
            sw = 0.012 if s16 % 2 else 0
            if ts >= drop:
                if s16 in (0, 7, 10):
                    add(beat_bus, K, ts, 0.9)
                if s16 in (4, 12):
                    add(beat_bus, CL, ts, 0.45)
                if s16 in (0, 6, 10):
                    add(beat_bus, bass(roots[ci], B * 1.4), ts, 0.38)
            if s16 % 2 == 0:
                add(beat_bus, HC, ts + sw, 0.16 if ts >= drop else 0.08)
            if s16 == 14 and ts >= drop:
                add(beat_bus, HO, ts, 0.10)
        bar += 1
        tb += BAR
    i0, i1 = int((D["SUM"] - 0.5) * SR), int(D["SUM"] * SR)
    beat_bus[i0:i1] *= np.linspace(1, 0.2, i1 - i0)

    def whoosh(d=0.7, up=True):
        t = t_arr(d)
        n = rng.uniform(-1, 1, len(t))
        env = np.sin(np.pi * np.clip(t / d, 0, 1)) ** 2
        lo, hi = bp(n, 400, 1800), bp(n, 1800, 8000)
        mix = np.clip(t / d, 0, 1) if up else 1 - np.clip(t / d, 0, 1)
        rustle = (1 + 0.6 * np.sin(2 * np.pi * 23 * t)) * hp(n, 3000) * 0.35
        return (lo * (1 - mix) + hi * mix + rustle) * env

    def bell(f, d=1.6):
        t = t_arr(d)
        s = np.zeros(len(t))
        for ratio, amp, dec in ((1, 1, 2.2), (2.0, 0.5, 3.5), (2.76, 0.35, 5), (5.4, 0.18, 9), (8.9, 0.08, 14)):
            s += amp * np.sin(2 * np.pi * f * ratio * t) * np.exp(-t * dec)
        return s * np.minimum(1, t / 0.002) / 1.6

    def thud():
        t = t_arr(0.5)
        f = 40 + 60 * np.exp(-t * 15)
        return np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 6) + \
            0.2 * lp(rng.uniform(-1, 1, len(t)), 500) * np.exp(-t * 12)

    def tick():
        t = t_arr(0.12)
        return np.sin(2 * np.pi * 2093 * t) * np.exp(-t * 45) + 0.4 * np.sin(2 * np.pi * 3136 * t) * np.exp(-t * 60)

    for e in D["events"]:
        ty, t0 = e["type"], e["t"]
        if ty == "whoosh":
            add(sfx, whoosh(0.8), t0 - 0.2, 0.55)
        elif ty == "level":
            add(sfx, whoosh(0.55), t0 - 0.12, 0.45)
        elif ty == "signal":
            add(sfx, bell(note(84), 1.8), t0, 0.55)
            add(sfx, bell(note(91), 1.8), t0 + 0.09, 0.4)
        elif ty == "fill":
            add(sfx, bell(note(88), 1.8), t0, 0.6)
            add(sfx, bell(note(95), 1.4), t0 + 0.07, 0.25)
        elif ty == "stop":
            add(sfx, thud(), t0, 0.7)
            add(sfx, whoosh(0.6, up=False), t0 - 0.3, 0.4)
        elif ty == "exit":
            for k, n in enumerate((84, 88, 91, 96)):
                add(sfx, bell(note(n), 2.0), t0 + 0.09 * k, 0.4)
            add(sfx, whoosh(0.9), t0 - 0.1, 0.25)
        elif ty == "tick":
            add(sfx, tick(), t0, 0.5)
            add(sfx, bell(note(91), 0.6), t0, 0.15)

    env = lp(np.abs(sfx), 8) * 3
    duck = 1 - np.clip(env, 0, 0.45)
    mixL = L + 0.75 * beat_bus * duck + 1.6 * sfx
    mixR = R + 0.75 * beat_bus * duck + 1.6 * sfx
    fade = np.ones(N)
    fi, fo = int(0.4 * SR), int(2.0 * SR)
    fade[:fi] = np.linspace(0, 1, fi)
    fade[-fo:] = np.linspace(1, 0, fo)
    st = np.tanh(np.stack([mixL * fade, mixR * fade], 1) * 1.1)
    st = st / np.max(np.abs(st)) * 0.89
    wavfile.write(str(out_wav), SR, (st * 32767).astype(np.int16))



# ---------- render
def render(D, work, out_mp4):
    from playwright.sync_api import sync_playwright
    shutil.copy(SCENE_HTML, work / "scene.html")
    (work / "data.js").write_text("const DATA=" + json.dumps(D) + ";", encoding="utf-8")
    bounds = [0, D["HOOK"]] + [tr["t0"] + D["TD"] for tr in D["T"]] + [D["CTA"], D["DUR"]]
    scenes = [(round(a * FPS), round(b * FPS)) for a, b in zip(bounds, bounds[1:])]
    parts = []
    with sync_playwright() as p:
        br = p.chromium.launch(args=["--no-sandbox"])
        pg = br.new_page(viewport={"width": 1080, "height": 1920})
        pg.goto((work / "scene.html").as_uri())
        pg.wait_for_timeout(800)
        for k, (a, b) in enumerate(scenes):
            tmp, fin = work / f"scene{k}.tmp.mp4", work / f"scene{k}.mp4"
            ff = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "image2pipe", "-framerate", str(FPS),
                                   "-c:v", "mjpeg", "-i", "-", "-c:v", "libx264", "-crf", "20", "-preset", "veryfast",
                                   "-pix_fmt", "yuv420p", "-r", str(FPS), str(tmp)], stdin=subprocess.PIPE)
            for f in range(a, b):
                d = pg.evaluate(f"frame({f / FPS})")
                ff.stdin.write(base64.b64decode(d.split(",", 1)[1]))
            ff.stdin.close()
            if ff.wait() != 0:
                raise RuntimeError(f"ffmpeg failed on scene {k}")
            os.replace(tmp, fin)
            parts.append(fin)
            print(f"[VIDEO] scene {k + 1}/{len(scenes)} ok", flush=True)
        br.close()
    lst = work / "list.txt"
    lst.write_text("".join(f"file '{x.name}'\n" for x in parts), encoding="utf-8")
    silent = work / "silent.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy",
                    str(silent)], check=True)
    wav = work / "audio.wav"
    make_audio(D, wav)
    tmp = out_mp4.with_name(out_mp4.stem + ".tmp.mp4")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(silent), "-i", str(wav), "-map", "0:v", "-map", "1:a",
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart",
                    str(tmp)], check=True)
    os.replace(tmp, out_mp4)




def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("trades", help="CSV / JSONL / JSON with closed trades")
    ap.add_argument("--config", help="JSON with texts (brand, tagline, cta ...), see examples/config_example.json")
    ap.add_argument("--max-trades", type=int, default=5, help="trades shown: every loss, then the best ROI")
    ap.add_argument("--period", default="Last 24h", help="period text for the hook and the caption")
    ap.add_argument("--out", default="results_video.mp4", help="output mp4 (caption saved next to it as .txt)")
    ap.add_argument("--no-credit", action="store_true", help="remove the small 'made with' line at the bottom")
    args = ap.parse_args()
    check_tools()
    cfg = dict(DEFAULT_CONFIG)
    if args.config:
        cfg.update(json.loads(Path(args.config).read_text(encoding="utf-8")))
    trades = load_trades(args.trades)
    if not trades:
        raise SystemExit("no valid trades")
    session = requests.Session()
    shown = []
    for t in pick(trades, args.max_trades):
        try:
            t["cd"] = build_candles(session, t)
            shown.append(t)
        except Exception as e:
            print(f"[WARN] {t['symbol']}: {e} - scene skipped")
    if not shown:
        raise SystemExit("no candles for any trade")
    D = build_data(session, shown, trades, cfg, args.period, not args.no_credit)
    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="trv_"))
    t0 = time.time()
    try:
        render(D, work, out)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    cap = caption(D, cfg, args.period)
    out.with_suffix(".txt").write_text(cap + "\n", encoding="utf-8")
    print(f"[VIDEO] {out} ({out.stat().st_size / 1e6:.1f} MB, {D['DUR']:.1f} s) in {(time.time() - t0) / 60:.1f} min")
    print("[CAPTION]\n" + cap)


if __name__ == "__main__":
    main()
