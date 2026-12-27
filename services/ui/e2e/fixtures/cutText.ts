import type { Page } from '@playwright/test';

/**
 * Text a person cannot read in full: cut with an ellipsis or a line limit,
 * hidden behind the edge of a box, off the screen, covered by something else,
 * a field's hint or value wider than the field, or smaller than 12px. Unlike
 * the shared audit it does not accept "..." as a design: a deliberate preview
 * sits inside `[data-preview]`, next to a control that shows all of it.
 * An open dialog is audited by itself; otherwise `scope` (a page's own area),
 * or the whole body.
 */
export function findCutText(scope?: string): string[] {
  const out = new Set<string>();
  // The page that crashed has readable words of its own: a test once passed on it.
  if (/This screen could not be shown/.test(document.body.innerText)) out.add('the screen crashed');
  const short = (t: string) => t.trim().replace(/\s+/g, ' ').slice(0, 60);
  const root =
    [...document.querySelectorAll<HTMLElement>('[role="dialog"][aria-modal="true"]')].at(-1) ??
    (scope ? document.querySelector<HTMLElement>(scope) : null) ??
    document.body;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const vw = document.documentElement.clientWidth;
  const vh = window.innerHeight;
  /** A bar that stays at the edge of the same scroller: the words behind it come out by scrolling. */
  const passes = (over: Element, el: Element) => {
    let bar: Element | null = over;
    while (bar && getComputedStyle(bar).position !== 'sticky') bar = bar.parentElement;
    return !!bar?.parentElement?.contains(el);
  };
  /** A bar fixed to the top or bottom of the screen: fine when the page still scrolls far enough to bring the line out. */
  const scrollsOut = (over: Element, el: Element, line: DOMRect) => {
    let bar: Element | null = over;
    while (bar && getComputedStyle(bar).position !== 'fixed') bar = bar.parentElement;
    if (!bar || bar.contains(el)) return false;
    let page: Element | null = el.parentElement;
    while (page && !(/(auto|scroll)/.test(getComputedStyle(page).overflowY) && page.scrollHeight > page.clientHeight)) page = page.parentElement;
    page ??= document.scrollingElement!;
    const edge = bar.getBoundingClientRect();
    return edge.top > vh / 2
      ? page.scrollHeight - page.clientHeight - page.scrollTop >= line.bottom - edge.top
      : page.scrollTop >= edge.bottom - line.top;
  };
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const text = short(node.textContent ?? '');
    const el = node.parentElement;
    if (!text || !el || !el.checkVisibility() || /^(SCRIPT|STYLE|OPTION|TITLE|TEXTAREA)$/.test(el.tagName) || el.closest('.sr-only, [aria-hidden="true"], svg')) continue;
    const style = getComputedStyle(el);
    const box = el.getBoundingClientRect();
    // One pixel wide: words for a screen reader only (also when only one screen size has them that way).
    if (style.visibility === 'hidden' || box.width <= 1 || box.height <= 1) continue;
    const range = document.createRange();
    range.selectNodeContents(node);
    const lines = [...range.getClientRects()].filter((r) => r.width > 0 && r.height > 0);
    if (!lines.length) continue;
    if (parseFloat(style.fontSize) < 12) out.add(`tiny ${parseFloat(style.fontSize)}px: "${text}"`);
    const left = Math.min(...lines.map((r) => r.left));
    const right = Math.max(...lines.map((r) => r.right));
    const bottom = Math.max(...lines.map((r) => r.bottom));
    const slides = (() => { for (let up = el.parentElement; up; up = up.parentElement) if (/overflow-x-auto/.test(String(up.className))) return true; return false; })();
    if (!slides && (left < -1 || right > vw + 1)) out.add(`off the screen: "${text}"`);
    if (!el.closest('[data-preview]')) {
      for (let up: HTMLElement | null = el; up && up !== root.parentElement; up = up.parentElement) {
        const s = getComputedStyle(up);
        const b = up.getBoundingClientRect();
        const hides = (o: string) => o === 'hidden' || o === 'clip';
        if (hides(s.overflowX) && (right > b.right + 1 || left < b.left - 1)) { out.add(`cut at the side: "${text}"`); break; }
        if (hides(s.overflowY) && bottom > b.bottom + 2 && up.scrollHeight > up.clientHeight + 2) { out.add(`cut at the bottom: "${text}"`); break; }
        if (s.position === 'fixed' || /(auto|scroll)/.test(`${s.overflowX} ${s.overflowY}`)) break; // no box further out cuts it
      }
    }
    // Something else drawn over the words (only for words inside the screen and inside their scroller).
    const line = lines[0];
    const [x, y] = [line.left + line.width / 2, line.top + line.height / 2];
    let clip = { top: 0, bottom: vh };
    let [from, to] = [0, vw];
    for (let up = el.parentElement; up; up = up.parentElement) {
      if (/(auto|scroll|hidden)/.test(getComputedStyle(up).overflowY)) {
        const b = up.getBoundingClientRect();
        clip = { top: Math.max(clip.top, b.top), bottom: Math.min(clip.bottom, b.bottom) };
      }
      // In a row that slides sideways, what has slid past its edge is not covered: it comes back with a finger.
      if (/(auto|scroll)/.test(getComputedStyle(up).overflowX) && up.scrollWidth > up.clientWidth) {
        const b = up.getBoundingClientRect();
        [from, to] = [Math.max(from, b.left), Math.min(to, b.right)];
      }
    }
    if (x > from && x < to && line.top >= clip.top && line.bottom <= clip.bottom && style.pointerEvents !== 'none') {
      const over = document.elementFromPoint(x, y);
      if (over && !el.contains(over) && !over.contains(el) && !over.closest('label')?.contains(el) && !passes(over, el) && !scrollsOut(over, el, line)) out.add(`covered by <${over.tagName.toLowerCase()}> "${short(over.textContent ?? '')}": "${text}"`);
    }
  }
  const pen = document.createElement('canvas').getContext('2d')!;
  for (const field of root.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>('input:not([type="checkbox"]):not([type="radio"]):not([type="range"]):not([type="file"]):not([type="hidden"]):not([type="password"]), textarea')) {
    if (!field.getBoundingClientRect().width || !field.checkVisibility({ visibilityProperty: true })) continue;
    const s = getComputedStyle(field);
    const room = field.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight);
    pen.font = `${s.fontWeight} ${s.fontSize} ${s.fontFamily}`;
    const rows = field.tagName === 'TEXTAREA' ? Math.max(1, Math.floor(field.clientHeight / parseFloat(s.lineHeight || '20'))) : 1;
    if (!field.value && field.placeholder && pen.measureText(field.placeholder).width > room * rows + 1) out.add(`hint too long for its field: "${field.placeholder}"`);
    if (parseFloat(s.fontSize) < 16) out.add(`field under 16px: "${field.placeholder || field.getAttribute('aria-label') || field.type}"`);
  }
  for (const select of root.querySelectorAll<HTMLSelectElement>('select')) {
    const s = getComputedStyle(select);
    const chosen = select.selectedOptions[0]?.text.trim() ?? '';
    if (!select.clientWidth) continue;
    const room = select.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight);
    // Long choices wrap: the words, set in the same width and type, must not need more than the box has.
    const copy = document.createElement('div');
    copy.style.cssText = `position:absolute;visibility:hidden;width:${room}px;font:${s.font};letter-spacing:${s.letterSpacing};line-height:${s.lineHeight};white-space:${s.whiteSpace};overflow-wrap:${s.overflowWrap}`;
    copy.textContent = chosen;
    document.body.append(copy);
    if (copy.scrollWidth > room + 1 || copy.offsetHeight > select.clientHeight - parseFloat(s.paddingTop) - parseFloat(s.paddingBottom) + 2) out.add(`choice cut: "${chosen}"`);
    copy.remove();
  }
  return [...out];
}

