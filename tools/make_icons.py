"""Regenerate every TRADER icon from the vector art defined below (no Pillow needed).

Usage: python tools/make_icons.py [--preview DIR] [--edge PATH]

Writes
  web/icons/icon.svg              app icon: rounded dark square, three rising candles, blue trend line
  web/icons/favicon.svg           the same mark redrawn on a 16 px grid (sharp in browser tabs)
  web/icons/icon-192.png, icon-512.png    manifest icons, purpose "any" (transparent corners)
  web/icons/maskable-512.png      purpose "maskable": full-bleed background, art inside the 80% safe circle
  web/icons/apple-touch-icon.png  180x180, opaque (iOS rounds the corners itself)
  web/icons/favicon-32.png        PNG favicon for browsers without SVG favicons
  launcher/trader.ico             16/24/32/48/64/128/256 entries (PNG-in-ICO) for the Windows shortcuts

Every bitmap is rasterised by headless Microsoft Edge at its exact final size (vector art drawn
at the target size stays sharper than any downscale). The screenshots are checked and re-encoded
by the small PNG codec below (stdlib zlib/struct), so the output does not depend on Edge's encoder.
--preview DIR also writes DIR/icons-preview.html (+ a screenshot of it) to eyeball the results.

web/login.html and web/404.html inline the same art (they may not load protected files); when the
art changes, paste the new icon.svg shapes there too (web/tests/sw.test.mjs fails until they match).
"""
from __future__ import annotations

import argparse
import base64
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT / "web" / "icons"
ICO = ROOT / "launcher" / "trader.ico"

BG = "#0b0f14"
RED = "#ef5350"
GREEN = "#26a69a"
BLUE = "#2962ff"

# ---- artwork ------------------------------------------------------------------------------------

# 512 px canvas. Candles: (centre x, wick top, wick bottom, body top, body bottom, colour);
# a red candle then two green ones, each higher than the last, above a rising trend line.
CANDLES = [
    (160, 196, 362, 234, 330, RED),
    (256, 146, 316, 178, 284, GREEN),
    (352, 90, 260, 118, 226, GREEN),
]
BODY_W = 74
BODY_R = 12
WICK_W = 20
TREND = ((92, 418), (420, 296))
TREND_W = 16


def art_points(scale: float = 1.0, centre: tuple[float, float] | None = None) -> list[tuple[float, float, float]]:
    """Extreme points of the art as (x, y, cap radius); scaled about `centre` onto the canvas centre."""
    pts = []
    (x1, y1), (x2, y2) = TREND
    pts += [(x1, y1, TREND_W / 2), (x2, y2, TREND_W / 2)]
    for cx, wt, wb, bt, bb, _ in CANDLES:
        pts += [(cx, wt, WICK_W / 2), (cx, wb, WICK_W / 2)]
        for x in (cx - BODY_W / 2, cx + BODY_W / 2):
            pts += [(x, bt, 0), (x, bb, 0)]
    if centre is None:
        return pts
    ax, ay = centre
    return [(256 + (x - ax) * scale, 256 + (y - ay) * scale, r * scale) for x, y, r in pts]


def art_centre() -> tuple[float, float]:
    """Centre of the art's bounding box (caps included)."""
    pts = art_points()
    xs = [x - r for x, _, r in pts] + [x + r for x, _, r in pts]
    ys = [y - r for _, y, r in pts] + [y + r for _, y, r in pts]
    return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2


def _mark(transform: str = "") -> str:
    """Candles + trend line for the 512 canvas, optionally wrapped in a transform."""
    (x1, y1), (x2, y2) = TREND
    parts = [f'<path d="M{x1} {y1} {x2} {y2}" stroke="{BLUE}" stroke-width="{TREND_W}" stroke-linecap="round"/>']
    for cx, wt, wb, bt, bb, col in CANDLES:
        parts.append(f'<path d="M{cx} {wt}V{wb}" stroke="{col}" stroke-width="{WICK_W}" stroke-linecap="round"/>')
        parts.append(f'<rect x="{cx - BODY_W // 2}" y="{bt}" width="{BODY_W}" height="{bb - bt}" rx="{BODY_R}" fill="{col}"/>')
    if transform:
        return f'<g transform="{transform}">\n' + "".join(f"  {p}\n" for p in parts) + "</g>"
    return "\n".join(parts)


