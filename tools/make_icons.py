"""Regenerate every TRADER icon from the art defined below (no Pillow needed).

The icon is the "T-triangle" monogram: a white T drawn as a hammer candle (the crossbar is the candle
body, the stem its long lower wick with a rounded tip; the hammer is the bullish-reversal candle the
app teaches), next to the green buy triangle that charts draw under a candle, on a dark tile. The T
and the triangle also read as "TA", for technical analysis.

Usage: python tools/make_icons.py [--preview DIR] [--edge PATH]

Writes
  web/icons/icon.svg              the app icon: the rounded tile, transparent corners
  web/icons/favicon.svg           the flat vector mark on the 16 px grid (crisp in 1x tabs, smooth at 2x/3x)
  web/icons/icon-192.png, icon-512.png          manifest "any": the rounded tile
  web/icons/maskable-192.png, maskable-512.png  manifest "maskable": full-bleed tile, the art inside
                                  the 80 % safe circle (the launcher cuts its own shape)
  web/icons/apple-touch-icon.png  180x180, opaque RGB, full-bleed (iOS rounds the corners itself)
  web/icons/favicon-32.png        PNG favicon: the hand-tuned 32 px frame (the same bytes as in the .ico)
  launcher/trader.ico             16/24/32/48 hand-tuned frames + 64/128/256 rounded tile (PNG-in-ICO),
                                  for the Windows shortcuts

The 16/24/32/48 px frames are hand-tuned pixel grids (tools/icon_grids.json, legend under "small
frames" below), drawn as whole-pixel rectangles and rendered at exactly their own size: never
resampled from the big art. They only ever become bitmaps. An SVG favicon is never pixel-hinted
(crispEdges shows stair steps on 2x screens), so favicon.svg is the vector mark.

Every bitmap is rasterised by headless Microsoft Edge at its exact final size, checked (the small
frames pixel by pixel against their grids, the maskable art against the safe circle) and re-encoded
by the small PNG codec below (stdlib zlib/struct), so the output does not depend on Edge's encoder.
Nothing is written until every file has been rendered and checked: a failing check leaves the icon
set as it was. A bitmap whose pixels the repo already holds keeps its bytes, because zlib builds pack
the same pixels differently (Python 3.14 on Windows has zlib-ng, the CI's 3.12 the classic zlib):
a second run, on any machine, rewrites only what looks different. --preview DIR also writes
DIR/icons-preview.html (+ a screenshot of it) to eyeball the results.

Three places inline the art instead of loading a file: web/login.html and web/404.html (the rounded
tile: icon.svg's gradients and shapes) and web/lib/icons.js LOGO (the mark alone: the T and the
triangle with their gradients, on the rail's --panel). When the art changes, paste it there too
(web/tests/sw.test.mjs fails until they match).
"""
from __future__ import annotations

import argparse
import base64
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT / "web" / "icons"
ICO = ROOT / "launcher" / "trader.ico"
GRIDS_FILE = ROOT / "tools" / "icon_grids.json"

# ---- palette: the app's tokens (web/styles.css) and colours derived from them -------------------


def hexrgb(h: str) -> tuple[int, int, int]:
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def mix(a: str, b: str, t: float) -> str:
    """Colour a blended towards b by t (sRGB, like CSS alpha compositing)."""
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(hexrgb(a), hexrgb(b)))


BG = "#0b0f14"                         # --bg: the tile
ACCENT = "#2962ff"                     # --accent
UP = "#26a69a"                         # --up: the buy triangle (the buy-marker green of the charts)
STRONG = "#ffffff"                     # --strong: the T
LIFT = mix(BG, ACCENT, 0.16)           # --accent-bg (accent at 16 %) over --bg: the tile's top glow
INK_TOP, INK_BOT = STRONG, "#e1e7ee"   # the T: white, a whisper darker at the wick tip (lit from above)
UP_TOP, UP_BOT = "#2ebaac", "#1e9288"  # the triangle: brighter top, deeper base; the midpoint is --up


def num(v: float) -> str:
    """A number for SVG: at most two decimals, no trailing zeros."""
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


# ---- the art on the 512 grid ----------------------------------------------------------------------
BAR = (79, 104, 351, 200)    # candle body = the T's crossbar (x0, y0, x1, y1)
BAR_R = 16
STEM_W = 64                  # lower wick = the T's stem, centred under the body
STEM_Y1 = 412                # wick tip: 4 px optical overshoot below the triangle's flat base
TRI_CX, TRI_BASE, TRI_APEX = 361, 408, 264   # equilateral (sharp-vertex geometry), then rounded
TRI_R = 15
TILE_R = 96                  # rounded tile: 18.75 %, the same ratio as the small frames' tiles
MASKABLE_SCALE = 0.84        # maskable: the art shrunk until it fits the 80 % safe circle
SAFE_R = 0.4 * 512           # radius of that circle (204.8)