/** The phone's own "Font size" setting: every text grows, boxes and gaps do not, as in Android's WebView. */
export async function enlargeText(page: Page, factor: number): Promise<void> {
  if (factor === 1) return;
  // A transition would report the old size for a moment, and the text would grow twice.
  await page.addStyleTag({ content: '*, *::before, *::after { transition: none !important; }' });
  await page.evaluate((f) => {
    const all = [...document.querySelectorAll<HTMLElement>('body, body *')].filter((el) => !el.closest('svg'));
    for (const el of all) if (el.dataset.zoomed) { el.style.removeProperty('font-size'); el.style.removeProperty('line-height'); }
    const sizes = all.map((el) => [parseFloat(getComputedStyle(el).fontSize), parseFloat(getComputedStyle(el).lineHeight)]);
    all.forEach((el, i) => {
      el.dataset.zoomed = '1';
      el.style.setProperty('font-size', `${sizes[i][0] * f}px`, 'important');
      if (sizes[i][1]) el.style.setProperty('line-height', `${sizes[i][1] * f}px`, 'important');
    });
  }, factor);
}

/**
 * Text that is whole but still unreadable: a short word broken in the middle,
 * words lying on other words, and buttons that overlap each other or are
 * smaller than the words on them. Run it next to `findCutText`.
 */
