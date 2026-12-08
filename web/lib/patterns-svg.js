// Mini candlestick diagrams for the 61 patterns the engine detects (Învață → Lumânări).
//
// Every shape is a canned OHLC sequence: a few grey context candles (the trend BEFORE the
// pattern), then the pattern's own candles, drawn with the rules of the engine's candle table
// (engine/trader/analysis/candles.py, plan M1 Task 3). The engine measures "long", "short",
// "doji" and "equal" against the average body / range of the previous bars; the context
// candles here have bodies of about 1 and ranges of about 1.6, so the pattern candles are sized
// against that scale (long >= 1.5, short <= 0.5, doji = 0, equal = same value).
// Pure strings and numbers: safe to import in node, no DOM.

/** Candle colors: pattern up / down / doji, context grey. */
export const COLORS = { up: "#26a69a", down: "#ef5350", doji: "#d6dbe3", context: "#5d6675" };

// Context candles. DOWN and UP both end with a close of 11, so the pattern candles below are
// written around that level. FLAT is a sideways chop for the patterns that need no trend.
const DOWN = [[15.0, 15.3, 13.8, 14.0], [14.1, 14.3, 12.8, 13.1], [13.2, 13.4, 11.7, 12.0], [12.1, 12.3, 10.6, 11.0]];
const UP = [[7.0, 8.2, 6.7, 8.0], [7.9, 9.2, 7.7, 8.9], [8.8, 10.3, 8.6, 10.0], [9.9, 11.4, 9.7, 11.0]];
const FLAT = [[10.5, 11.8, 10.3, 11.5], [11.5, 11.7, 10.2, 10.5], [10.6, 11.9, 10.4, 11.6], [11.6, 11.8, 10.3, 10.6]];
const CTX = { down: DOWN, up: UP, none: FLAT };

/**
 * shape(context, patternCandles, guide?): the full sequence with 4 context candles for 1- and
 * 2-candle patterns and 3 for longer ones (keeps every diagram at 5-8 candles).
 * guide: optional price level drawn as a dashed line across the pattern (the level the rule
 * compares: equal lows, the midpoint of a body, ...).
 */
function shape(context, pat, guide) {
  const ctx = CTX[context];
  const lead = pat.length <= 2 ? ctx : ctx.slice(1);
  const s = { context, candles: [...lead, ...pat].map((c) => c.slice()), pattern: pat.length };
  if (guide != null) s.guide = guide;
  return s;
}

