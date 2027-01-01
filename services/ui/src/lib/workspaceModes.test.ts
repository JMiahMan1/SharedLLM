import { describe, expect, it } from 'vitest';
import { Presentation } from 'lucide-react';
import { modeInfo, suggestMode, WORKSPACE_MODES } from './workspaceModes';

describe('the mode a workspace is suggested', () => {
  it.each([
    [['song/coming-home.mp3', 'song/loud.wav', 'lyrics.txt'], 'music'],
    [['letter.docx', 'plan.md'], 'writing'],
    [['src/app.py', 'src/b.ts', 'README.md'], 'code'],
    [['a.png', 'b.jpg'], 'pictures'],
    [['talk.pptx'], 'slides'],
    [['game.html'], 'games'],
    [['a.mp3', 'b.png', 'c.py', 'd.md', 'e.py', 'f.md'], 'everything'],
    [['data.bin'], 'everything'],
    [[], 'everything'],
  ])('%j is for %s', (paths, mode) => expect(suggestMode(paths)).toBe(mode));

  it('an unknown or missing mode shows everything', () => {
    expect(modeInfo('dancing').id).toBe('everything');
    expect(modeInfo(null).id).toBe('everything');
    expect(new Set(WORKSPACE_MODES.map((mode) => mode.id)).size).toBe(WORKSPACE_MODES.length);
  });

  it('social mode info returns the social mode', () => {
    expect(modeInfo('social').id).toBe('social');
    expect(modeInfo('social').label).toBe('Social');
    expect(modeInfo('social').hint).toBe('Generate and post images, text-on-background cards, devotionals, and videos');
  });

  it('social mode carries the icon, part, asks and main button it was given', () => {
    const social = WORKSPACE_MODES.find((mode) => mode.id === 'social');
    expect(social).toBeDefined();
    expect(social?.icon).toBe(Presentation);
    expect(social?.part).toBe('pictures');
    expect(social?.main).toEqual({ label: 'Social creator', short: 'Create', icon: Presentation });
    expect(social?.asks.length).toBeGreaterThan(0);
    expect(social?.asks).toEqual([
      'What topic or message should the post cover?',
      'Which platform and format (image, card, devotional, video)?',
    ]);
  });
});
