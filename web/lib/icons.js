// Inline SVG icons: 24px viewBox, stroke 1.8, currentColor, round caps/joins.
// ICONS[name] is a full <svg> string; icon(name) returns an SVG element.

const DOT = 'stroke-width="2.6"';
const P = {
  // navigation
  azi: '<path d="M4 10.2 12 3.5l8 6.7"/><path d="M6 8.6V19a1.5 1.5 0 0 0 1.5 1.5H10V15h4v5.5h2.5A1.5 1.5 0 0 0 18 19V8.6"/>',
  top: '<path d="m3 17.5 6-6 4 4 8-8"/><path d="M15 7.5h6v6"/>',
  stiri: '<path d="M19 20H5a2 2 0 0 1-2-2V5a1 1 0 0 1 1-1h12a1 1 0 0 1 1 1v13a2 2 0 0 0 2 2 2 2 0 0 0 2-2V9h-4"/><path d="M7 8h6M7 12h6M7 16h3"/>',
  cauta: '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m20 20-4.8-4.8"/>',
  scor: '<path d="M7.5 4h9v5.5a4.5 4.5 0 0 1-9 0z"/><path d="M16.5 6H20v1.2a3.8 3.8 0 0 1-3.9 3.8"/><path d="M7.5 6H4v1.2a3.8 3.8 0 0 0 3.9 3.8"/><path d="M12 14v3.5"/><path d="M8.5 20.5h7"/><path d="M9.6 20.5c0-1.7 1-3 2.4-3s2.4 1.3 2.4 3"/>',
  pozitii: '<rect x="3" y="7" width="18" height="13" rx="2.5"/><path d="M8.5 7V5.5A1.5 1.5 0 0 1 10 4h4a1.5 1.5 0 0 1 1.5 1.5V7"/><path d="M3 12.5h18"/><path d="M12 11.5v2"/>',
  invata: '<path d="M12 6.8C10.3 5.3 7.8 4.5 3.5 4.5v14c4.3 0 6.8.8 8.5 2.3 1.7-1.5 4.2-2.3 8.5-2.3v-14c-4.3 0-6.8.8-8.5 2.3z"/><path d="M12 6.8v14"/>',
  setari: '<path d="M10.21 5.34 10.56 2.91A9.2 9.2 0 0 1 13.44 2.91L13.79 5.34A6.9 6.9 0 0 1 15.45 6.02L17.41 4.56A9.2 9.2 0 0 1 19.44 6.59L17.98 8.55A6.9 6.9 0 0 1 18.66 10.21L21.09 10.56A9.2 9.2 0 0 1 21.09 13.44L18.66 13.79A6.9 6.9 0 0 1 17.98 15.45L19.44 17.41A9.2 9.2 0 0 1 17.41 19.44L15.45 17.98A6.9 6.9 0 0 1 13.79 18.66L13.44 21.09A9.2 9.2 0 0 1 10.56 21.09L10.21 18.66A6.9 6.9 0 0 1 8.55 17.98L6.59 19.44A9.2 9.2 0 0 1 4.56 17.41L6.02 15.45A6.9 6.9 0 0 1 5.34 13.79L2.91 13.44A9.2 9.2 0 0 1 2.91 10.56L5.34 10.21A6.9 6.9 0 0 1 6.02 8.55L4.56 6.59A9.2 9.2 0 0 1 6.59 4.56L8.55 6.02A6.9 6.9 0 0 1 10.21 5.34Z"/><circle cx="12" cy="12" r="2.8"/>',
  more: '<circle cx="5.5" cy="12" r="1.7" fill="currentColor" stroke="none"/><circle cx="12" cy="12" r="1.7" fill="currentColor" stroke="none"/><circle cx="18.5" cy="12" r="1.7" fill="currentColor" stroke="none"/>',
  // actions & states
  star: '<path d="M12 3.2 14.41 9.28 20.94 9.7 15.9 13.87 17.53 20.2 12 16.7 6.47 20.2 8.1 13.87 3.06 9.7 9.59 9.28Z"/>',
  "star-filled": '<path fill="currentColor" d="M12 3.2 14.41 9.28 20.94 9.7 15.9 13.87 17.53 20.2 12 16.7 6.47 20.2 8.1 13.87 3.06 9.7 9.59 9.28Z"/>',
  copy: '<rect x="8.5" y="8.5" width="12" height="12" rx="2"/><path d="M15.5 8.5v-3a2 2 0 0 0-2-2h-8a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h3"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  info: `<circle cx="12" cy="12" r="9"/><path d="M12 11v5.5"/><path ${DOT} d="M12 7.6h.01"/>`,
  warning: `<path d="M10.3 4.3 2.7 17.6a2 2 0 0 0 1.7 3h15.2a2 2 0 0 0 1.7-3L13.7 4.3a2 2 0 0 0-3.4 0z"/><path d="M12 9.5v4.2"/><path ${DOT} d="M12 17.2h.01"/>`,
  "arrow-up": '<path d="M12 19.5v-15"/><path d="m5.5 11 6.5-6.5 6.5 6.5"/>',
  "arrow-down": '<path d="M12 4.5v15"/><path d="m18.5 13-6.5 6.5L5.5 13"/>',
  external: '<path d="M14 4h6v6"/><path d="m20 4-9 9"/><path d="M18 13.5V18a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4.5"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  refresh: '<path d="M20 12a8 8 0 1 1-2.34-5.66L20 9"/><path d="M20 4v5h-5"/>',
  "chevron-right": '<path d="m9.5 6 6 6-6 6"/>',
  "chevron-left": '<path d="m14.5 6-6 6 6 6"/>',
  "chevron-down": '<path d="m6 9.5 6 6 6-6"/>',
  "chevron-up": '<path d="m6 14.5 6-6 6 6"/>',
  check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  trash: '<path d="M4 7h16"/><path d="M9 7V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/><path d="m6.5 7 .8 12a1.5 1.5 0 0 0 1.5 1.4h6.4a1.5 1.5 0 0 0 1.5-1.4l.8-12"/><path d="M10 11v6M14 11v6"/>',
  edit: '<path d="M15.2 5.2a2.1 2.1 0 0 1 3 3L8 18.4 4 19.5l1.1-4z"/><path d="m13.5 7 3 3"/>',
  bell: '<path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 1.5h-15z"/><path d="M10 20.5a2 2 0 0 0 4 0"/>',
  calendar: '<rect x="3.5" y="5" width="17" height="15.5" rx="2"/><path d="M3.5 9.5h17M8 3v4M16 3v4"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
  filter: '<path d="M4 5h16l-6 7.5V19l-4-1.5v-5z"/>',
  sliders: '<path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx="16" cy="7" r="2"/><circle cx="10" cy="17" r="2"/>',
  logout: '<path d="M9 20H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h3"/><path d="m16 16 4-4-4-4"/><path d="M20 12H10"/>',
  download: '<path d="M12 4v11"/><path d="M7.5 10.5 12 15l4.5-4.5"/><path d="M5 19.5h14"/>',
  share: '<path d="M12 3.5v11"/><path d="m8 7 4-4 4 4"/><path d="M7 10.5H5.5v10h13v-10H17"/>',
  zap: '<path d="M13 3 5 13.5h6l-1 7.5 8-10.5h-6z"/>',
  activity: '<path d="M3 12h4l2.5-6 5 12 2.5-6h4"/>',
  target: `<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="4.5"/><path ${DOT} d="M12 12h.01"/>`,
  candles: '<path d="M7 3.5v3M7 15.5v4M12 2.5v2M12 12.5v3M17 5v3M17 16.5v3"/><rect x="5" y="6.5" width="4" height="9" rx="1"/><rect x="10" y="4.5" width="4" height="8" rx="1"/><rect x="15" y="8" width="4" height="8.5" rx="1"/>',
  help: `<circle cx="12" cy="12" r="9"/><path d="M9.6 9.5a2.5 2.5 0 1 1 3.4 2.3c-.6.3-1 .8-1 1.4v.4"/><path ${DOT} d="M12 16.9h.01"/>`,
  tool: '<path d="M14.08 12.18 7.09 19.17A1.6 1.6 0 0 1 4.83 16.91L11.82 9.92A4.6 4.6 0 0 1 17.94 3.83L16.1 5.67 18.33 7.9 20.17 6.06A4.6 4.6 0 0 1 14.08 12.18Z"/>',
  "wifi-off": `<path d="M2.5 8.8a15 15 0 0 1 4-2.4M10.2 5.2A15 15 0 0 1 21.5 8.8"/><path d="M5.6 12.2a10 10 0 0 1 3-1.8M14.3 10.5a10 10 0 0 1 4.1 1.7"/><path d="M8.8 15.5a5 5 0 0 1 6.4 0"/><path ${DOT} d="M12 19h.01"/><path d="m3.5 3.5 17 17"/>`,
  lock: '<rect x="5" y="10.5" width="14" height="10" rx="2"/><path d="M8 10.5v-3a4 4 0 0 1 8 0v3"/>',
  phone: '<rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M11 18.5h2"/>',
  "dots-v": '<circle cx="12" cy="5.5" r="1.7" fill="currentColor" stroke="none"/><circle cx="12" cy="12" r="1.7" fill="currentColor" stroke="none"/><circle cx="12" cy="18.5" r="1.7" fill="currentColor" stroke="none"/>',
};