/** {id: {context: "down"|"up"|"none", candles: [[o,h,l,c], ...], pattern: n, guide?}} for all 61 ids. */
export const PATTERN_SHAPES = {
  // ---- one candle ---------------------------------------------------------------------------
  doji: shape("none", [[11.1, 11.6, 10.6, 11.1]]),
  doji_dragonfly: shape("down", [[10.9, 10.9, 9.2, 10.9]]),
  doji_gravestone: shape("up", [[11.1, 12.8, 11.1, 11.1]]),
  doji_long_legged: shape("none", [[11.1, 12.3, 9.8, 11.1]]),
  hammer: shape("down", [[10.6, 11.05, 9.1, 11.0]]),
  hanging_man: shape("up", [[11.45, 11.5, 9.55, 11.05]]),
  inverted_hammer: shape("down", [[10.5, 12.4, 10.45, 10.9]]),
  shooting_star: shape("up", [[11.5, 13.1, 11.05, 11.1]]),
  marubozu_bull: shape("none", [[10.6, 12.6, 10.6, 12.6]]),
  marubozu_bear: shape("none", [[11.6, 11.6, 9.6, 9.6]]),
  spinning_top: shape("none", [[11.0, 12.0, 10.3, 11.35]]),
  belt_hold_bull: shape("down", [[10.2, 12.1, 10.2, 11.9]]),
  belt_hold_bear: shape("up", [[11.8, 11.8, 9.9, 10.1]]),
  high_wave: shape("none", [[11.0, 12.5, 9.8, 11.3]]),

  // ---- two candles --------------------------------------------------------------------------
  engulfing_bull: shape("down", [[11.0, 11.1, 10.3, 10.4], [10.25, 11.65, 10.1, 11.5]]),
  engulfing_bear: shape("up", [[11.0, 11.7, 10.9, 11.6], [11.75, 11.9, 10.35, 10.5]]),
  harami_bull: shape("down", [[11.0, 11.1, 9.1, 9.3], [9.7, 10.4, 9.55, 10.2]]),
  harami_bear: shape("up", [[11.0, 12.9, 10.9, 12.7], [12.3, 12.45, 11.65, 11.8]]),
  harami_cross_bull: shape("down", [[11.0, 11.1, 9.1, 9.3], [9.95, 10.4, 9.55, 9.95]]),
  harami_cross_bear: shape("up", [[11.0, 12.9, 10.9, 12.7], [12.05, 12.45, 11.65, 12.05]]),
  piercing: shape("down", [[11.0, 11.1, 9.2, 9.3], [8.9, 10.8, 8.65, 10.6]], 10.15),
  dark_cloud: shape("up", [[11.0, 12.8, 10.9, 12.7], [13.1, 13.35, 11.2, 11.4]], 11.85),
  tweezer_bottom: shape("down", [[11.0, 11.1, 9.4, 9.7], [9.75, 11.0, 9.4, 10.9]], 9.4),
  tweezer_top: shape("up", [[11.0, 12.6, 10.9, 12.3], [12.25, 12.6, 11.0, 11.1]], 12.6),
  kicker_bull: shape("down", [[11.0, 11.1, 9.2, 9.4], [11.3, 13.2, 11.2, 13.0]]),
  kicker_bear: shape("up", [[11.0, 12.8, 10.9, 12.6], [10.7, 10.8, 8.8, 9.0]]),
  matching_low: shape("down", [[11.0, 11.1, 9.3, 9.4], [10.45, 10.6, 9.3, 9.4]], 9.4),
  counterattack_bull: shape("down", [[11.0, 11.1, 9.3, 9.4], [7.8, 9.65, 7.55, 9.4]], 9.4),
  counterattack_bear: shape("up", [[11.0, 12.7, 10.9, 12.6], [14.2, 14.45, 12.35, 12.6]], 12.6),
  on_neck: shape("down", [[11.0, 11.1, 8.9, 9.4], [8.2, 8.95, 8.1, 8.9]], 8.9),
  in_neck: shape("down", [[11.0, 11.1, 8.9, 9.4], [8.7, 9.6, 8.5, 9.43]], 9.4),
  thrusting: shape("down", [[11.0, 11.1, 8.9, 9.4], [8.4, 10.15, 8.15, 9.9]], 10.2),
  homing_pigeon: shape("down", [[11.0, 11.1, 9.2, 9.3], [10.3, 10.45, 9.65, 9.8]]),
  separating_lines_bull: shape("up", [[11.1, 11.2, 10.1, 10.2], [11.1, 12.95, 11.1, 12.7]], 11.1),
  separating_lines_bear: shape("down", [[10.9, 11.9, 10.8, 11.8], [10.9, 10.9, 8.95, 9.2]], 10.9),

  // ---- three candles ------------------------------------------------------------------------
  morning_star: shape("down", [[11.0, 11.1, 9.1, 9.2], [8.6, 9.0, 8.4, 8.9], [9.3, 10.75, 9.1, 10.5]], 10.1),
  evening_star: shape("up", [[11.0, 12.9, 10.9, 12.8], [13.4, 13.6, 13.0, 13.1], [12.7, 12.9, 11.25, 11.5]], 11.9),
  morning_doji_star: shape("down", [[11.0, 11.1, 9.1, 9.2], [8.75, 9.15, 8.45, 8.75], [9.3, 10.75, 9.1, 10.5]], 10.1),
  evening_doji_star: shape("up", [[11.0, 12.9, 10.9, 12.8], [13.25, 13.55, 12.85, 13.25], [12.7, 12.9, 11.25, 11.5]], 11.9),
  abandoned_baby_bull: shape("down", [[11.0, 11.1, 9.2, 9.3], [8.5, 8.75, 8.25, 8.5], [9.25, 10.65, 9.05, 10.4]]),
  abandoned_baby_bear: shape("up", [[11.0, 12.8, 10.9, 12.7], [13.5, 13.75, 13.25, 13.5], [12.75, 12.95, 11.35, 11.6]]),
  three_white_soldiers: shape("down", [[10.9, 12.1, 10.65, 12.0], [11.6, 12.95, 11.4, 12.85], [12.5, 14.05, 12.3, 13.8]]),
  three_black_crows: shape("up", [[11.1, 11.35, 9.85, 10.0], [10.4, 10.6, 8.95, 9.15], [9.5, 9.7, 7.95, 8.2]]),
  three_inside_up: shape("down", [[11.0, 11.1, 9.1, 9.3], [9.7, 10.4, 9.55, 10.2], [10.25, 11.6, 10.05, 11.4]]),
  three_inside_down: shape("up", [[11.0, 12.9, 10.9, 12.7], [12.3, 12.45, 11.65, 11.8], [11.75, 11.95, 10.4, 10.6]]),
  three_outside_up: shape("down", [[11.0, 11.1, 10.3, 10.4], [10.25, 11.65, 10.1, 11.5], [11.55, 12.6, 11.45, 12.5]]),
  three_outside_down: shape("up", [[11.0, 11.7, 10.9, 11.6], [11.75, 11.9, 10.35, 10.5], [10.45, 10.55, 9.4, 9.5]]),
  three_stars_south: shape("down", [[11.0, 11.1, 7.9, 9.5], [9.9, 10.0, 8.5, 9.1], [9.0, 9.0, 8.6, 8.6]]),
  tasuki_gap_up: shape("up", [[11.0, 12.2, 10.9, 12.1], [12.6, 13.8, 12.5, 13.7], [13.3, 13.4, 12.3, 12.35]]),
  tasuki_gap_down: shape("down", [[11.0, 11.1, 9.8, 9.9], [9.4, 9.5, 8.2, 8.3], [8.7, 9.7, 8.6, 9.65]]),
  stick_sandwich: shape("down", [[11.0, 11.1, 9.4, 9.5], [9.7, 10.9, 9.6, 10.8], [10.9, 11.1, 9.25, 9.5]], 9.5),
  advance_block: shape("up", [[11.0, 12.7, 10.9, 12.6], [12.4, 13.6, 12.3, 13.4], [13.3, 14.4, 13.2, 13.8]]),
  deliberation: shape("up", [[11.0, 12.7, 10.9, 12.6], [12.5, 14.2, 12.4, 14.1], [14.2, 14.7, 14.1, 14.5]]),
  unique_three_river: shape("down", [[11.0, 11.1, 9.4, 9.5], [10.0, 10.1, 8.4, 9.6], [9.1, 9.45, 9.0, 9.4]]),
  identical_three_crows: shape("up", [[11.1, 11.3, 9.85, 10.0], [10.0, 10.2, 8.75, 8.95], [8.95, 9.15, 7.65, 7.85]]),
  tri_star_bull: shape("down", [[10.6, 11.0, 10.2, 10.6], [9.9, 10.3, 9.5, 9.9], [10.4, 10.8, 10.0, 10.4]]),
  tri_star_bear: shape("up", [[11.4, 11.8, 11.0, 11.4], [12.1, 12.5, 11.7, 12.1], [11.6, 12.0, 11.2, 11.6]]),

  // ---- five candles -------------------------------------------------------------------------
  rising_three: shape("up", [[11.0, 13.25, 10.8, 13.0], [12.8, 12.95, 12.2, 12.4], [12.4, 12.6, 11.9, 12.05],
    [12.0, 12.25, 11.6, 11.75], [11.8, 14.05, 11.6, 13.8]]),
  falling_three: shape("down", [[11.0, 11.2, 8.75, 9.0], [9.2, 9.8, 9.05, 9.6], [9.6, 10.1, 9.4, 9.95],
    [10.0, 10.4, 9.75, 10.25], [10.2, 10.45, 7.95, 8.2]]),
  mat_hold: shape("up", [[11.0, 13.25, 10.8, 13.0], [13.6, 13.7, 13.2, 13.3], [13.3, 13.4, 12.75, 12.9],
    [12.9, 13.0, 12.4, 12.6], [12.7, 14.45, 12.5, 14.2]]),
  ladder_bottom: shape("down", [[11.0, 11.1, 9.9, 10.0], [10.2, 10.3, 9.1, 9.2], [9.4, 9.5, 8.3, 8.4],
    [8.3, 8.9, 7.8, 7.9], [8.5, 9.95, 8.3, 9.7]]),
};