def _svg(view: int, inner: str, title: bool = True) -> str:
    t = "<title>TRADER</title>\n" if title else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {view} {view}" width="{view}" height="{view}">\n'
            f"{t}{inner}\n</svg>\n")


def icon_svg() -> str:
    """Purpose "any": rounded square with transparent corners, hairline edge so it reads on black."""
    return _svg(512, "\n".join([
        f'<rect width="512" height="512" rx="112" fill="{BG}"/>',
        '<rect x="4" y="4" width="504" height="504" rx="108" fill="none" stroke="#ffffff" stroke-opacity=".09" stroke-width="8"/>',
        _mark(),
    ]))


def full_bleed_svg(scale: float) -> str:
    """Square background to the edges (maskable / Apple): the platform cuts the shape itself.
    The art is scaled about its own centre and placed on the canvas centre."""
    ax, ay = art_centre()
    t = f"translate(256 256) scale({scale:g}) translate({-ax:g} {-ay:g})"
    return _svg(512, "\n".join([f'<rect width="512" height="512" fill="{BG}"/>', _mark(t)]), title=False)


# Small sizes are redrawn on whole-pixel grids: 1 px wicks centred on 3 px (or 5 px) bodies.
_CANDLES_16 = [
    f'<rect x="3" y="5" width="1" height="7" fill="{RED}"/>',
    f'<rect x="2" y="6" width="3" height="5" fill="{RED}"/>',
    f'<rect x="7" y="3" width="1" height="7" fill="{GREEN}"/>',
    f'<rect x="6" y="4" width="3" height="4" fill="{GREEN}"/>',
    f'<rect x="11" y="1" width="1" height="7" fill="{GREEN}"/>',
    f'<rect x="10" y="2" width="3" height="4" fill="{GREEN}"/>',
]


def favicon_svg() -> str:
    """16 px grid (sharp at 16 and 32 px; the smooth trend line also holds up at 20-24 px tabs)."""
    return _svg(16, "\n".join([
        f'<rect width="16" height="16" rx="3.5" fill="{BG}"/>',
        f'<path d="M2 14.5 14.2 11.2" stroke="{BLUE}" stroke-width="1" stroke-linecap="round"/>',
        *_CANDLES_16,
    ]))


def pixel16_svg() -> str:
    """The 16 px ICO entry: like the favicon, with the trend line drawn as crisp 1 px steps."""
    return _svg(16, "\n".join([
        f'<rect width="16" height="16" rx="3.5" fill="{BG}"/>',
        f'<path d="M1 14h4v1H1zM5 13h4v1H5zM9 12h4v1H9zM13 11h2v1h-2z" fill="{BLUE}"/>',
        *_CANDLES_16,
    ]), title=False)


def small24_svg() -> str:
    """24 px grid for the 24 px ICO entry (Windows small icons / taskbar at 100 %), doubled for 48."""
    return _svg(24, "\n".join([
        f'<rect width="24" height="24" rx="5" fill="{BG}"/>',
        f'<path d="M3 21 21 15.6" stroke="{BLUE}" stroke-width="1.3" stroke-linecap="round"/>',
        f'<rect x="6" y="8" width="1" height="10" fill="{RED}"/>',
        f'<rect x="4" y="10" width="5" height="6" rx=".5" fill="{RED}"/>',
        f'<rect x="12" y="5" width="1" height="10" fill="{GREEN}"/>',
        f'<rect x="10" y="7" width="5" height="6" rx=".5" fill="{GREEN}"/>',
        f'<rect x="18" y="2" width="1" height="10" fill="{GREEN}"/>',
        f'<rect x="16" y="4" width="5" height="5" rx=".5" fill="{GREEN}"/>',
    ]), title=False)


# Maskable: launchers crop to any shape inside the safe circle (radius 40 % = 204.8 px), so the
# art is shrunk until its farthest point fits (check_safe_zone verifies it on every run).
# iOS only rounds the corners, so the Apple icon keeps the art larger.
MASKABLE_SCALE = 0.82
APPLE_SCALE = 0.9