/** Full SVG markup for an icon. */
export function svg(name, { size = 24, cls = "" } = {}) {
  const body = Object.hasOwn(P, name) ? P[name] : "";
  return `<svg class="ic${cls ? " " + cls : ""}" viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${body}</svg>`;
}

/** name -> full <svg> string (24px). */
export const ICONS = Object.fromEntries(Object.keys(P).map((k) => [k, svg(k)]));

/** Icon names. */
export const ICON_NAMES = Object.keys(P);

/**
 * SVG element for an icon. Decorative by default (aria-hidden); pass label for a
 * meaningful standalone icon. Size defaults to 20px (CSS may override via .ic sizing).
 */
const templates = new Map();

export function icon(name, { size = 20, cls = "", label } = {}) {
  if (!Object.hasOwn(P, name)) console.warn(`icon: unknown "${name}"`);
  const key = `${name}|${size}|${cls}`;
  let t = templates.get(key);
  if (!t) {
    t = document.createElement("template");
    t.innerHTML = svg(name, { size, cls });
    templates.set(key, t);
  }
  const el = t.content.firstElementChild.cloneNode(true);
  if (label) {
    el.removeAttribute("aria-hidden");
    el.setAttribute("role", "img");
    el.setAttribute("aria-label", label);
  }
  return el;
}