/** Direction of each pattern as in the engine registry: +1 bullish, -1 bearish, 0 indecision. */
export const PATTERN_DIR = {
  doji: 0, doji_dragonfly: 1, doji_gravestone: -1, doji_long_legged: 0,
  hammer: 1, hanging_man: -1, inverted_hammer: 1, shooting_star: -1,
  marubozu_bull: 1, marubozu_bear: -1, spinning_top: 0, belt_hold_bull: 1, belt_hold_bear: -1, high_wave: 0,
  engulfing_bull: 1, engulfing_bear: -1, harami_bull: 1, harami_bear: -1, harami_cross_bull: 1, harami_cross_bear: -1,
  piercing: 1, dark_cloud: -1, tweezer_bottom: 1, tweezer_top: -1, kicker_bull: 1, kicker_bear: -1,
  matching_low: 1, counterattack_bull: 1, counterattack_bear: -1, on_neck: -1, in_neck: -1, thrusting: -1,
  homing_pigeon: 1, separating_lines_bull: 1, separating_lines_bear: -1,
  morning_star: 1, evening_star: -1, morning_doji_star: 1, evening_doji_star: -1,
  abandoned_baby_bull: 1, abandoned_baby_bear: -1, three_white_soldiers: 1, three_black_crows: -1,
  three_inside_up: 1, three_inside_down: -1, three_outside_up: 1, three_outside_down: -1,
  three_stars_south: 1, tasuki_gap_up: 1, tasuki_gap_down: -1, stick_sandwich: 1, advance_block: -1,
  deliberation: -1, unique_three_river: 1, identical_three_crows: -1, tri_star_bull: 1, tri_star_bear: -1,
  rising_three: 1, falling_three: -1, mat_hold: 1, ladder_bottom: 1,
};

