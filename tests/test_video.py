"""Offline tests (no network). Unit checks always run; the render test runs only when ffmpeg and
playwright are installed:  python3 tests/test_video.py"""
import random
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import make_video as V  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def fake_1m(session, symbol, start_ms, end_ms):
    random.seed(symbol)
    out, p, t = {}, 0.2460, start_ms
    while t <= end_ms:
        c = p * (1 + random.gauss(-0.0004, 0.0015))
        out[t] = [p, max(p, c) * 1.0006, min(p, c) * 0.9994, c]
        p, t = c, t + V.MIN_MS
    return out


def test_load_and_pick():
    trades = V.load_trades(ROOT / "examples" / "trades_example.csv")
    assert len(trades) == 1 and trades[0]["side"] == "short" and len(trades[0]["entries"]) == 5
    a = dict(trades[0], roi=-20.0, symbol="LOSSUSDT")
    b = dict(trades[0], roi=3.0, symbol="SMALLUSDT")
    picked = V.pick(trades + [a, b], 2)
    assert {t["symbol"] for t in picked} == {"LOSSUSDT", "SOONUSDT"}      # the loss is always kept


def test_render_offline(out="/tmp/trv_test/video.mp4"):
    if not shutil.which("ffmpeg"):
        print("skip render: no ffmpeg")
        return
    try:
        import playwright  # noqa: F401
    except ImportError:
        print("skip render: no playwright")
        return
    V.get_1m = fake_1m
    sys.argv = ["x", str(ROOT / "examples" / "trades_example.csv"), "--config",
                str(ROOT / "examples" / "config_example.json"), "--out", out]
    V.main()
    assert Path(out).stat().st_size > 100_000
    assert len(Path(out).with_suffix(".txt").read_text()) <= 281


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
