import test from "node:test";
import assert from "node:assert/strict";
import { PATTERN_SHAPES, PATTERN_DIR, COLORS, renderPatternSvg } from "../lib/patterns-svg.js";

// Every pattern of the engine registry (engine/trader/analysis/candles.py), with its length.
const IDS = {
  doji: 1, doji_dragonfly: 1, doji_gravestone: 1, doji_long_legged: 1, hammer: 1, hanging_man: 1,
  inverted_hammer: 1, shooting_star: 1, marubozu_bull: 1, marubozu_bear: 1, spinning_top: 1,
  belt_hold_bull: 1, belt_hold_bear: 1, high_wave: 1,
  engulfing_bull: 2, engulfing_bear: 2, harami_bull: 2, harami_bear: 2, harami_cross_bull: 2, harami_cross_bear: 2,
  piercing: 2, dark_cloud: 2, tweezer_bottom: 2, tweezer_top: 2, kicker_bull: 2, kicker_bear: 2, matching_low: 2,
  counterattack_bull: 2, counterattack_bear: 2, on_neck: 2, in_neck: 2, thrusting: 2, homing_pigeon: 2,
  separating_lines_bull: 2, separating_lines_bear: 2,
  morning_star: 3, evening_star: 3, morning_doji_star: 3, evening_doji_star: 3, abandoned_baby_bull: 3,
  abandoned_baby_bear: 3, three_white_soldiers: 3, three_black_crows: 3, three_inside_up: 3, three_inside_down: 3,
  three_outside_up: 3, three_outside_down: 3, three_stars_south: 3, tasuki_gap_up: 3, tasuki_gap_down: 3,
  stick_sandwich: 3, advance_block: 3, deliberation: 3, unique_three_river: 3, identical_three_crows: 3,
  tri_star_bull: 3, tri_star_bear: 3,
  rising_three: 5, falling_three: 5, mat_hold: 5, ladder_bottom: 5,
};

// ---- candle measures (same names as the engine table) ----------------------------------
const [O, H, L, C] = [0, 1, 2, 3];
const B = (c) => Math.abs(c[C] - c[O]);
const R = (c) => c[H] - c[L];
const US = (c) => c[H] - Math.max(c[O], c[C]);
const LS = (c) => Math.min(c[O], c[C]) - c[L];
const bull = (c) => c[C] > c[O];
const bear = (c) => c[C] < c[O];
const mean = (xs) => xs.reduce((a, x) => a + x, 0) / xs.length;
const EPS = 1e-9;

/**
 * The shape split into context and pattern candles, with the scale the engine measures
 * against (here: the mean body / range of the context candles, i.e. the bars before the pattern).
 */
function parts(id) {
  const s = PATTERN_SHAPES[id];
  const ctx = s.candles.slice(0, s.candles.length - s.pattern);
  const pat = s.candles.slice(s.candles.length - s.pattern);
  const avgB = mean(ctx.map(B));
  const avgR = mean(ctx.map(R));
  return {
    s, ctx, pat, avgB, avgR,
    long: (c) => B(c) >= avgB,
    short: (c) => B(c) <= 0.6 * avgB,
    doji: (c) => B(c) <= 0.1 * avgR,
    tiny: (x) => x <= 0.1 * avgR,
    eq: (a, b) => Math.abs(a - b) <= 0.05 * avgR + EPS,
  };
}

const closes = (cs) => cs.map((c) => c[C]);
const falling = (cs) => closes(cs).every((v, i, a) => i === 0 || v < a[i - 1]);
const rising = (cs) => closes(cs).every((v, i, a) => i === 0 || v > a[i - 1]);
const bodies = (svg) => (svg.match(/data-body=/g) || []).length;

// ---- registry & data ----------------------------------------------------------------------

test("PATTERN_SHAPES covers exactly the 61 engine patterns with the right length", () => {
  assert.equal(Object.keys(IDS).length, 61);
  assert.deepEqual(Object.keys(PATTERN_SHAPES).sort(), Object.keys(IDS).sort());
  for (const [id, n] of Object.entries(IDS)) assert.equal(PATTERN_SHAPES[id].pattern, n, id);
});