export function findCollisions(scope?: string): string[] {
  const root = (scope && document.querySelector<HTMLElement>(scope)) || document.body;
  const found: string[] = [];
  const say = (text: string) => { if (found.length < 40 && !found.includes(text)) found.push(text); };
  const short = (text: string) => text.replace(/\s+/g, ' ').trim().slice(0, 40);
  const floats = (el: Element | null): boolean => {
    for (let at = el; at && at !== root; at = at.parentElement) {
      const style = getComputedStyle(at);
      if (/^(absolute|fixed|sticky)$/.test(style.position) || style.transform !== 'none') return true;
      if (at !== el && /auto|scroll|hidden|clip/.test(style.overflowX + style.overflowY)) return true;
    }
    return false;
  };
  const lines: Array<{ el: Element; text: string; box: DOMRect }> = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const el = node.parentElement;
    const text = node.textContent ?? '';
    if (!el || !text.trim() || !el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
    if (el.closest('option, script, style, svg, .sr-only, [class*="maplibregl"]')) continue;
    const range = document.createRange();
    // Longer words than this may break: they fit on no small phone.
    for (const word of text.matchAll(/[\p{L}\p{N}]{2,14}/gu)) {
      // Part of a longer run without a space: an address, an e-mail, a hyphenated name.
      const run = (text.slice(0, word.index).match(/\S*$/)?.[0] ?? '') + (text.slice(word.index).match(/^\S*/)?.[0] ?? '');
      if (run.length > 18 || /[/@_]/.test(run)) continue;
      range.setStart(node, word.index);
      range.setEnd(node, word.index + word[0].length);
      const tops = [...range.getClientRects()].filter((r) => r.width > 0).map((r) => r.top);
      if (tops.length > 1 && Math.max(...tops) - Math.min(...tops) > 6) say(`word broken in the middle: "${word[0]}" in "${short(text)}"`);
    }
    range.selectNodeContents(node);
    if (!floats(el)) for (const box of range.getClientRects()) if (box.width > 2 && box.height > 6) lines.push({ el, text: short(text), box });
  }
  for (let i = 0; i < lines.length; i += 1) {
    for (let j = i + 1; j < lines.length; j += 1) {
      const [a, b] = [lines[i], lines[j]];
      if (a.el === b.el) continue;
      const wide = Math.min(a.box.right, b.box.right) - Math.max(a.box.left, b.box.left);
      const high = Math.min(a.box.bottom, b.box.bottom) - Math.max(a.box.top, b.box.top);
      if (wide > 2 && high > Math.min(a.box.height, b.box.height) * 0.5) say(`text on text: "${a.text}" and "${b.text}"`);
    }
  }
  for (const button of root.querySelectorAll<HTMLElement>('button, [role="tab"], a[href]')) {
    if (!button.checkVisibility() || getComputedStyle(button).display === 'inline') continue;
    const box = button.getBoundingClientRect();
    for (const line of lines) {
      if (!button.contains(line.el)) continue;
      if (line.box.left < box.left - 1 || line.box.right > box.right + 1) say(`text wider than its button: "${line.text}"`);
    }
    const next = button.nextElementSibling;
    if (next?.matches('button, [role="tab"]') && !floats(button) && !floats(next)) {
      const other = next.getBoundingClientRect();
      if (Math.min(box.right, other.right) - Math.max(box.left, other.left) > 1 && Math.min(box.bottom, other.bottom) - Math.max(box.top, other.top) > 1) {
        say(`buttons overlap: "${short(button.textContent ?? '')}" and "${short(next.textContent ?? '')}"`);
      }
    }
  }
  return found;
}