def t_shape(bar, bar_r, stem_w, stem_y1, s=1.0, cx=256.0, cy=256.0) -> str:
    """The T as one seamless path: rounded body corners, semicircular wick tip (scaled about cx, cy)."""
    def P(x, y):
        return f"{num(cx + (x - cx) * s)} {num(cy + (y - cy) * s)}"
    x0, y0, x1, y1 = bar
    r, rs = bar_r * s, stem_w / 2 * s
    mid = (x0 + x1) / 2
    sx0, sx1 = mid - stem_w / 2, mid + stem_w / 2
    ty = stem_y1 - stem_w / 2
    return (f"M{P(x0 + bar_r, y0)}L{P(x1 - bar_r, y0)}A{num(r)} {num(r)} 0 0 1 {P(x1, y0 + bar_r)}"
            f"L{P(x1, y1 - bar_r)}A{num(r)} {num(r)} 0 0 1 {P(x1 - bar_r, y1)}L{P(sx1, y1)}L{P(sx1, ty)}"
            f"A{num(rs)} {num(rs)} 0 0 1 {P(sx0, ty)}L{P(sx0, y1)}L{P(x0 + bar_r, y1)}"
            f"A{num(r)} {num(r)} 0 0 1 {P(x0, y1 - bar_r)}L{P(x0, y0 + bar_r)}"
            f"A{num(r)} {num(r)} 0 0 1 {P(x0 + bar_r, y0)}Z")


def rounded_poly(verts, r) -> str:
    """Closed polygon whose corners are tangent arcs of radius r (edges stay on the same lines)."""
    n = len(verts)
    cuts = []
    for i in range(n):
        p0, p1, p2 = verts[i - 1], verts[i], verts[(i + 1) % n]
        u = (p0[0] - p1[0], p0[1] - p1[1])
        lu = math.hypot(*u)
        u = (u[0] / lu, u[1] / lu)
        v = (p2[0] - p1[0], p2[1] - p1[1])
        lv = math.hypot(*v)
        v = (v[0] / lv, v[1] / lv)
        d = r / math.tan(math.acos(max(-1, min(1, u[0] * v[0] + u[1] * v[1]))) / 2)
        cuts.append(((p1[0] + u[0] * d, p1[1] + u[1] * d), (p1[0] + v[0] * d, p1[1] + v[1] * d)))
    path = f"M{num(cuts[0][1][0])} {num(cuts[0][1][1])}"
    for i in range(1, n + 1):
        a, b = cuts[i % n]
        path += f"L{num(a[0])} {num(a[1])}A{num(r)} {num(r)} 0 0 1 {num(b[0])} {num(b[1])}"
    return path + "Z"


def tri_verts(cx=TRI_CX, base=TRI_BASE, apex=TRI_APEX):
    half = (base - apex) / math.sqrt(3)   # equilateral
    return [(cx, apex), (cx + half, base), (cx - half, base)]


def t_path(s: float = 1.0) -> str:
    return t_shape(BAR, BAR_R, STEM_W, STEM_Y1, s)


def tri_path(s: float = 1.0) -> str:
    return rounded_poly([(256 + (x - 256) * s, 256 + (y - 256) * s) for x, y in tri_verts()], TRI_R * s)


def extents(s: float = 1.0) -> tuple[float, float, float, float, float]:
    """Exact bounding box of the art scaled by s about the centre (x0, x1, y0, y1) and the distance
    of its farthest point from the centre."""
    T = lambda x, y: (256 + (x - 256) * s, 256 + (y - 256) * s)  # noqa: E731
    x0, y0, x1, y1 = BAR
    discs = [(T(cx, cy), BAR_R * s) for cx in (x0 + BAR_R, x1 - BAR_R) for cy in (y0 + BAR_R, y1 - BAR_R)]
    discs.append((T((x0 + x1) / 2, STEM_Y1 - STEM_W / 2), STEM_W / 2 * s))
    vs = tri_verts()
    gx, gy = sum(v[0] for v in vs) / 3, sum(v[1] for v in vs) / 3
    for vx, vy in vs:  # the corner arc's centre sits 2r from a 60-degree vertex, towards the centroid
        L = math.hypot(gx - vx, gy - vy)
        discs.append((T(vx + (gx - vx) / L * 2 * TRI_R, vy + (gy - vy) / L * 2 * TRI_R), TRI_R * s))
    bx0 = min(c[0] - r for c, r in discs)
    bx1 = max(c[0] + r for c, r in discs)
    by0 = min(c[1] - r for c, r in discs)
    by1 = max(c[1] + r for c, r in discs)
    far = max(math.hypot(c[0] - 256, c[1] - 256) + r for c, r in discs)
    return bx0, bx1, by0, by1, far


# Gradient id prefix per variant. The mark (lib/icons.js LOGO) shares icon.svg's ids, so its
# gradients and shapes are a verbatim subset of icon.svg's.
PREFIX = {"full": "ti", "maskable": "tk", "rounded": "tr", "mark": "tr"}