test("every candle is valid OHLC and every shape has 2-5 context candles", () => {
  for (const [id, s] of Object.entries(PATTERN_SHAPES)) {
    assert.ok(["down", "up", "none"].includes(s.context), `${id}: context ${s.context}`);
    const nCtx = s.candles.length - s.pattern;
    assert.ok(nCtx >= 2 && nCtx <= 5, `${id}: ${nCtx} context candles`);
    for (const c of s.candles) {
      assert.equal(c.length, 4, id);
      assert.ok(c.every(Number.isFinite), `${id}: ${c}`);
      assert.ok(c[H] >= Math.max(c[O], c[C]), `${id}: high below body ${c}`);
      assert.ok(c[L] <= Math.min(c[O], c[C]), `${id}: low above body ${c}`);
    }
    if (s.guide != null) {
      const lo = Math.min(...s.candles.map((c) => c[L]));
      const hi = Math.max(...s.candles.map((c) => c[H]));
      assert.ok(s.guide >= lo && s.guide <= hi, `${id}: guide outside the diagram`);
    }
  }
});

test("context candles show the trend the pattern needs", () => {
  for (const [id, s] of Object.entries(PATTERN_SHAPES)) {
    const { ctx } = parts(id);
    if (s.context === "down") assert.ok(falling(ctx), `${id}: context closes should fall`);
    if (s.context === "up") assert.ok(rising(ctx), `${id}: context closes should rise`);
  }
});

test("PATTERN_DIR: one direction per pattern, as in the engine registry", () => {
  assert.deepEqual(Object.keys(PATTERN_DIR).sort(), Object.keys(IDS).sort());
  const count = (d) => Object.values(PATTERN_DIR).filter((x) => x === d).length;
  assert.equal(count(1), 29);
  assert.equal(count(-1), 28);
  assert.equal(count(0), 4);
  assert.deepEqual(Object.keys(PATTERN_DIR).filter((k) => PATTERN_DIR[k] === 0).sort(),
    ["doji", "doji_long_legged", "high_wave", "spinning_top"]);
  // reversal patterns sit on the trend they reverse
  for (const id of ["hammer", "engulfing_bull", "morning_star", "piercing", "tweezer_bottom"]) assert.equal(PATTERN_SHAPES[id].context, "down", id);
  for (const id of ["hanging_man", "shooting_star", "engulfing_bear", "evening_star", "dark_cloud"]) assert.equal(PATTERN_SHAPES[id].context, "up", id);
});

// ---- rendering ----------------------------------------------------------------------------