/**
 * App mark: the icon's T-triangle monogram without its tile (it sits on the rail's --panel). A white
 * T that is also a hammer candle, next to the green buy triangle. The gradients and shapes are
 * web/icons/icon.svg's, verbatim (tools/make_icons.py draws them; web/tests/sw.test.mjs checks).
 */
export const LOGO = `<svg class="logo" viewBox="64 64 384 384" width="36" height="36" aria-hidden="true" focusable="false">
<defs>
<linearGradient id="tr-ink" x1="0" y1="104" x2="0" y2="412" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#ffffff"/><stop offset="1" stop-color="#e1e7ee"/></linearGradient>
<linearGradient id="tr-up" x1="0" y1="279" x2="0" y2="408" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#2ebaac"/><stop offset="1" stop-color="#1e9288"/></linearGradient>
</defs>
<path fill="url(#tr-ink)" d="M95 104L335 104A16 16 0 0 1 351 120L351 184A16 16 0 0 1 335 200L247 200L247 380A32 32 0 0 1 183 380L183 200L95 200A16 16 0 0 1 79 184L79 120A16 16 0 0 1 95 104Z"/>
<path fill="url(#tr-up)" d="M373.99 286.5L431.15 385.5A15 15 0 0 1 418.16 408L303.84 408A15 15 0 0 1 290.85 385.5L348.01 286.5A15 15 0 0 1 373.99 286.5Z"/>
</svg>`;
