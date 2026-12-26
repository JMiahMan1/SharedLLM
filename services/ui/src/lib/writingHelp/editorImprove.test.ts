import { describe, expect, it } from 'vitest';
import { splices } from './editorImprove';

/** The text after the splices, made the way the editor makes them: from the last to the first. */
const spliced = (before: string, after: string) => splices(before, after)
  .reverse()
  .reduce((text, one) => text.slice(0, one.start) + one.text + text.slice(one.end), before);

describe('splices', () => {
  it.each([
    ['one wrd here', 'one word here'],
    ['', 'new words'],
    ['gone soon', ''],
    ['a b c d', 'b c x d e'],
    ['first line\n\nsecnd line\n', 'the first line\n\nsecond long line\n'],
    ['one\ntwo', 'one two'],
    ['We was going to the the shop.', 'We were going to the shop today.'],
  ])('leads from %j to %j', (before, after) => {
    expect(spliced(before, after)).toBe(after);
  });

  it('touches only the words that differ', () => {
    expect(splices('keep bold wrd and a link', 'keep bold word and a link')).toEqual([{ start: 10, end: 13, text: 'word' }]);
    expect(splices('same\nsame', 'same\nsame')).toEqual([]);
  });
});