def master_svg(kind: str = "rounded", idp: str | None = None) -> str:
    """The art on the 512 grid. kind: rounded (icon.svg: tile with transparent corners and a light
    top rim) | full (full-bleed square: apple-touch-icon) | maskable (full-bleed, the art at
    MASKABLE_SCALE) | mark (the glyph alone, no tile)."""
    idp = idp or PREFIX[kind]
    s = MASKABLE_SCALE if kind == "maskable" else 1.0
    Y = lambda y: num(256 + (y - 256) * s)  # noqa: E731
    _, _, by0, by1, _ = extents(1.0)
    tri_top = TRI_APEX + TRI_R  # top of the rounded apex (its arc centre sits 2r below the vertex)
    defs = [
        f'<linearGradient id="{idp}-ink" x1="0" y1="{Y(by0)}" x2="0" y2="{Y(by1)}" gradientUnits="userSpaceOnUse">'
        f'<stop offset="0" stop-color="{INK_TOP}"/><stop offset="1" stop-color="{INK_BOT}"/></linearGradient>',
        f'<linearGradient id="{idp}-up" x1="0" y1="{Y(tri_top)}" x2="0" y2="{Y(TRI_BASE)}" gradientUnits="userSpaceOnUse">'
        f'<stop offset="0" stop-color="{UP_TOP}"/><stop offset="1" stop-color="{UP_BOT}"/></linearGradient>',
    ]
    body = []
    if kind != "mark":
        defs.insert(0, f'<radialGradient id="{idp}-bg" cx="256" cy="-60" r="640" gradientUnits="userSpaceOnUse">'
                       f'<stop offset="0" stop-color="{LIFT}"/><stop offset="1" stop-color="{BG}"/></radialGradient>')
        rx = f' rx="{TILE_R}"' if kind == "rounded" else ""
        body.append(f'<rect width="512" height="512"{rx} fill="url(#{idp}-bg)"/>')
        if kind == "rounded":  # top light-catch: separates the tile from dark taskbars and wallpapers
            defs.append(f'<linearGradient id="{idp}-rim" x1="0" y1="0" x2="0" y2="256" gradientUnits="userSpaceOnUse">'
                        f'<stop offset="0" stop-color="#ffffff" stop-opacity=".16"/>'
                        f'<stop offset="1" stop-color="#ffffff" stop-opacity="0"/></linearGradient>')
            body.append(f'<rect x="3" y="3" width="506" height="506" rx="{TILE_R - 3}" fill="none" '
                        f'stroke="url(#{idp}-rim)" stroke-width="6"/>')
    body.append(f'<path fill="url(#{idp}-ink)" d="{t_path(s)}"/>')
    body.append(f'<path fill="url(#{idp}-up)" d="{tri_path(s)}"/>')
    view = "64 64 384 384" if kind == "mark" else "0 0 512 512"
    size = 384 if kind == "mark" else 512
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view}" width="{size}" height="{size}">\n'
            f"<title>TRADER</title>\n<defs>\n" + "\n".join(defs) + "\n</defs>\n" + "\n".join(body) + "\n</svg>\n")


# ---- small frames: hand-tuned 16/24/32/48 px grids ----------------------------------------------
# tools/icon_grids.json: per size, one string per pixel row, one character per pixel. '.' = tile only.
# The T (white): W 100 %, V 75 %, w 50 %, v 25 %. The buy triangle (--up): G 100 %, H 75 %, g 50 %,
# h 25 %. The grids started as exact pixel coverage of shapes placed on whole pixels, then were edited
# by hand; they are the source of truth for these frames. The tile itself (rounded corners, top glow,
# light top rim) is generated below and is not drawn in the grids.
GRIDS: dict[int, list[str]] = {int(n): rows for n, rows in json.loads(GRIDS_FILE.read_text("utf-8")).items()}
CLASSES = {"W": (STRONG, 1.0), "V": (STRONG, .75), "w": (STRONG, .5), "v": (STRONG, .25),
           "G": (UP, 1.0), "H": (UP, .75), "g": (UP, .5), "h": (UP, .25)}
TILE = {16: 3, 24: 4.5, 32: 6, 48: 9}      # corner radius per size (18.75 %)
RIM_TOP = {24: 0.15, 32: 0.15, 48: 0.15}  # light top rim: white at this opacity on the outermost solid
# ring, fading to 0 at mid-height. It keeps the tile's edge visible on dark taskbars and tab strips.
# There is none at 16 px, where it would only add noise.


def _tile_sdf(n: int, px: float, py: float) -> float:
    """Signed distance to the rounded tile outline (negative inside)."""
    r = TILE[n]
    qx, qy = abs(px - n / 2) - (n / 2 - r), abs(py - n / 2) - (n / 2 - r)
    return math.hypot(max(qx, 0), max(qy, 0)) + min(max(qx, qy), 0) - r