const f = (x) => {
  const s = x.toFixed(2);
  return s.endsWith(".00") ? s.slice(0, -3) : s.endsWith("0") ? s.slice(0, -1) : s;
};

/** Mean range of the context candles: the scale for "doji" (body <= 10% of it), as in the engine. */
function contextRange(s) {
  const ctx = s.candles.slice(0, s.candles.length - s.pattern);
  const list = ctx.length ? ctx : s.candles;
  return list.reduce((a, [, h, l]) => a + (h - l), 0) / list.length;
}

/** "up" | "down" | "doji" for a pattern candle. */
export function candleTone([o, , , c], avgRange) {
  if (Math.abs(c - o) <= 0.1 * avgRange) return "doji";
  return c > o ? "up" : "down";
}

/**
 * The diagram as an SVG string (no external references). Context candles are grey, the
 * pattern's candles are colored and sit on a highlighted band; a dashed line marks the guide
 * level when the shape has one. Decorative unless `title` is given (then role="img").
 * Unknown ids return an empty diagram.
 */
export function renderPatternSvg(id, { width = 160, height = 100, title } = {}) {
  const W = width;
  const H = height;
  const a11y = title
    ? `role="img" aria-label="${String(title).replace(/[&<>"]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[ch])}"`
    : 'aria-hidden="true" focusable="false"';
  const head = `<svg xmlns="http://www.w3.org/2000/svg" class="pattern-svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" ${a11y}>`;
  const s = PATTERN_SHAPES[id];
  if (!s) return `${head}</svg>`;

  const n = s.candles.length;
  const k = s.pattern;
  const padX = W * 0.04;
  const padY = H * 0.1;
  const slots = Math.max(n, 6);
  const slot = (W - 2 * padX) / slots;
  const x0 = padX + ((slots - n) * slot) / 2;
  const bodyW = slot * 0.6;
  const hi = Math.max(...s.candles.map((c) => c[1]));
  const lo = Math.min(...s.candles.map((c) => c[2]));
  const span = hi - lo || 1;
  const y = (p) => padY + ((hi - p) / span) * (H - 2 * padY);
  const wick = Math.max(1, W / 120);
  const avgR = contextRange(s);

  const parts = [];
  const bandX = x0 + (n - k) * slot + slot * 0.06;
  const bandW = k * slot - slot * 0.12;
  parts.push(`<rect data-band="1" x="${f(bandX)}" y="${f(H * 0.03)}" width="${f(bandW)}" height="${f(H * 0.94)}" rx="${f(Math.min(8, slot * 0.3))}" fill="#2962ff" fill-opacity="0.14" stroke="#2962ff" stroke-opacity="0.45" stroke-width="1"/>`);
  if (typeof s.guide === "number") {
    const gy = f(y(s.guide));
    parts.push(`<line data-guide="1" x1="${f(bandX - slot * 0.25)}" x2="${f(bandX + bandW + slot * 0.25)}" y1="${gy}" y2="${gy}" stroke="#d6dbe3" stroke-opacity="0.75" stroke-width="1" stroke-dasharray="3 2.5"/>`);
  }
  s.candles.forEach((c, i) => {
    const [o, h, l, cl] = c;
    const inPattern = i >= n - k;
    const color = inPattern ? COLORS[candleTone(c, avgR)] : COLORS.context;
    const cx = x0 + (i + 0.5) * slot;
    const top = y(Math.max(o, cl));
    const bodyH = Math.max(y(Math.min(o, cl)) - top, H / 60);
    const bodyY = Math.abs(cl - o) < 1e-9 ? y(o) - bodyH / 2 : top;
    parts.push(`<line x1="${f(cx)}" x2="${f(cx)}" y1="${f(y(h))}" y2="${f(y(l))}" stroke="${color}" stroke-width="${f(wick)}" stroke-linecap="round"/>`);
    parts.push(`<rect data-body="${inPattern ? "p" : "c"}" x="${f(cx - bodyW / 2)}" y="${f(bodyY)}" width="${f(bodyW)}" height="${f(bodyH)}" rx="${f(Math.min(1.5, bodyW / 6))}" fill="${color}"/>`);
  });
  return `${head}${parts.join("")}</svg>`;
}