# (output, svg source, pixel size, opaque)
PNGS = [
    ("icon-512.png", icon_svg, 512, False),
    ("icon-192.png", icon_svg, 192, False),
    ("maskable-512.png", lambda: full_bleed_svg(MASKABLE_SCALE), 512, True),
    ("apple-touch-icon.png", lambda: full_bleed_svg(APPLE_SCALE), 180, True),
    ("favicon-32.png", favicon_svg, 32, False),
]
# ICO entries: small sizes use the pixel-grid drawings (48 = the 24 px grid doubled), larger the full art.
ICO_SIZES = [(16, pixel16_svg), (24, small24_svg), (32, favicon_svg), (48, small24_svg),
             (64, icon_svg), (128, icon_svg), (256, icon_svg)]

# ---- PNG codec (8-bit RGB/RGBA, non-interlaced) -------------------------------------------------

SIG = b"\x89PNG\r\n\x1a\n"


def read_png(data: bytes) -> tuple[int, int, bytes]:
    """Decode an 8-bit RGB/RGBA PNG -> (width, height, RGBA bytes)."""
    if data[:8] != SIG:
        raise ValueError("not a PNG file")
    pos, idat, ihdr = 8, [], None
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        pos += 12 + n
        if kind == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            break
    if ihdr is None:
        raise ValueError("PNG without IHDR")
    w, h, depth, ctype, _, _, interlace = ihdr
    if depth != 8 or ctype not in (2, 6) or interlace:
        raise ValueError(f"unsupported PNG (depth {depth}, colour type {ctype}, interlace {interlace})")
    bpp = 4 if ctype == 6 else 3
    stride = w * bpp
    raw = zlib.decompress(b"".join(idat))
    if len(raw) != h * (stride + 1):
        raise ValueError("truncated PNG data")
    out = bytearray()
    prev = bytearray(stride)
    p = 0
    for _ in range(h):
        f = raw[p]
        row = bytearray(raw[p + 1:p + 1 + stride])
        p += 1 + stride
        if f == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 255
        elif f == 2:
            row = bytearray((a + b) & 255 for a, b in zip(row, prev))
        elif f == 3:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 255
        elif f == 4:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                row[i] = (row[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        elif f != 0:
            raise ValueError(f"bad PNG filter {f}")
        out += row
        prev = row
    if bpp == 3:
        rgba = bytearray(w * h * 4)
        rgba[0::4], rgba[1::4], rgba[2::4] = out[0::3], out[1::3], out[2::3]
        rgba[3::4] = b"\xff" * (w * h)
        out = rgba
    return w, h, bytes(out)


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def encode_png(w: int, h: int, rgba: bytes, alpha: bool = True) -> bytes:
    """RGBA bytes -> PNG (RGBA, or RGB when alpha=False), per-row filter picked by the usual heuristic."""
    if alpha:
        data, bpp = rgba, 4
    else:
        rgb = bytearray(w * h * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = rgba[0::4], rgba[1::4], rgba[2::4]
        data, bpp = bytes(rgb), 3
    stride = w * bpp
    zero = bytes(stride)
    prev = zero
    rows = []
    for y in range(h):
        row = data[y * stride:(y + 1) * stride]
        left = zero[:bpp] + row[:-bpp]
        upleft = zero[:bpp] + prev[:-bpp]
        cands = [
            (0, row),
            (1, bytes((x - a) & 255 for x, a in zip(row, left))),
            (2, bytes((x - b) & 255 for x, b in zip(row, prev))),
            (3, bytes((x - ((a + b) >> 1)) & 255 for x, a, b in zip(row, left, prev))),
        ]
        paeth = bytearray(stride)
        for i, (x, a, b, c) in enumerate(zip(row, left, prev, upleft)):
            pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
            paeth[i] = (x - (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        cands.append((4, bytes(paeth)))
        f, best = min(cands, key=lambda c: sum(v if v < 128 else 256 - v for v in c[1]))
        rows.append(bytes([f]) + best)
        prev = row
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6 if alpha else 2, 0, 0, 0)
    return SIG + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + _chunk(b"IEND", b"")


def png_size(data: bytes) -> tuple[int, int]:
    if data[:8] != SIG or data[12:16] != b"IHDR":
        raise ValueError("not a PNG file")
    return struct.unpack(">II", data[16:24])


# ---- ICO (PNG-compressed entries, Windows Vista and later) --------------------------------------

def encode_ico(entries: list[tuple[int, bytes]]) -> bytes:
    entries = sorted(entries)
    head = struct.pack("<HHH", 0, 1, len(entries))
    offset = 6 + 16 * len(entries)
    dirs, blobs = [], []
    for size, png in entries:
        if png_size(png) != (size, size):
            raise ValueError(f"ICO entry {size}: PNG is {png_size(png)}")
        dim = 0 if size >= 256 else size  # 0 means 256
        dirs.append(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset))
        offset += len(png)
        blobs.append(png)
    return head + b"".join(dirs) + b"".join(blobs)


def read_ico(data: bytes) -> list[tuple[int, bytes]]:
    _, kind, count = struct.unpack("<HHH", data[:6])
    if kind != 1:
        raise ValueError("not an icon file")
    out = []
    for i in range(count):
        w, h, _, _, planes, bits, size, offset = struct.unpack("<BBBBHHII", data[6 + 16 * i:22 + 16 * i])
        out.append((w or 256, data[offset:offset + size]))
    return out


# ---- rendering with headless Edge -----------------------------------------------------------------

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/usr/bin/microsoft-edge",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
]


def find_browser(explicit: str | None) -> str:
    for cand in [explicit, os.environ.get("TRADER_EDGE"), *EDGE_CANDIDATES]:
        if cand and Path(cand).is_file():
            return cand
    raise SystemExit("Microsoft Edge (or Chrome) not found; pass --edge PATH")


def _kill_tree(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        proc.kill()
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        pass


PROFILE_PREFIX = "trader-icons-profile-"


def kill_browsers_using(marker: str) -> None:
    """Kill every browser process whose command line contains `marker` (a unique profile folder
    name). Headless Edge leaves crash-handler, GPU and utility processes running after the main
    process is gone; they hold files in the profile, so it could not be deleted."""
    if os.name == "nt":
        needle = marker.replace("'", "''")
        script = ("Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' OR Name='chrome.exe'\" | "
                  f"Where-Object {{ $_.CommandLine -and $_.CommandLine.Contains('{needle}') }} | "
                  "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
        try:
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        subprocess.run(["pkill", "-f", marker], capture_output=True)


def remove_profile(profile: Path) -> None:
    """Kill what still uses a browser profile, then delete it (retrying while handles close)."""
    kill_browsers_using(profile.name)
    for _ in range(20):
        shutil.rmtree(profile, ignore_errors=True)
        if not profile.exists():
            return
        time.sleep(0.25)


def screenshot(browser: str, page: Path, shot: Path, width: int, height: int, tmp: Path) -> bytes:
    """Headless screenshot of a local page at an exact window size -> PNG bytes.

    Headless Edge sometimes writes the file and then never exits; once the file has been there
    for a moment the process tree is killed. One retry covers a rare empty/broken file. Every
    process started for the profile is killed before the profile is deleted.
    """
    for attempt in range(2):
        shot.unlink(missing_ok=True)
        profile = Path(tempfile.mkdtemp(prefix=PROFILE_PREFIX, dir=tmp))
        args = [browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                "--no-default-browser-check", "--disable-extensions", "--force-device-scale-factor=1",
                "--force-color-profile=srgb", "--default-background-color=00000000",
                f"--user-data-dir={profile}", f"--window-size={width},{height}",
                f"--screenshot={shot}", page.as_uri()]
        proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 60
        seen = None
        while time.monotonic() < deadline and proc.poll() is None:
            if shot.exists() and shot.stat().st_size > 0:
                seen = seen or time.monotonic()
                if time.monotonic() - seen > 2.5:
                    break
            time.sleep(0.1)
        if proc.poll() is None:
            _kill_tree(proc)
        remove_profile(profile)
        try:
            data = shot.read_bytes()
            if png_size(data) == (width, height):
                read_png(data)  # fully decodable
                return data
        except (OSError, ValueError, zlib.error):
            pass
        print(f"  retrying {shot.name} (attempt {attempt + 1} failed)")
    raise RuntimeError(f"headless browser did not produce {shot}")


def render(browser: str, svg: str, size: int, tmp: Path) -> bytes:
    """Rasterise SVG markup at size x size -> RGBA bytes (transparent where the art is)."""
    page = tmp / f"render-{size}.html"
    page.write_text(
        "<!doctype html><html><head><meta charset='utf-8'><style>"
        "html,body{margin:0;background:transparent;overflow:hidden}"
        f"svg{{display:block;width:{size}px;height:{size}px}}"
        "</style></head><body>" + svg + "</body></html>", "utf-8")
    w, h, px = read_png(screenshot(browser, page, tmp / f"render-{size}.png", size, size, tmp))
    assert (w, h) == (size, size)
    return px


def flatten(rgba: bytes, colour: str) -> bytes:
    """Composite RGBA (straight alpha) onto an opaque colour -> RGBA with alpha 255."""
    bg = [int(colour[i:i + 2], 16) for i in (1, 3, 5)]
    out = bytearray(rgba)
    for i in range(0, len(out), 4):
        a = out[i + 3]
        if a != 255:
            for k in range(3):
                out[i + k] = (out[i + k] * a + bg[k] * (255 - a) + 127) // 255
            out[i + 3] = 255
    return bytes(out)


# ---- checks ---------------------------------------------------------------------------------------

def check_safe_zone(scale: float) -> float:
    """Largest distance of the maskable art from the centre; must stay inside the 40 % radius."""
    reach = max(((x - 256) ** 2 + (y - 256) ** 2) ** 0.5 + r for x, y, r in art_points(scale, art_centre()))
    if reach > 0.4 * 512:
        raise AssertionError(f"maskable art reaches {reach:.1f} px from the centre (> 204.8)")
    return reach


def alpha_at(px: bytes, size: int, x: int, y: int) -> int:
    return px[(y * size + x) * 4 + 3]


def check_png(name: str, data: bytes, size: int, opaque: bool) -> None:
    w, h, px = read_png(data)
    if (w, h) != (size, size):
        raise AssertionError(f"{name}: {w}x{h}, expected {size}x{size}")
    corner = alpha_at(px, size, 0, 0)
    centre = alpha_at(px, size, size // 2, size // 2)
    if opaque and min(px[3::4]) != 255:
        raise AssertionError(f"{name}: should be fully opaque")
    if not opaque and corner > 16:  # rounded corner: at most a trace of anti-aliasing
        raise AssertionError(f"{name}: corner should be transparent (alpha {corner})")
    if centre != 255:
        raise AssertionError(f"{name}: centre should be opaque")


# ---- preview --------------------------------------------------------------------------------------

def write_preview(browser: str, out_dir: Path, tmp: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {}
    for name in ["icon-512.png", "icon-192.png", "maskable-512.png", "apple-touch-icon.png", "favicon-32.png"]:
        files[name] = "data:image/png;base64," + base64.b64encode((ICONS / name).read_bytes()).decode()
    ico = read_ico(ICO.read_bytes())
    for size, png in ico:
        files[f"ico-{size}"] = "data:image/png;base64," + base64.b64encode(png).decode()
    svg_uri = lambda p: "data:image/svg+xml;base64," + base64.b64encode((ICONS / p).read_bytes()).decode()

    def tile(label, src, size, bg, zoom=1, extra=""):
        style = f"width:{size * zoom}px;height:{size * zoom}px" + (";image-rendering:pixelated" if zoom > 1 else "")
        return (f'<figure style="background:{bg}"><div class="fr">{extra}<img src="{src}" style="{style}"></div>'
                f"<figcaption>{label}</figcaption></figure>")

    mask = '<span class="safe"></span>'
    rows = []
    rows.append("".join([
        tile("icon-192 on black", files["icon-192.png"], 192, "#000"),
        tile("icon-192 on light", files["icon-192.png"], 192, "#f1f3f5"),
        tile("maskable 512 @ 0.375 + safe zone", files["maskable-512.png"], 192, "#202124", 1, mask),
        tile("maskable, circle crop", files["maskable-512.png"], 192, "#202124", 1, '<span class="circ"></span>'),
        tile("apple-touch 180", files["apple-touch-icon.png"], 180, "#f1f3f5", 1, '<span class="ios"></span>'),
    ]))
    rows.append("".join([tile(f"ICO {s} (x{z})", files[f"ico-{s}"], s, bg, z)
                         for s, z, bg in [(16, 8, "#202124"), (24, 6, "#202124"), (32, 4, "#202124"),
                                          (48, 3, "#202124"), (64, 2, "#202124")]]))
    rows.append("".join([tile(f"ICO {s}", files[f"ico-{s}"], s, bg) for s, bg in
                         [(16, "#202124"), (24, "#202124"), (32, "#202124"), (48, "#202124"), (64, "#202124"),
                          (128, "#202124"), (256, "#202124")]]
                        + [tile("favicon-32", files["favicon-32.png"], 32, "#f1f3f5"),
                           tile("favicon.svg 16", svg_uri("favicon.svg"), 16, "#f1f3f5"),
                           tile("icon.svg 64", svg_uri("icon.svg"), 64, "#f1f3f5")]))
    html = ("<!doctype html><html><head><meta charset='utf-8'><title>TRADER icons</title><style>"
            "body{margin:0;padding:16px;background:#2b2f36;font:12px system-ui;color:#d6dbe3}"
            ".row{display:flex;flex-wrap:wrap;gap:12px;align-items:flex-end;margin-bottom:12px}"
            "figure{margin:0;padding:10px;border-radius:8px}figcaption{margin-top:6px;color:#8a93a3}"
            ".fr{position:relative;line-height:0}img{display:block}"
            ".fr .safe{position:absolute;left:19.2px;top:19.2px;width:153.6px;height:153.6px;border-radius:50%;"
            "box-shadow:0 0 0 1px rgba(255,255,0,.7)}"
            ".fr .circ{position:absolute;inset:0;border-radius:50%;box-shadow:0 0 0 60px #202124}"
            ".fr .ios{position:absolute;inset:-1px;border-radius:40px;box-shadow:0 0 0 30px #f1f3f5}"
            "figure{overflow:hidden}"
            "</style></head><body>"
            + "".join(f'<div class="row">{r}</div>' for r in rows) + "</body></html>")
    page = out_dir / "icons-preview.html"
    page.write_text(html, "utf-8")
    shot = out_dir / "icons-preview.png"
    shot.write_bytes(screenshot(browser, page, tmp / "preview.png", 1280, 860, tmp))
    return shot


# ---- main -----------------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--preview", type=Path, help="also write an HTML preview (+ screenshot) into this folder")
    ap.add_argument("--edge", help="path to msedge.exe / chrome")
    args = ap.parse_args(argv)
    browser = find_browser(args.edge)
    reach = check_safe_zone(MASKABLE_SCALE)
    print(f"maskable art reaches {reach:.1f} px of the 204.8 px safe radius")

    ICONS.mkdir(parents=True, exist_ok=True)
    (ICONS / "icon.svg").write_text(icon_svg(), "utf-8", newline="\n")
    (ICONS / "favicon.svg").write_text(favicon_svg(), "utf-8", newline="\n")

    # ignore_cleanup_errors: a file still locked by a dying browser process never fails the run.
    with tempfile.TemporaryDirectory(prefix="trader-icons-", ignore_cleanup_errors=True) as t:
        tmp = Path(t)
        try:
            write_all(browser, tmp, args.preview)
        finally:
            kill_browsers_using(tmp.name)  # anything left by any profile, before the folder goes
    return 0


def write_all(browser: str, tmp: Path, preview: Path | None) -> None:
    """Render and write every PNG, the ICO and (optionally) the preview."""
    for name, src, size, opaque in PNGS:
        px = render(browser, src(), size, tmp)
        if opaque:  # no alpha channel at all: flatten onto the background colour
            px = flatten(px, BG)
        data = encode_png(size, size, px, alpha=not opaque)
        check_png(name, data, size, opaque)
        (ICONS / name).write_bytes(data)
        print(f"wrote web/icons/{name} ({size}x{size}, {len(data)} bytes)")

    entries = []
    for size, src in ICO_SIZES:
        data = encode_png(size, size, render(browser, src(), size, tmp))
        check_png(f"ico-{size}", data, size, False)
        entries.append((size, data))
    ico = encode_ico(entries)
    ICO.parent.mkdir(parents=True, exist_ok=True)
    ICO.write_bytes(ico)
    sizes = [s for s, _ in read_ico(ico)]
    print(f"wrote launcher/trader.ico ({', '.join(map(str, sizes))}; {len(ico)} bytes)")

    if preview:
        print(f"preview: {write_preview(browser, preview, tmp)}")


if __name__ == "__main__":
    sys.exit(main())