def rim_map(n: int, band: float = 1.0, ss: int = 16) -> dict[tuple[int, int], float]:
    """{(x, y): opacity} of the light top rim: a 1 px band just inside the true rounded outline, white
    at RIM_TOP at the top edge, fading to 0 at mid-height. Corner pixels get the share of their
    covered area that lies in the band, so the rim follows the curve without notches."""
    top = RIM_TOP.get(n)
    out = {}
    if not top:
        return out
    for y in range(n // 2):
        fade = top * (1 - (y + .5) / (n * .5))
        for x in range(n):
            inside = inband = 0
            for i in range(ss):
                for j in range(ss):
                    d = _tile_sdf(n, x + (i + .5) / ss, y + (j + .5) / ss)
                    if d <= 0:
                        inside += 1
                        inband += d > -band
            if inband and tile_alpha(n, x, y) > 0:
                o = round(round(fade * inband / inside / 0.02) * 0.02, 2)  # 0.02 steps keep the SVG small
                if o > 0:
                    out[(x, y)] = o
    return out


def tile_alpha(n: int, x: int, y: int, ss: int = 16) -> float:
    """Coverage of pixel (x, y) by the rounded tile of size n (>= 0.9 counts as solid, <= 0.1 as empty)."""
    r = TILE[n]
    hit = 0
    for i in range(ss):
        for j in range(ss):
            px, py = x + (i + .5) / ss, y + (j + .5) / ss
            cx = min(max(px, r), n - r)
            cy = min(max(py, r), n - r)
            hit += (px - cx) ** 2 + (py - cy) ** 2 <= r * r
    a = hit / (ss * ss)
    return 1.0 if a >= 0.9 else 0.0 if a <= 0.1 else round(a, 2)


def tile_rgb(n: int, y: int) -> tuple[float, float, float]:
    """Tile colour of row y: the vertical glow LIFT -> BG, at the pixel centre (as the SVG does)."""
    t = (y + .5) / n
    a, b = hexrgb(LIFT), hexrgb(BG)
    return tuple(a[k] + (b[k] - a[k]) * t for k in range(3))


def lit_rgb(n: int, y: int, o: float) -> tuple[float, float, float]:
    """Tile colour of row y with the white rim at opacity o composited on top."""
    return tuple(c * (1 - o) + 255 * o for c in tile_rgb(n, y))


def rgbhex(rgb) -> str:
    return "#" + "".join(f"{int(round(v)):02x}" for v in rgb)


def runs(pts) -> str:
    """Pixel set -> path data of whole-pixel rectangles (row runs merged down identical rows)."""
    rows = {}
    for x, y in pts:
        rows.setdefault(y, []).append(x)
    segs = []
    for y in sorted(rows):
        xs = sorted(rows[y])
        s = p = xs[0]
        for x in xs[1:] + [None]:
            if x is not None and x == p + 1:
                p = x
                continue
            segs.append((y, s, p - s + 1))
            if x is not None:
                s = p = x
    rects, open_ = [], {}
    for y, x0, w in segs:
        r = open_.get((x0, w))
        if r is not None and r[1] + r[3] == y:
            r[3] += 1
        else:
            r = [x0, y, w, 1]
            rects.append(r)
            open_[(x0, w)] = r
    return "".join(f"M{x} {y}h{w}v{h}h-{w}z" for x, y, w, h in sorted(rects, key=lambda r: (r[1], r[0])))


def check_grid(n: int) -> None:
    g = GRIDS[n]
    assert len(g) == n and all(len(row) == n for row in g), f"grid {n}: must be {n}x{n}"
    bad = {c for row in g for c in row} - set(CLASSES) - {"."}
    assert not bad, f"grid {n}: unknown characters {bad}"
    for y, row in enumerate(g):
        for x, c in enumerate(row):
            if c != "." and tile_alpha(n, x, y) < 1:
                raise AssertionError(f"grid {n}: glyph pixel ({x},{y}) sits on the tile's rounded corner")


def small_svg(n: int) -> str:
    """Pixel-grid SVG of a hand-tuned frame: tile + glyph as whole-pixel rectangles (crispEdges).
    Only ever rasterised at exactly n px (never served as an SVG)."""
    check_grid(n)
    solid, edge = [], {}
    for y in range(n):
        for x in range(n):
            a = round(tile_alpha(n, x, y), 2)
            if a >= 1:
                solid.append((x, y))
            elif a > 0:
                edge.setdefault(a, []).append((x, y))
    gid = f"t{n}-bg"
    rim = rim_map(n)
    parts = [f'<path fill="url(#{gid})" d="{runs(solid)}"/>']
    lit = {}
    for a in sorted(edge, reverse=True):
        plain = [p for p in edge[a] if p not in rim]
        if plain:
            parts.append(f'<path fill="url(#{gid})" fill-opacity="{num(a)}" d="{runs(plain)}"/>')
        for p in edge[a]:
            if p in rim:  # anti-aliased corner pixel on the rim: its own lit colour, same coverage
                lit.setdefault((rgbhex(lit_rgb(n, p[1], rim[p])), a), []).append(p)
    for (col, a), pts in sorted(lit.items(), key=lambda kv: (-kv[0][1], kv[0][0])):
        parts.append(f'<path fill="{col}" fill-opacity="{num(a)}" d="{runs(pts)}"/>')
    over = {}
    for p, o in rim.items():
        if p in set(solid):
            over.setdefault(o, []).append(p)
    for o, pts in sorted(over.items(), reverse=True):
        parts.append(f'<path fill="#ffffff" fill-opacity="{num(o)}" d="{runs(pts)}"/>')
    for ch in "WVwvGHgh":
        pts = [(x, y) for y, row in enumerate(GRIDS[n]) for x, c in enumerate(row) if c == ch]
        if pts:
            colour, op = CLASSES[ch]
            o = "" if op == 1 else f' fill-opacity="{num(op)}"'
            parts.append(f'<path fill="{colour}"{o} d="{runs(pts)}"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" width="{n}" height="{n}" shape-rendering="crispEdges">\n'
            f"<title>TRADER</title>\n"
            f'<defs><linearGradient id="{gid}" x1="0" y1="0" x2="0" y2="{n}" gradientUnits="userSpaceOnUse">'
            f'<stop offset="0" stop-color="{LIFT}"/><stop offset="1" stop-color="{BG}"/></linearGradient></defs>\n'
            + "\n".join(parts) + "\n</svg>\n")


def small_model(n: int) -> list[tuple[int, int, int, int]]:
    """What the n px frame must look like, pixel by pixel: [(r, g, b, a)] row-major, 0-255."""
    rim = rim_map(n)
    out = []
    for y in range(n):
        base = tile_rgb(n, y)
        for x in range(n):
            a = tile_alpha(n, x, y)
            rgb = list(base)
            if (x, y) in rim:
                rgb = list(lit_rgb(n, y, rim[(x, y)]))
            c = GRIDS[n][y][x]
            if c != ".":
                col, op = CLASSES[c]
                col = hexrgb(col)
                rgb = [rgb[k] * (1 - op) + col[k] * op for k in range(3)]
            out.append(tuple(int(round(v)) for v in rgb) + (int(round(a * 255)),))
    return out


# ---- favicon.svg: the flat vector mark on the 16 px grid -------------------------------------------
FAV = dict(bar_r=0.5, apex=8.5, tri_r=0.45)


def favicon_svg() -> str:
    """Vector mark on the 16 px grid. Straight edges sit on whole pixels, so it is crisp in a 1x tab
    and on even pixels at 2x. Curves are true arcs, so HiDPI tabs stay smooth (no crispEdges). The
    glyph colours are flat; the tile has the same faint top glow as the hand-tuned frames, so the SVG
    favicon and the .ico/.png favicons match. The dark tile reads on light and dark tab strips alike."""
    t = t_shape((1, 2, 11, 5), FAV["bar_r"], 2, 14)
    tri = rounded_poly(tri_verts(12, 14, FAV["apex"]), FAV["tri_r"])
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" width="16" height="16">\n'
            "<title>TRADER</title>\n"
            f'<defs><linearGradient id="tf-bg" x1="0" y1="0" x2="0" y2="16" gradientUnits="userSpaceOnUse">'
            f'<stop offset="0" stop-color="{LIFT}"/><stop offset="1" stop-color="{BG}"/></linearGradient></defs>\n'
            f'<rect width="16" height="16" rx="3" fill="url(#tf-bg)"/>\n'
            f'<path fill="{STRONG}" d="{t}"/>\n'
            f'<path fill="{UP}" d="{tri}"/>\n'
            "</svg>\n")


