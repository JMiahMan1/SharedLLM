export interface ContrastFinding { page: string; text: string; ratio: number; fg: string; bg: string; cls: string }

/** Runs in the page: contrast of every visible text element against its painted background. */
export function measureContrast(minText: number): ContrastFinding[] {
  type RGBA = [number, number, number, number];
  // Computed colors come back as rgb(), oklch() or color-mix() results; a
  // canvas turns any of them into rgba.
  const ctx = document.createElement('canvas').getContext('2d', { willReadFrequently: true })!;
  const parse = (c: string): RGBA | null => {
    const m = c.match(/(rgba?|oklch|oklab|color|lab|lch|hsla?)\([^)]*\)/);
    if (!m) return null;
    ctx.clearRect(0, 0, 1, 1);
    ctx.fillStyle = '#000';
    ctx.fillStyle = m[0];
    ctx.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
    return [r, g, b, a / 255];
  };
  const over = (top: RGBA, under: RGBA): RGBA => {
    const a = top[3] + under[3] * (1 - top[3]);
    if (a === 0) return [0, 0, 0, 0];
    const mix = (i: number) => (top[i] * top[3] + under[i] * under[3] * (1 - top[3])) / a;
    return [mix(0), mix(1), mix(2), a];
  };
  const lum = (c: RGBA) => {
    const f = (x: number) => { const s = x / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4; };
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]);
  };
  const layer = (el: Element): RGBA | null => {
    const cs = getComputedStyle(el);
    const bg = parse(cs.backgroundColor);
    if (bg && bg[3] > 0) return bg;
    // Glass surfaces paint a gradient; its first stop stands in for the fill.
    const img = cs.backgroundImage;
    if (img && img.includes('gradient') && !img.includes('radial')) {
      const first = parse(img.slice(img.indexOf('(') + 1));
      if (first) return first;
    }
    return null;
  };
  const backdrop = (el: Element): RGBA => {
    const layers: RGBA[] = [];
    for (let e: Element | null = el; e; e = e.parentElement) {
      const l = layer(e);
      if (l) { layers.push(l); if (l[3] >= 1) break; }
    }
    let base: RGBA = parse(getComputedStyle(document.body).backgroundColor) ?? [0, 0, 0, 1];
    if (base[3] < 1) base = over(base, [255, 255, 255, 1]);
    return layers.reverse().reduce((acc, l) => over(l, acc), base);
  };
  const out: ContrastFinding[] = [];
  const seen = new Set<string>();
  for (const el of Array.from(document.querySelectorAll('body *'))) {
    const hasText = Array.from(el.childNodes).some((n) => n.nodeType === 3 && n.textContent!.trim().length > 1);
    if (!hasText) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    const cs = getComputedStyle(el);
    if (cs.visibility === 'hidden' || Number(cs.opacity) < 0.3) continue;
    let hidden = false;
    for (let e: Element | null = el; e; e = e.parentElement) {
      if (Number(getComputedStyle(e).opacity) < 0.3) { hidden = true; break; }
    }
    if (hidden) continue;
    // Gradient-clipped text (and transparent text inside it) paints the
    // clipping element's gradient; its first stop stands in for the color.
    let clipper: Element | null = null;
    for (let e: Element | null = el; e && !clipper; e = e.parentElement) {
      const s = getComputedStyle(e);
      if (s.backgroundClip === 'text' || s.webkitBackgroundClip === 'text') clipper = e;
    }
    const fgRaw = clipper
      ? parse(getComputedStyle(clipper).backgroundImage.slice(getComputedStyle(clipper).backgroundImage.indexOf('(') + 1))
      : parse(cs.color);
    if (!fgRaw) continue;
    const bg = backdrop(clipper?.parentElement ?? el);
    const fg = over(fgRaw, bg);
    const a = lum(fg), b = lum(bg);
    const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    if (ratio >= minText) continue;
    const text = (el.textContent || '').trim().slice(0, 40);
    const key = `${el.className}|${text}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({
      page: location.pathname, text, ratio: Math.round(ratio * 100) / 100,
      fg: cs.color, bg: `rgb(${bg.slice(0, 3).map(Math.round).join(',')})`,
      cls: String(el.className).slice(0, 160),
    });
  }
  return out;
}