test("renderPatternSvg draws one body per candle, a band and no external references", () => {
  for (const [id, s] of Object.entries(PATTERN_SHAPES)) {
    const svg = renderPatternSvg(id);
    assert.ok(svg.startsWith("<svg"), id);
    assert.ok(svg.endsWith("</svg>"), id);
    assert.equal(bodies(svg), s.candles.length, `${id}: bodies`);
    assert.equal((svg.match(/data-body="p"/g) || []).length, s.pattern, `${id}: pattern bodies`);
    assert.equal((svg.match(/data-band/g) || []).length, 1, `${id}: band`);
    assert.equal((svg.match(/data-guide/g) || []).length, s.guide != null ? 1 : 0, `${id}: guide`);
    assert.doesNotMatch(svg, /href|url\(|<image|<use|<script|<style|@import|NaN|undefined/, id);
    assert.match(svg, /viewBox="0 0 160 100"/);
    // well-formed as a standalone SVG too: every attribute is name="value"
    for (const [, attrs] of svg.matchAll(/<[a-z]+([^>]*?)\/?>/g)) assert.match(attrs, /^(\s+[\w:-]+="[^"<]*")*\s*$/, `${id}: ${attrs}`);
  }
});

test("renderPatternSvg colors: grey context, green/red pattern candles, light doji", () => {
  const fills = (svg, kind) => [...svg.matchAll(new RegExp(`data-body="${kind}"[^>]*fill="(#[0-9a-f]{6})"`, "g"))].map((m) => m[1]);
  const eng = renderPatternSvg("engulfing_bull");
  assert.ok(fills(eng, "c").every((x) => x === COLORS.context));
  assert.deepEqual(fills(eng, "p"), [COLORS.down, COLORS.up]);
  assert.deepEqual(fills(renderPatternSvg("evening_doji_star"), "p"), [COLORS.up, COLORS.doji, COLORS.down]);
  assert.deepEqual(fills(renderPatternSvg("doji"), "p"), [COLORS.doji]);
  assert.deepEqual(fills(renderPatternSvg("three_black_crows"), "p"), [COLORS.down, COLORS.down, COLORS.down]);
});

test("renderPatternSvg respects the size, stays inside it, and handles unknown ids", () => {
  const svg = renderPatternSvg("rising_three", { width: 320, height: 180 });
  assert.match(svg, /viewBox="0 0 320 180" width="320" height="180"/);
  const xs = [...svg.matchAll(/ (?:x|x1|x2)="(-?[\d.]+)"/g)].map((m) => Number(m[1]));
  const ys = [...svg.matchAll(/ (?:y|y1|y2)="(-?[\d.]+)"/g)].map((m) => Number(m[1]));
  assert.ok(xs.length > 0 && xs.every((x) => x >= 0 && x <= 320));
  assert.ok(ys.length > 0 && ys.every((y) => y >= 0 && y <= 180));
  assert.match(svg, /aria-hidden="true"/);
  assert.match(renderPatternSvg("hammer", { title: "Ciocan <tip>" }), /role="img" aria-label="Ciocan &lt;tip&gt;"/);
  const none = renderPatternSvg("nu_exista");
  assert.ok(none.startsWith("<svg") && none.endsWith("</svg>"));
  assert.equal(bodies(none), 0);
});

// ---- the shapes satisfy their rules (engine table, M1 Task 3) -------------------------------

test("hammer: small body in the top third, lower shadow >= 2x body, after a decline", () => {
  const { ctx, pat: [c], short, doji, avgR } = parts("hammer");
  assert.ok(falling(ctx));
  assert.ok(short(c) && !doji(c));
  assert.ok(LS(c) >= 2 * B(c));
  assert.ok(US(c) <= Math.max(0.1 * avgR, 0.5 * B(c)));
  assert.ok(Math.min(c[O], c[C]) >= c[L] + (2 / 3) * R(c), "body in the top third");
});

test("hanging man: the hammer shape, after a rise", () => {
  const { ctx, pat: [c], short, doji, avgR } = parts("hanging_man");
  assert.ok(rising(ctx));
  assert.ok(short(c) && !doji(c) && LS(c) >= 2 * B(c) && US(c) <= Math.max(0.1 * avgR, 0.5 * B(c)));
  assert.ok(Math.min(c[O], c[C]) >= c[L] + 0.6 * R(c));
});

test("shooting star: small body in the bottom third, upper shadow >= 2x body, after a rise", () => {
  const { ctx, pat: [c], short, doji, avgR } = parts("shooting_star");
  assert.ok(rising(ctx));
  assert.ok(short(c) && !doji(c));
  assert.ok(US(c) >= 2 * B(c));
  assert.ok(LS(c) <= Math.max(0.1 * avgR, 0.5 * B(c)));
  assert.ok(Math.max(c[O], c[C]) <= c[L] + R(c) / 3, "body in the bottom third");
});

test("doji: open and close (almost) equal", () => {
  const { pat: [c], doji } = parts("doji");
  assert.ok(doji(c));
  assert.ok(US(c) > 0 && LS(c) > 0);
});

test("marubozu (bull): long green body without shadows", () => {
  const { pat: [c], long, tiny } = parts("marubozu_bull");
  assert.ok(bull(c) && long(c) && tiny(US(c)) && tiny(LS(c)));
});

test("bullish engulfing: the green body covers the previous red body, after a decline", () => {
  const { ctx, pat: [a, b] } = parts("engulfing_bull");
  assert.ok(falling(ctx));
  assert.ok(bear(a) && bull(b));
  assert.ok(b[O] <= a[C] && b[C] >= a[O] && B(b) > B(a));
});

test("bearish engulfing: the red body covers the previous green body, after a rise", () => {
  const { ctx, pat: [a, b] } = parts("engulfing_bear");
  assert.ok(rising(ctx));
  assert.ok(bull(a) && bear(b));
  assert.ok(b[O] >= a[C] && b[C] <= a[O] && B(b) > B(a));
});

test("bullish harami: a small body inside the previous long red body, after a decline", () => {
  const { ctx, pat: [a, b], long, doji } = parts("harami_bull");
  assert.ok(falling(ctx));
  assert.ok(bear(a) && long(a));
  assert.ok(Math.max(b[O], b[C]) <= a[O] && Math.min(b[O], b[C]) >= a[C]);
  assert.ok(B(b) <= 0.6 * B(a) && !doji(b));
  const cross = parts("harami_cross_bull");
  assert.ok(cross.doji(cross.pat[1]));
});

test("piercing: opens below the red close and closes above its midpoint (the guide)", () => {
  const { s, ctx, pat: [a, b], long } = parts("piercing");
  assert.ok(falling(ctx));
  assert.ok(bear(a) && long(a) && bull(b));
  assert.ok(b[O] < a[C]);
  assert.ok(b[C] > a[C] + 0.5 * B(a) && b[C] < a[O]);
  assert.ok(Math.abs(s.guide - (a[C] + 0.5 * B(a))) < EPS + 1e-6);
});

test("dark cloud: opens above the green close and closes below its midpoint (the guide)", () => {
  const { s, ctx, pat: [a, b], long } = parts("dark_cloud");
  assert.ok(rising(ctx));
  assert.ok(bull(a) && long(a) && bear(b));
  assert.ok(b[O] > a[C]);
  assert.ok(b[C] < a[C] - 0.5 * B(a) && b[C] > a[O]);
  assert.ok(Math.abs(s.guide - (a[C] - 0.5 * B(a))) < 1e-6);
});

test("tweezer bottom: red then green with equal lows (the guide), after a decline", () => {
  const { s, ctx, pat: [a, b], eq } = parts("tweezer_bottom");
  assert.ok(falling(ctx));
  assert.ok(bear(a) && bull(b) && eq(a[L], b[L]));
  assert.equal(s.guide, a[L]);
});

test("morning star: long red, a small star below its close, green closing past its midpoint", () => {
  const { ctx, pat: [a, star, c], long, short, doji } = parts("morning_star");
  assert.ok(falling(ctx));
  assert.ok(bear(a) && long(a));
  assert.ok(short(star) && !doji(star) && Math.max(star[O], star[C]) <= a[C]);
  assert.ok(bull(c) && c[C] > a[C] + 0.5 * B(a));
  const ds = parts("morning_doji_star");
  assert.ok(ds.doji(ds.pat[1]));
});

test("evening star: long green, a small star above its close, red closing past its midpoint", () => {
  const { ctx, pat: [a, star, c], long, short, doji } = parts("evening_star");
  assert.ok(rising(ctx));
  assert.ok(bull(a) && long(a));
  assert.ok(short(star) && !doji(star) && Math.min(star[O], star[C]) >= a[C]);
  assert.ok(bear(c) && c[C] < a[C] - 0.5 * B(a));
});

test("abandoned baby (bull): the doji is cut off by gaps on both sides", () => {
  const { pat: [a, d, c], long, doji } = parts("abandoned_baby_bull");
  assert.ok(bear(a) && long(a) && doji(d));
  assert.ok(d[H] < a[L] && c[L] > d[H] && bull(c));
});

test("three white soldiers: three green candles, each opening inside the previous body and closing higher", () => {
  const { ctx, pat, avgB } = parts("three_white_soldiers");
  assert.ok(falling(ctx));
  for (const c of pat) assert.ok(bull(c) && B(c) >= 0.75 * avgB && US(c) <= 0.3 * B(c));
  const [a, b, c] = pat;
  assert.ok(a[C] < b[C] && b[C] < c[C]);
  assert.ok(b[O] > a[O] && b[O] <= a[C] && c[O] > b[O] && c[O] <= b[C]);
});

test("three black crows: the mirror, after a rise", () => {
  const { ctx, pat, avgB } = parts("three_black_crows");
  assert.ok(rising(ctx));
  for (const c of pat) assert.ok(bear(c) && B(c) >= 0.75 * avgB && LS(c) <= 0.3 * B(c));
  const [a, b, c] = pat;
  assert.ok(a[C] > b[C] && b[C] > c[C]);
  assert.ok(b[O] < a[O] && b[O] >= a[C] && c[O] < b[O] && c[O] >= b[C]);
});

test("rising three: three small candles inside the first long green, then a green close above it", () => {
  const { ctx, pat: [first, ...rest], long, short } = parts("rising_three");
  assert.ok(rising(ctx));
  const last = rest.pop();
  assert.ok(bull(first) && long(first));
  for (const c of rest) assert.ok(short(c) && c[H] <= first[H] && c[L] >= first[L]);
  assert.ok(bull(last) && long(last) && last[C] > first[C]);
});