# ---- outputs --------------------------------------------------------------------------------------
# What each bitmap is rendered from: the 512 art (rounded / full-bleed / maskable) or a hand-tuned grid.
SOURCES = {
    "rounded": lambda: master_svg("rounded"),
    "full": lambda: master_svg("full"),
    "maskable": lambda: master_svg("maskable"),
    **{f"grid-{n}": (lambda n=n: small_svg(n)) for n in GRIDS},
}
OPAQUE = {"full", "maskable"}  # full-bleed: stored as RGB without alpha (flattened onto BG)
# (output in web/icons, source, pixel size)
PNGS = [
    ("icon-512.png", "rounded", 512),
    ("icon-192.png", "rounded", 192),
    ("maskable-512.png", "maskable", 512),
    ("maskable-192.png", "maskable", 192),
    ("apple-touch-icon.png", "full", 180),
    ("favicon-32.png", "grid-32", 32),
]
# trader.ico: every frame drawn at its own size (the 32 px frame is favicon-32.png, byte for byte).
ICO_FRAMES = [(16, "grid-16"), (24, "grid-24"), (32, "grid-32"), (48, "grid-48"),
              (64, "rounded"), (128, "rounded"), (256, "rounded")]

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


def kill_browsers_using(marker: str, wait: float = 30) -> None:
    """Kill every browser process whose command line contains `marker` (a unique folder name), and
    the processes they started, until none is left (at most `wait` seconds). Headless Edge leaves
    crash-handler, GPU and utility processes running after the main process is gone; they hold files
    in the profile, so it could not be deleted. Sandboxed children hide their command line, so they
    are found by their parent: a process that names a marked one as its parent counts only if it was
    created at or after it. Windows never clears the parent id of a process whose parent has exited,
    and it reuses ids, so the owner's own browser can name a long-gone parent whose id one of the
    run's helpers now has."""
    if os.name == "nt":
        needle = marker.replace("'", "''")
        script = (f"$end = (Get-Date).AddSeconds({wait}); do {{ "
                  "$all = @(Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' OR Name='chrome.exe'\"); "
                  "$own = @{}; "  # id of each marked process -> when it was created
                  f"foreach ($p in $all) {{ if ($p.CommandLine -and $p.CommandLine.Contains('{needle}')) "
                  "{ $own[[int]$p.ProcessId] = $p.CreationDate } }; "
                  "$hit = @($all | Where-Object { $own.ContainsKey([int]$_.ProcessId) -or "
                  "($own[[int]$_.ParentProcessId] -and $_.CreationDate -ge $own[[int]$_.ParentProcessId]) } | "
                  "ForEach-Object { $_.ProcessId }); "
                  "foreach ($id in $hit) { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue }; "
                  "if ($hit.Count -eq 0) { break }; Start-Sleep -Milliseconds 500 "
                  "} while ((Get-Date) -lt $end)")
        try:
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, timeout=wait + 90)
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        subprocess.run(["pkill", "-f", marker], capture_output=True)


