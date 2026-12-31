import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * Readable labels (no text smaller than 12 px): the media feature and the
 * video-call overlay must not use Tailwind font-size utilities below 12px.
 * This guards the "text-xs (12px) floor" for these surfaces.
 */
const ROOT = resolve(__dirname, '../../../..');

const IN_SCOPE = [
  'src/features/media/components/KaraokeCastSheet.tsx',
  'src/features/media/components/MediaShortcuts.tsx',
  'src/features/media/components/MiniPlayer.tsx',
  'src/features/media/components/NowPlayingCard.tsx',
  'src/features/media/components/NowPlayingSheet.tsx',
  'src/features/media/components/OutputSheet.tsx',
  'src/features/media/components/QueueSheet.tsx',
  'src/features/media/pages/BookPage.tsx',
  'src/context/CallContext.tsx',
];

function sub12pxMatches(source: string): string[] {
  // Match Tailwind arbitrary font sizes like text-[10px], text-[9px], text-[11.5px]
  const re = /\btext-\[(\d+(?:\.\d+)?)px\]/g;
  const hits: string[] = [];
  for (const m of source.matchAll(re)) {
    if (parseFloat(m[1]) < 12) hits.push(m[0]);
  }
  return hits;
}

describe('readable labels: media and video-call overlay', () => {
  it.each(IN_SCOPE)('%s has no text smaller than 12px', (rel) => {
    const source = readFileSync(resolve(ROOT, rel), 'utf8');
    expect(sub12pxMatches(source)).toEqual([]);
  });
});
