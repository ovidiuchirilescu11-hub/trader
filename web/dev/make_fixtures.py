"""Schema-v1 fixture generator for web development (fake data, real shapes).

Usage: .venv/Scripts/python.exe web/dev/make_fixtures.py
Writes web/data/latest.json, web/data/inst/<slug>.json and var/live.json.

The earnings fields follow the generation date D (Europe/Bucharest): a row with the `earnings` flag has its
results at D + 5 (the flag says „în 5 zile”), any other stock at D + 40, both checked; the other classes are
unknown (null, false). ^GSPC is a CUMPĂRĂ with a plan, for the screenshot of an index bought through an ETF.
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "web" / "data"
VAR = ROOT / "var"

INSTRUMENTS = [
    ("NVDA", "Nvidia", "stock_us", "US", "USD", 138.0), ("AAPL", "Apple", "stock_us", "US", "USD", 345.0),
    ("MSFT", "Microsoft", "stock_us", "US", "USD", 520.0), ("AMZN", "Amazon", "stock_us", "US", "USD", 240.0),
    ("TSLA", "Tesla", "stock_us", "US", "USD", 410.0), ("JPM", "JPMorgan Chase", "stock_us", "US", "USD", 310.0),
    ("XOM", "Exxon Mobil", "stock_us", "US", "USD", 118.0), ("KO", "Coca-Cola", "stock_us", "US", "USD", 72.0),
    ("SAP.DE", "SAP", "stock_eu", "XETRA", "EUR", 190.0), ("SIE.DE", "Siemens", "stock_eu", "XETRA", "EUR", 266.0),
    ("ASML.AS", "ASML Holding", "stock_eu", "AMS", "EUR", 1225.0), ("MC.PA", "LVMH", "stock_eu", "PAR", "EUR", 397.0),
    ("SHEL.L", "Shell", "stock_eu", "LSE", "GBp", 2650.0), ("NESN.SW", "Nestlé", "stock_eu", "SIX", "CHF", 78.0),
    ("TLV.RO", "Banca Transilvania", "stock_ro", "BVB", "RON", 36.5), ("SNP.RO", "OMV Petrom", "stock_ro", "BVB", "RON", 1.33),
    ("H2O.RO", "Hidroelectrica", "stock_ro", "BVB", "RON", 190.0),
    ("VWCE.DE", "Vanguard FTSE All-World", "etf", "XETRA", "EUR", 167.6), ("CSPX.L", "iShares Core S&P 500", "etf", "LSE", "USD", 787.3),
    ("4GLD.DE", "Xetra-Gold (aur fizic)", "etf", "XETRA", "EUR", 111.3),
    ("^GSPC", "S&P 500", "index", "INDEX", "USD", 7297.0), ("^NDX", "Nasdaq 100", "index", "INDEX", "USD", 25800.0),
    ("^GDAXI", "DAX", "index", "INDEX", "EUR", 24100.0), ("^STOXX50E", "Euro Stoxx 50", "index", "INDEX", "EUR", 5650.0),
    ("^VIX", "VIX (frica pieței)", "index", "INDEX", "USD", 22.2), ("^TNX", "Randament obligațiuni SUA 10 ani", "index", "INDEX", "USD", 5.02),
    ("DX-Y.NYB", "Indicele dolarului", "index", "INDEX", "USD", 104.6),
    ("GC=F", "Aur", "commodity", "COMEX", "USD", 3784.0), ("CL=F", "Petrol WTI", "commodity", "NYMEX", "USD", 83.1),
    ("SI=F", "Argint", "commodity", "COMEX", "USD", 48.0),
    ("EURUSD=X", "EUR/USD", "forex", "FX", "USD", 1.087), ("EURRON=X", "EUR/RON", "forex", "FX", "RON", 5.347),
    ("USDJPY=X", "USD/JPY", "forex", "FX", "JPY", 151.2),
    ("BTC-USD", "Bitcoin", "crypto", "CRYPTO", "USD", 47270.0), ("ETH-USD", "Ethereum", "crypto", "CRYPTO", "USD", 1469.0),
    ("SOL-USD", "Solana", "crypto", "CRYPTO", "USD", 95.0), ("XRP-USD", "XRP", "crypto", "CRYPTO", "USD", 1.9),
    ("AMD", "Advanced Micro Devices", "stock_us", "US", "USD", 175.0), ("META", "Meta Platforms", "stock_us", "US", "USD", 690.0),
    ("ALV.DE", "Allianz", "stock_eu", "XETRA", "EUR", 372.0),
]
NOT_TRADABLE = {"index", "forex", "commodity"}
VERDICTS = {"B": "CUMPĂRĂ", "W": "AȘTEAPTĂ", "S": "VINDE", "N": "FĂRĂ ANALIZĂ"}
CONF = {"R": "ridicată", "M": "medie", "S": "scăzută", "": ""}
MARKETS = ["^GSPC", "^NDX", "^GDAXI", "^STOXX50E", "^VIX", "GC=F", "CL=F", "DX-Y.NYB", "EURUSD=X", "^TNX", "BTC-USD", "ETH-USD"]
REASONS = [
    ("cdl_engulfing_bull", "candles", "Engulfing de cumpărare"), ("support_bounce", "levels", "Respingere de pe suport"),
    ("macd_up", "trend", "MACD trece peste linia de semnal"), ("rsi_os_exit", "momentum", "RSI iese din zona de supravânzare (30)"),
    ("obv_up", "volume", "OBV: volumul începe să susțină creșterea"), ("div_rsi_bull", "divergences", "Divergență pozitivă RSI"),
    ("bos_up", "structure", "Rupere de structură în sus (BOS)"), ("squeeze_up", "volatility", "Ieșire în sus după comprimarea volatilității"),
]
AGAINST = [("rsi_ob_exit", "momentum", "RSI iese din zona de supracumpărare (70)"),
           ("cdl_shooting_star", "candles", "Stea căzătoare"), ("death_cross", "trend", "Death cross (SMA 50 sub SMA 200)")]


def slug(s: str) -> str:
    return s.replace("^", "IDX_").replace("=", "_")


def r6(x):
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return None
    return float(f"{x:.6g}")


def arr(s):
    return [r6(v) for v in np.asarray(s, dtype=float)]


def stats(rng, n=None):
    n = int(n if n is not None else rng.integers(8, 60))
    base = float(rng.uniform(0.48, 0.56))
    win_raw = float(np.clip(base + rng.normal(0.06, 0.05), 0.3, 0.85))
    win = (win_raw * n + 20 * base) / (n + 20)
    t = float(rng.normal(1.8, 0.9))
    label = "credibil" if (n / 10 >= 10 and t >= 2) else ("slab" if t >= 1 else "zgomot")
    return {"n": n, "n_eff": round(n / 10, 2), "win": round(win, 4), "win_raw": round(win_raw, 4), "base": round(base, 4),
            "edge": round(win - base, 4), "avg_ret": round(float(rng.normal(0.01, 0.01)), 4), "t": round(t, 2), "label": label}


def sentence(name, label, st, direction=1):
    word = "mai sus" if direction > 0 else "mai jos"
    n = st["n"]
    cases = "caz" if n == 1 else ("cazuri" if n < 20 else "de cazuri")
    return (f"Pe {name}, după „{label}”, prețul a fost {word} peste 10 zile în {round(st['win_raw'] * 100)}% "
            f"din {n} {cases} (de obicei: {round(st['base'] * 100)}%).")


def fmt_ro(x, d=1):
    return f"{x:,.{d}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def build(i, sym, name, cls, exch, cur, base_px, now, today: date):
    rng = np.random.default_rng(1000 + i)
    n = 400
    days = pd.bdate_range(end=pd.Timestamp("2026-12-04"), periods=n)
    vol = 0.03 if cls == "crypto" else (0.004 if cls == "forex" else 0.016)
    rets = rng.normal(0.0004, vol, n)
    close = base_px * np.exp(np.cumsum(rets) - np.sum(rets))
    open_ = np.concatenate([[close[0]], close[:-1]]) * (1 + rng.normal(0, vol / 4, n))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, vol / 2, n)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, vol / 2, n)))
    volume = (rng.integers(1_000_000, 5_000_000, n).astype(float) if cls not in ("forex", "index") else np.zeros(n))
    c = pd.Series(close)
    ema = lambda k: c.ewm(span=k, adjust=False).mean()
    mid, sd = c.rolling(20).mean(), c.rolling(20).std(ddof=0)
    delta = c.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta).clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    rsi = 100 - 100 / (1 + gain / loss)
    macd = ema(12) - ema(26)
    sig = macd.ewm(span=9, adjust=False).mean()
    tr = np.maximum(high - low, np.maximum(abs(high - np.roll(close, 1)), abs(low - np.roll(close, 1))))
    atr = float(pd.Series(tr).ewm(alpha=1 / 14, adjust=False).mean().iloc[-1])
    st_dir = np.where(close > ema(20).to_numpy(), 1, -1)
    st_line = np.where(st_dir > 0, close - 2.5 * atr, close + 2.5 * atr)
    t = [int(d.tz_localize("UTC").timestamp()) for d in days]
    last = float(close[-1])
    chg = float((close[-1] / close[-2] - 1) * 100)

    code = "N" if sym in ("SOL-USD",) else ["B", "W", "S", "W", "B"][i % 5]
    if sym == "^GSPC":
        code = "B"  # an index as a buy: the execution tips show its ETF proxy
    elif cls in NOT_TRADABLE and code == "B":
        code = "W"
    zones = [{"lo": r6(last - 2.2 * atr), "hi": r6(last - 1.6 * atr), "touches": 4, "kind": "S"},
             {"lo": r6(last - 5.0 * atr), "hi": r6(last - 4.3 * atr), "touches": 3, "kind": "S"},
             {"lo": r6(last + 3.4 * atr), "hi": r6(last + 4.0 * atr), "touches": 2, "kind": "R"},
             {"lo": r6(last + 7.0 * atr), "hi": r6(last + 7.6 * atr), "touches": 2, "kind": "R"}]
    lo_i, hi_i = int(np.argmin(close[-160:]) + n - 160), int(np.argmax(close[-160:]) + n - 160)
    a, b = sorted([lo_i, hi_i])
    direction = 1 if close[b] > close[a] else -1
    sp, ep = float(close[a]), float(close[b])
    span = ep - sp
    fib = {"start": [t[a], r6(sp)], "end": [t[b], r6(ep)], "dir": direction,
           "levels": {k: r6(ep - span * r) for k, r in [("23.6", .236), ("38.2", .382), ("50", .5), ("61.8", .618), ("78.6", .786)]}
           | {"127.2": r6(ep + span * .272), "161.8": r6(ep + span * .618)}}
    h_, l_, c_ = float(high[-6:-1].max()), float(low[-6:-1].min()), float(close[-2])
    p = (h_ + l_ + c_) / 3
    pivots = {"P": r6(p), "R1": r6(2 * p - l_), "S1": r6(2 * p - h_), "R2": r6(p + h_ - l_), "S2": r6(p - h_ + l_),
              "R3": r6(h_ + 2 * (p - l_)), "S3": r6(l_ - 2 * (h_ - p))}
    for k, f in [(1, 12), (2, 6), (3, 4), (4, 2)]:
        pivots[f"CR{k}"] = r6(c_ + (h_ - l_) * 1.1 / f)
        pivots[f"CS{k}"] = r6(c_ - (h_ - l_) * 1.1 / f)
    prior = {"pdh": r6(high[-2]), "pdl": r6(low[-2]), "pdc": r6(close[-2]), "pwh": r6(high[-10:-5].max()), "pwl": r6(low[-10:-5].min()),
             "pwc": r6(close[-6]), "pmh": r6(high[-45:-22].max()), "pml": r6(low[-45:-22].min()), "pmc": r6(close[-23]),
             "h52": r6(high[-253:-1].max()), "l52": r6(low[-253:-1].min()),
             "round_above": r6(math.ceil(last / 10) * 10), "round_below": r6(math.floor(last / 10) * 10)}
    markers = [{"t": t[j], "kind": "candle", "id": "engulfing_bull" if j % 2 else "hammer",
                "label": "Engulfing de cumpărare" if j % 2 else "Ciocan", "dir": 1} for j in (n - 1, n - 37, n - 90)]
    markers += [{"t": t[n - 60], "kind": "candle", "id": "shooting_star", "label": "Stea căzătoare", "dir": -1},
                {"t": t[n - 25], "kind": "structure", "id": "bos_up", "label": "Rupere de structură în sus (BOS)", "dir": 1},
                {"t": t[n - 14], "kind": "divergence", "id": "div_rsi_bull", "label": "Divergență pozitivă RSI", "dir": 1}]
    figures = []
    if i % 3 == 0:
        k1, k2, k3 = n - 70, n - 50, n - 30
        figures.append({"kind": "double_bottom", "name_ro": "Dublu fund", "dir": 1, "state": "confirmed",
                        "points": [[t[k1], r6(low[k1])], [t[k2], r6(high[k2])], [t[k3], r6(low[k3])]],
                        "neckline": [t[k1], r6(high[k2]), t[n - 10], r6(high[k2])], "line2": None,
                        "target": r6(high[k2] * 1.08)})
    if sym == "TSLA":  # a forming symmetric triangle; both boundaries run a week past the last bar
        k0, k1 = n - 45, n - 1
        mid0, mid1, w0, w1 = float(close[k0]), float(close[k1]), 4.0 * atr, 1.2 * atr
        t_end = t[k1] + 7 * 86400
        up = lambda x: mid0 + w0 / 2 + (mid1 + w1 / 2 - mid0 - w0 / 2) * (x - t[k0]) / (t[k1] - t[k0])
        dn = lambda x: mid0 - w0 / 2 + (mid1 - w1 / 2 - mid0 + w0 / 2) * (x - t[k0]) / (t[k1] - t[k0])
        piv = [k0 + 8 * j for j in range(6)]  # touches alternate: upper, lower, upper, ...
        figures.append({"kind": "tri_sym", "name_ro": "Triunghi simetric", "dir": 0, "state": "forming",
                        "points": [[t[k], r6(up(t[k]) if j % 2 == 0 else dn(t[k]))] for j, k in enumerate(piv)],
                        "neckline": [t[k0], r6(up(t[k0])), t_end, r6(up(t_end))],
                        "line2": [t[k0], r6(dn(t[k0])), t_end, r6(dn(t_end))], "target": None})
    divergences = [{"kind": "div_rsi_bull", "label_ro": "Divergență pozitivă RSI", "a": [t[n - 40], r6(low[n - 40])],
                    "b": [t[n - 14], r6(low[n - 14])]}]

    reasons_for, reasons_against = [], []
    if code in ("B", "W", "S"):
        sign = -1 if code == "S" else 1
        picks = REASONS if sign > 0 else AGAINST
        for sid, fam, lab in picks[: 4 if code == "B" else 2]:
            st = stats(rng)
            reasons_for.append({"signal_id": sid, "family": fam, "direction": sign, "value": round(sign * st["edge"] * 0.8, 4),
                                "label_ro": lab, "sentence": sentence(name, lab, st, sign), "stats": st})
        for sid, fam, lab in (AGAINST if sign > 0 else REASONS)[:1]:
            st = stats(rng)
            reasons_against.append({"signal_id": sid, "family": fam, "direction": -sign, "value": round(-sign * st["edge"] * 0.4, 4),
                                    "label_ro": lab, "sentence": sentence(name, lab, st, -sign), "stats": st})
    score = {"B": 70 + i % 25, "W": 45 + i % 15, "S": 20 + i % 12, "N": None}[code]
    conf = {"B": ["R", "M"][i % 2], "W": "S", "S": "M", "N": ""}[code]
    plan = None
    if code == "B":
        entry, stop = last, last - 2.0 * atr
        t1, t2 = float(zones[2]["lo"]), float(zones[3]["lo"])
        plan = {"entry": r6(entry), "entry_alt": r6(zones[0]["hi"]) if i % 2 else None, "stop": r6(stop), "t1": r6(t1), "t2": r6(t2),
                "rr1": round((t1 - entry) / (entry - stop), 2), "rr2": round((t2 - entry) / (entry - stop), 2),
                "risk_per_unit": r6(entry - stop), "currency": cur, "notes_ro": []}
    flags = []
    if code == "B" and i % 4 == 0 and cls.startswith("stock"):
        flags.append({"code": "earnings", "text_ro": "Rezultate financiare în 5 zile: prețul poate sări"})
    if code != "N" and atr / last > 0.05:  # the consultant's volatil rule
        flags.append({"code": "volatil", "text_ro": "Foarte volatil: mișcări zilnice mari"})
    if cls in NOT_TRADABLE:
        flags.append({"code": "not_tradable", "text_ro": "Doar pentru context: nu se cumpără direct"})
    if any(f["code"] == "earnings" for f in flags):     # the date agrees with the flag's „în 5 zile”
        earnings_date, earnings_checked = (today + timedelta(days=5)).isoformat(), True
    elif cls.startswith("stock"):
        earnings_date, earnings_checked = (today + timedelta(days=40)).isoformat(), True
    else:
        earnings_date, earnings_checked = None, False
    trend_word = {1: "trend în sus", -1: "trend în jos", 0: "trend lateral"}
    mtf = {"W": [1, 1, -1, 0][i % 4], "D": [1, -1, 1, 1][i % 4]}
    headline = ("Date insuficiente pentru analiză" if code == "N" else
                f"{reasons_for[0]['label_ro']} · {trend_word[mtf['W']]}" + (f" · risc/câștig 1:{fmt_ro(plan['rr1'])}" if plan else ""))
    advice = {"verdict": VERDICTS[code], "score": score, "confidence": CONF[conf],
              "total": round(sum(r["value"] for r in reasons_for + reasons_against), 4),
              "reasons_for": reasons_for, "reasons_against": reasons_against, "plan": plan,
              "sell_note_ro": (f"Dacă o ai: ieși sau strânge stop-ul la {fmt_ro(last - atr, 2)}. Nu o cumpăra acum." if code == "S" else None),
              "risk_flags": flags, "rank_value": round(score / 400, 4) if code == "B" else 0.0, "headline_ro": headline}
    signals = []
    if code != "N":
        for sid, fam, lab in REASONS + AGAINST:
            st = stats(rng)
            d = -1 if (sid, fam, lab) in AGAINST else 1
            signals.append({"id": sid, "family": fam, "dir": d, "label_ro": lab,
                            "active": any(r["signal_id"] == sid for r in reasons_for + reasons_against),
                            "last_seen": t[n - int(rng.integers(1, 120))], "sentence": sentence(name, lab, st, d), "stats": st})
    inst = {"schema": 1, "generated_at": now, "symbol": sym, "name": name, "class": cls, "currency": cur, "exchange": exch,
            "tradable": cls not in NOT_TRADABLE, "liquid": True, "last": r6(last), "chg_pct": round(chg, 2), "atr": r6(atr),
            "earnings_date": earnings_date, "earnings_checked": earnings_checked,
            "bars": {"t": t, "o": arr(open_), "h": arr(high), "l": arr(low), "c": arr(close), "v": arr(volume)},
            "overlays": {"ema20": arr(ema(20)), "ema50": arr(ema(50)), "ema200": arr(ema(200)), "bb_up": arr(mid + 2 * sd),
                         "bb_lo": arr(mid - 2 * sd), "st": arr(st_line), "st_dir": [int(x) for x in st_dir],
                         "ich_a": arr(ema(26).shift(26)), "ich_b": arr(c.rolling(52).mean().shift(26))},
            "panes": {"rsi": arr(rsi), "macd": arr(macd), "macd_signal": arr(sig), "macd_hist": arr(macd - sig)},
            "levels": {"zones": [] if code == "N" else zones, "fib": None if code == "N" else fib, "pivots": pivots, "prior": prior},
            "figures": [] if code == "N" else figures, "divergences": [] if code == "N" else divergences,
            "markers": [] if code == "N" else markers, "mtf": mtf, "advice": advice, "signals": signals}
    row = {"s": sym, "n": name, "c": cls, "x": exch, "cur": cur, "l": r6(last), "ch": round(chg, 2), "v": code, "sc": score,
           "cf": conf, "tr": cls not in NOT_TRADABLE, "lq": True, "sp": arr(close[-30:]), "d": "2026-12-04"}
    return inst, row, (plan, headline, [f["code"] for f in flags], round(atr / last * 100, 2), earnings_date, earnings_checked)


def main():
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    today = datetime.now(ZoneInfo("Europe/Bucharest")).date()
    (OUT / "inst").mkdir(parents=True, exist_ok=True)
    VAR.mkdir(parents=True, exist_ok=True)
    rows, tops = [], []
    for i, (sym, name, cls, exch, cur, px) in enumerate(INSTRUMENTS):
        inst, row, (plan, hl, flags, ap, ed, ek) = build(i, sym, name, cls, exch, cur, px, now, today)
        (OUT / "inst" / f"{slug(sym)}.json").write_text(json.dumps(inst, ensure_ascii=False, separators=(",", ":")), "utf-8")
        rows.append(row)
        if row["v"] == "B" and row["tr"]:
            tops.append({"s": sym, "n": name, "c": cls, "cur": cur, "v": "B", "sc": row["sc"], "cf": row["cf"], "l": row["l"],
                         "ch": row["ch"], "rr": plan["rr1"], "hl": hl,
                         "plan": {"e": plan["entry"], "ea": plan["entry_alt"], "s": plan["stop"], "t1": plan["t1"], "t2": plan["t2"]},
                         "flags": flags, "ap": ap, "ed": ed, "ek": ek})
    tops.sort(key=lambda x: -x["sc"])
    by = {r["s"]: r for r in rows}
    markets = [{"s": s, "n": by[s]["n"], "l": by[s]["l"], "ch": by[s]["ch"], "tr": 1 if by[s]["ch"] >= 0 else -1, "sp": by[s]["sp"]}
               for s in MARKETS]
    latest = {"schema": 1, "generated_at": now,
              "mood": {"level": "PRUDENȚĂ", "text_ro": "Piața e nervoasă: VIX peste 20 și Fed anunță dobânda mâine. Poziții mai mici până atunci.",
                       "drivers": ["S&P 500 −0,4% azi", "VIX 22,2", "Dolarul în creștere"]},
              "fx": {"EUR": 1.0, "USD": 1.087, "GBP": 0.86, "CHF": 0.94, "SEK": 11.3, "PLN": 4.25, "RON": 5.347, "NOK": 11.6},
              "markets": markets, "top": tops, "instruments": rows,
              "counts": {"total": len(rows), "analysed": sum(r["v"] != "N" for r in rows),
                         "buy": sum(r["v"] == "B" for r in rows), "sell": sum(r["v"] == "S" for r in rows)},
              "errors": {}}
    (OUT / "latest.json").write_text(json.dumps(latest, ensure_ascii=False, separators=(",", ":")), "utf-8")
    live = {"schema": 1, "updated_at": now, "radar": [], "market": [], "news": [], "calendar": [], "earnings": [], "mood": {}, "meta": {}}
    (VAR / "live.json").write_text(json.dumps(live, ensure_ascii=False), "utf-8")
    print(f"wrote {len(rows)} instruments, {len(tops)} top rows -> {OUT}")


if __name__ == "__main__":
    main()
