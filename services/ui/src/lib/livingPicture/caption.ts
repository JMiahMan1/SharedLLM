/** The line of text and the date on a living picture, drawn the same way in the preview and in the saved film. */

import type { LivingPictureOptions } from './types';

const FONT = "Georgia, 'Times New Roman', serif";

/** The date as people write it: 2026-12-24 becomes December 24, 2026 (in the person's own language). */
export function dateLabel(date: string | undefined): string {
  const parts = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date ?? '');
  if (!parts) return date?.trim() ?? '';
  return new Date(Number(parts[1]), Number(parts[2]) - 1, Number(parts[3])).toLocaleDateString(undefined, { dateStyle: 'long' });
}

/** Break a text into lines that fit; a word longer than a line is broken inside. */
export function wrapLines(text: string, fits: (line: string) => boolean): string[] {
  const lines: string[] = [];
  let line = '';
  for (const word of text.trim().split(/\s+/).filter(Boolean)) {
    const joined = line ? `${line} ${word}` : word;
    if (fits(joined)) {
      line = joined;
      continue;
    }
    if (line) lines.push(line);
    line = '';
    for (const letter of word) {
      if (line && !fits(line + letter)) {
        lines.push(line);
        line = '';
      }
      line += letter;
    }
  }
  if (line) lines.push(line);
  return lines;
}

export function drawCaption(ctx: CanvasRenderingContext2D, width: number, height: number, options: Pick<LivingPictureOptions, 'text' | 'date'>): void {
  const text = options.text?.trim() ?? '';
  const date = dateLabel(options.date);
  if (!text && !date) return;
  const margin = Math.round(Math.min(width, height) * 0.06);
  let size = Math.max(9, Math.round(Math.min(width, height) * 0.075));
  let lines: string[];
  // A long line gets smaller letters rather than covering the picture.
  for (; ; size -= 1) {
    ctx.font = `italic 600 ${size}px ${FONT}`;
    lines = wrapLines(text, (line) => ctx.measureText(line).width <= width - 2 * margin);
    if (lines.length <= 2 || size <= Math.min(width, height) * 0.04) break;
  }
  const small = Math.max(8, Math.round(size * 0.62));
  const block = lines.length * size * 1.2 + (date ? small * 1.5 : 0);
  const shade = ctx.createLinearGradient(0, height - block - 3 * margin, 0, height);
  shade.addColorStop(0, 'rgba(0,0,0,0)');
  shade.addColorStop(1, 'rgba(0,0,0,0.62)');
  ctx.fillStyle = shade;
  ctx.fillRect(0, height - block - 3 * margin, width, block + 3 * margin);
  ctx.fillStyle = '#fff7ed';
  ctx.textAlign = 'left';
  ctx.textBaseline = 'alphabetic';
  let y = height - margin - block + size;
  for (const line of lines) {
    ctx.fillText(line, margin, y);
    y += size * 1.2;
  }
  if (date) {
    ctx.font = `500 ${small}px ${FONT}`;
    ctx.fillStyle = 'rgba(255,247,237,0.86)';
    ctx.fillText(date, margin, height - margin);
  }
}
