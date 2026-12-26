import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { LINE_CHARS, exactClock, isNew, linesProblem, openTalk, talkName, talkText } from './talkLines';
import { talkProblem } from './songs';

const details = {
  voices: { Ann: 'a warm woman', Ben: 'a calm man' },
  lines: [
    { music: 'assets/song.wav', from_s: 0, to_s: 14, under: true, start_s: 0 },
    { speaker: 'Ann', text: 'Welcome.' }, { speaker: 'Ben', text: 'Thanks.', how: 'amused' }, { music: 'song/b.wav', from_s: 65.5, to_s: 92 }, { music: 'song/c.wav' },
  ],
};

describe('a podcast line by line', () => {
  it('is written the way the music studio reads it', () => {
    const { voices, lines } = openTalk(details);
    expect(talkText(voices, lines).split('\n')).toEqual([
      '[Music: assets/song.wav 0:00-0:14 under]', 'Ann: Welcome.', 'Ben (amused): Thanks.', '[Music: song/b.wav 1:05.5-1:32]', '[Music: song/c.wav]',
    ]);
    expect(exactClock(59.999)).toBe('1:00');
  });

  it('keeps a line on one line and its mood without brackets', () => {
    const { voices, lines } = openTalk(details);
    expect(talkText(voices, [{ ...lines[1], text: 'One\n two', how: '(sad)' }])).toBe('Ann (sad): One two');
  });

  it('knows which lines have to be spoken', () => {
    const { voices, lines } = openTalk(details);
    expect(lines.filter((line) => isNew(line, voices, details.voices))).toHaveLength(0);
    expect(isNew({ ...lines[1], text: 'Hello.' }, voices, details.voices)).toBe(true);
    expect(isNew({ ...lines[1], again: true }, voices, details.voices)).toBe(true);
    expect(isNew({ ...lines[1], voice: 1 }, voices, details.voices)).toBe(true);
    expect(isNew(lines[1], [{ ...voices[0], name: 'Anna' }, voices[1]], details.voices), 'another name, the same person').toBe(false);
    expect(isNew(lines[1], [{ ...voices[0], how: 'an old woman' }, voices[1]], details.voices)).toBe(true);
  });

  it('says why it cannot be saved', () => {
    const { voices, lines } = openTalk(details);
    expect(linesProblem(voices, lines)).toBe('');
    expect(linesProblem(voices, [lines[0]])).toBe('Nobody says anything yet.');
    expect(linesProblem(voices, [{ ...lines[1], text: ' ' }])).toBe('Line 1 has no words.');
    expect(linesProblem(voices, [lines[1], { ...lines[3], to: 3 }])).toBe('The music of line 2 must end after it begins.');
    expect(linesProblem(voices, [lines[1], { ...lines[3], to: null }])).toBe('Say where the music of line 2 ends.');
  });

  it('gives the next take the same name, and lets music stand first', () => {
    expect(talkName('assets/porch-talk-2.wav')).toBe('porch-talk');
    const voices = [{ id: 0, name: 'Ann', how: 'warm' }];
    expect(talkProblem(voices, '[Music: a.wav 0:00-0:14 under]\nAnn: Hi.')).toBe('');
    expect(talkProblem(voices, '[Music: a.wav]')).toBe('Write what they say.');
  });

  it('allows as much in a line as the studio leaves in one piece', () => {
    expect(readFileSync('../gateway/studio/music.py', 'utf8')).toMatch(new RegExp(`LINE_CHARS, SCRIPT_LINES = ${LINE_CHARS},`));
  });
});
