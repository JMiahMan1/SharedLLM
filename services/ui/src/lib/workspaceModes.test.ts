import { describe, expect, it } from 'vitest';
import { modeInfo, suggestMode, WORKSPACE_MODES } from './workspaceModes';

describe('the mode a workspace is suggested', () => {
  it.each([
    [['song/coming-home.mp3', 'song/loud.wav', 'lyrics.txt'], 'music'],
    [['letter.docx', 'plan.md'], 'writing'],
    [['src/app.py', 'src/b.ts', 'README.md'], 'code'],
    [['a.png', 'b.jpg'], 'pictures'],
    [['talk.pptx'], 'slides'],
    [['a.mp3', 'b.png', 'c.py', 'd.md', 'e.py', 'f.md'], 'everything'],
    [['data.bin'], 'everything'],
    [[], 'everything'],
    [['quote.png', 'card.jpg'], 'social'],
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
});