def remove_tree(path: Path, seconds: float) -> bool:
    """Delete a folder, retrying for a while as handles close; True once it is gone. On Windows the
    extended-length form of the path is used: Edge nests its profile deeper than MAX_PATH allows
    under a long temp folder, and those files would otherwise be skipped."""
    target = str(path.resolve())
    if os.name == "nt" and not target.startswith("\\\\?\\"):
        target = "\\\\?\\UNC\\" + target[2:] if target.startswith("\\\\") else "\\\\?\\" + target
    deadline = time.monotonic() + seconds
    while True:
        shutil.rmtree(target, ignore_errors=True)
        if not os.path.exists(target):
            return True
        if time.monotonic() > deadline:
            return False
        time.sleep(0.25)


def remove_profile(profile: Path) -> None:
    """Kill what still uses a browser profile, then delete it. What cannot be deleted yet goes with
    the whole temp folder at the end of the run."""
    kill_browsers_using(profile.name)
    remove_tree(profile, 5)


def screenshot(browser: str, page: Path, shot: Path, width: int, height: int, tmp: Path) -> bytes:
    """Headless screenshot of a local page at an exact window size -> PNG bytes.

    Headless Edge sometimes writes the file and then never exits; once the file has been there
    for a moment the process tree is killed. One retry covers a rare empty/broken file. Every
    process started for the profile is killed before the profile is deleted.
    """
    for attempt in range(2):
        shot.unlink(missing_ok=True)
        profile = Path(tempfile.mkdtemp(prefix=PROFILE_PREFIX, dir=tmp))
        # No background networking or component updates: nothing is fetched while rendering, and
        # the browser has less to shut down.
        args = [browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                "--no-default-browser-check", "--disable-extensions", "--disable-background-networking",
                "--disable-component-update", "--force-device-scale-factor=1",
                "--force-color-profile=srgb", "--default-background-color=00000000",
                f"--user-data-dir={profile}", f"--window-size={width},{height}",
                f"--screenshot={shot}", page.as_uri()]
        # Edge's own temporary files go into the run's folder, which is deleted at the end: Edge
        # sometimes leaves empty "Importer_*" folders behind in the temp folder it is given.
        env = {**os.environ, "TEMP": str(tmp), "TMP": str(tmp), "TMPDIR": str(tmp)}
        proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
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
    """Rasterise SVG markup at size x size -> RGBA bytes (transparent where the art is not)."""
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
    bg = hexrgb(colour)
    out = bytearray(rgba)
    for i in range(0, len(out), 4):
        a = out[i + 3]
        if a != 255:
            for k in range(3):
                out[i + k] = (out[i + k] * a + bg[k] * (255 - a) + 127) // 255
            out[i + 3] = 255
    return bytes(out)


# ---- checks ---------------------------------------------------------------------------------------

def check_safe_zone() -> float:
    """Farthest point of the maskable art from the centre; it must stay inside the safe circle."""
    reach = extents(MASKABLE_SCALE)[4]
    if reach > SAFE_R:
        raise AssertionError(f"maskable art reaches {reach:.1f} px from the centre (> {SAFE_R:.1f})")
    return reach


def check_frame(n: int, px: bytes) -> None:
    """The browser's rendering of a hand-tuned frame is its grid, pixel for pixel. Compared as
    composited: premultiplied colour and alpha, within 2 levels (the colour of a nearly transparent
    corner pixel alone means nothing)."""
    bad = []
    for i, want in enumerate(small_model(n)):
        got = px[i * 4:i * 4 + 4]
        d = max(abs(want[3] - got[3]), *(abs(want[k] * want[3] - got[k] * got[3]) / 255 for k in range(3)))
        if d > 2:
            bad.append(((i % n, i // n), tuple(got), want))
    if bad:
        raise AssertionError(f"{n} px frame: {len(bad)} pixels differ from tools/icon_grids.json, e.g. {bad[:3]}")


def check_maskable(size: int, px: bytes) -> None:
    """Outside the safe circle the maskable icon shows the tile only (the art never reaches it)."""
    c, r = size / 2, SAFE_R / 512 * size
    bright = max(max(px[i:i + 3]) for i in range(0, len(px), 4)
                 if math.hypot((i // 4) % size + .5 - c, (i // 4) // size + .5 - c) > r)
    if bright >= 70:
        raise AssertionError(f"maskable {size}: a pixel outside the safe circle is {bright} bright (art?)")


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
    uri = lambda mime, data: f"data:{mime};base64," + base64.b64encode(data).decode()  # noqa: E731
    files = {name: uri("image/png", (ICONS / name).read_bytes()) for name, _, _ in PNGS}
    for size, png in read_ico(ICO.read_bytes()):
        files[f"ico-{size}"] = uri("image/png", png)
    for name in ("icon.svg", "favicon.svg"):
        files[name] = uri("image/svg+xml", (ICONS / name).read_bytes())
    files["mark"] = uri("image/svg+xml", master_svg("mark").encode())

    def tile(label, src, size, bg, zoom=1, extra=""):
        style = f"width:{size * zoom}px;height:{size * zoom}px" + (";image-rendering:pixelated" if zoom > 1 else "")
        return (f'<figure style="background:{bg}"><div class="fr">{extra}<img src="{src}" style="{style}"></div>'
                f"<figcaption>{label}</figcaption></figure>")

    rows = [
        "".join([
            tile("icon-192 on black", files["icon-192.png"], 192, "#000"),
            tile("icon-192 on light", files["icon-192.png"], 192, "#f1f3f5"),
            tile("maskable-192 + safe circle", files["maskable-192.png"], 192, "#202124", 1, '<span class="safe"></span>'),
            tile("maskable-512, circle crop", files["maskable-512.png"], 192, "#202124", 1, '<span class="circ"></span>'),
            tile("apple-touch 180, iOS corners", files["apple-touch-icon.png"], 180, "#f1f3f5", 1, '<span class="ios"></span>'),
        ]),
        "".join(tile(f"ICO {s} (x{z}, hand-tuned)", files[f"ico-{s}"], s, "#202124", z)
                for s, z in [(16, 8), (24, 6), (32, 4), (48, 3)]),
        "".join([tile(f"ICO {s}", files[f"ico-{s}"], s, bg) for s, bg in
                 [(16, "#202124"), (24, "#202124"), (32, "#202124"), (48, "#202124"), (64, "#202124"),
                  (128, "#202124"), (256, "#f1f3f5")]]
                + [tile("favicon-32", files["favicon-32.png"], 32, "#f1f3f5"),
                   tile("favicon.svg 16", files["favicon.svg"], 16, "#f1f3f5"),
                   tile("favicon.svg 32", files["favicon.svg"], 32, "#202124"),
                   tile("icon.svg 64", files["icon.svg"], 64, "#11161d")]),
        "".join([
            tile("LOGO (mark) on the rail, --panel", files["mark"], 38, "#11161d"),
            tile("LOGO on --bg", files["mark"], 38, "#0b0f14"),
            tile("login.html tile on --panel", files["icon.svg"], 64, "#11161d"),
        ]),
    ]
    html = ("<!doctype html><html><head><meta charset='utf-8'><title>TRADER icons</title><style>"
            "body{margin:0;padding:16px;background:#2b2f36;font:12px system-ui;color:#d6dbe3}"
            ".row{display:flex;flex-wrap:wrap;gap:12px;align-items:flex-end;margin-bottom:12px}"
            "figure{margin:0;padding:10px;border-radius:8px;overflow:hidden}figcaption{margin-top:6px;color:#8a93a3}"
            ".fr{position:relative;line-height:0;overflow:hidden}img{display:block}"
            ".fr .safe{position:absolute;left:19.2px;top:19.2px;width:153.6px;height:153.6px;border-radius:50%;"
            "box-shadow:0 0 0 1px rgba(255,255,0,.7)}"
            ".fr .circ{position:absolute;inset:0;border-radius:50%;box-shadow:0 0 0 60px #202124}"
            ".fr .ios{position:absolute;inset:-1px;border-radius:40px;box-shadow:0 0 0 30px #f1f3f5}"
            "</style></head><body>"
            + "".join(f'<div class="row">{r}</div>' for r in rows) + "</body></html>")
    page = out_dir / "icons-preview.html"
    page.write_text(html, "utf-8")
    shot = out_dir / "icons-preview.png"
    shot.write_bytes(screenshot(browser, page, tmp / "preview.png", 1280, 900, tmp))
    return shot


# ---- main -----------------------------------------------------------------------------------------

def same_image(old: bytes, new: bytes, rgba: bytes) -> bool:
    """Whether the PNG `old` holds the image of `new` (encode_png's PNG of the pixels `rgba`): the same
    header and pixels, laid out as encode_png lays them out (IHDR, one IDAT, IEND, valid checksums).
    The two then differ at most in how zlib packed the pixels, which depends on the zlib build."""
    head = len(SIG) + 25  # the signature and the IHDR chunk
    try:
        n, kind = struct.unpack(">I4s", old[head:head + 8])
        packed = old[head + 8:head + 8 + n]
        return (kind == b"IDAT" and old == new[:head] + _chunk(b"IDAT", packed) + _chunk(b"IEND", b"")
                and read_png(old)[2] == rgba)
    except (ValueError, struct.error, zlib.error):
        return False


def current_bitmaps(icons: Path, ico: Path) -> dict[tuple[str, int], list[bytes]]:
    """The PNGs the repo holds now for each (source, size): web/icons/*.png, then the .ico's frames."""
    have: dict[tuple[str, int], list[bytes]] = {}
    for name, source, size in PNGS:
        if (icons / name).is_file():
            have.setdefault((source, size), []).append((icons / name).read_bytes())
    try:
        frames = dict(read_ico(ico.read_bytes()))
    except (OSError, ValueError, struct.error):
        frames = {}
    for size, source in ICO_FRAMES:
        if size in frames:
            have.setdefault((source, size), []).append(frames[size])
    return have


def build(raster, icons: Path, ico: Path) -> dict[Path, bytes]:
    """Every output file's bytes: the SVGs, every PNG and the ICO, rendered, checked and encoded.
    Nothing is written here. raster(source, size) -> RGBA bytes rasterises one source (headless Edge).
    A bitmap whose pixels the repo already holds keeps those bytes (see same_image)."""
    files: dict[Path, bytes] = {}
    for name, svg in (("icon.svg", master_svg("rounded")), ("favicon.svg", favicon_svg())):
        ET.fromstring(svg)  # well-formed
        files[icons / name] = svg.encode("utf-8")
    have = current_bitmaps(icons, ico)
    done: dict[tuple[str, int], bytes] = {}

    def bitmap(source: str, size: int) -> bytes:
        """The PNG of one source at one size, made once: favicon-32.png is the ICO's 32 px frame,
        byte for byte."""
        if (source, size) not in done:
            opaque = source in OPAQUE
            px = raster(source, size)
            if opaque:  # no alpha channel at all: flatten onto the background colour
                px = flatten(px, BG)
            if source.startswith("grid-"):
                check_frame(size, px)
            if source == "maskable":
                check_maskable(size, px)
            data = encode_png(size, size, px, alpha=not opaque)
            data = next((old for old in have.get((source, size), []) if same_image(old, data, px)), data)
            check_png(f"{source} {size}", data, size, opaque)
            done[(source, size)] = data
        return done[(source, size)]

    for name, source, size in PNGS:
        files[icons / name] = bitmap(source, size)
    files[ico] = encode_ico([(size, bitmap(source, size)) for size, source in ICO_FRAMES])
    return files


def describe(data: bytes) -> str:
    """For the log: a PNG's size, an ICO's frame sizes, and the byte count."""
    if data[:8] == SIG:
        w, h = png_size(data)
        return f"{w}x{h}, {len(data)} bytes"
    if data[:4] == b"\0\0\1\0":
        return f"{', '.join(str(s) for s, _ in read_ico(data))}; {len(data)} bytes"
    return f"{len(data)} bytes"


def write_files(files: dict[Path, bytes]) -> None:
    """Write the files whose bytes change (only once every check has passed)."""
    for path, data in files.items():
        name = path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)
        if path.is_file() and path.read_bytes() == data:
            print(f"unchanged {name}")
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        print(f"wrote {name} ({describe(data)})")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--preview", type=Path, help="also write an HTML preview (+ screenshot) into this folder")
    ap.add_argument("--edge", help="path to msedge.exe / chrome")
    args = ap.parse_args(argv)
    browser = find_browser(args.edge)
    for n in GRIDS:
        check_grid(n)
    print(f"maskable art reaches {check_safe_zone():.1f} px of the {SAFE_R:.1f} px safe radius")

    tmp = Path(tempfile.mkdtemp(prefix="trader-icons-"))
    try:
        # Every file is rendered and checked before the first one is written: a failing check never
        # leaves new web icons next to an old trader.ico.
        files = build(lambda source, size: render(browser, SOURCES[source](), size, tmp), ICONS, ICO)
        write_files(files)
        if args.preview:
            print(f"preview: {write_preview(browser, args.preview, tmp)}")
    finally:
        kill_browsers_using(tmp.name, wait=60)  # anything left by any profile, before the folder goes
        if not remove_tree(tmp, 60):  # a file still locked by a dying process never fails the run
            print(f"warning: could not delete {tmp} (still in use); delete it later", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
