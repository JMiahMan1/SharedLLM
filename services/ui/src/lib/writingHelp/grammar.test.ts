import { describe, expect, it } from 'vitest';
import { grammarMistakes, together, type Remark } from './grammar';

const remark = (text: string, words: string, more: Partial<Remark> = {}): Remark => {
  const start = text.indexOf(words);
  return { start, end: start + words.length, rule: 'ModalOf', kind: 'WordChoice', message: 'Use `have` here.', instead: ['could have'], ...more };
};

describe('grammarMistakes', () => {
  it('says what is wrong and what may stand there', () => {
    const text = 'So good \u{1F600}\u{1F600} I could of danced.';
    const [one] = grammarMistakes(text, [remark(text, 'could of')]);
    expect(one).toMatchObject({ word: 'could of', instead: ['could have'], why: 'Use "have" here.' });
    expect(text.slice(one.start, one.end)).toBe('could of');
  });

  it('does not correct the tone', () => {
    const text = 'We are gonna sing, eat and laugh -- a lot.';
    const taste = [['Informal', 'Miscellaneous'], ['OxfordComma', 'Style'], ['Dashes', 'Formatting'], ['CommaFixes', 'Punctuation'], ['Yall', 'Regionalism']];
    expect(grammarMistakes(text, taste.map(([rule, kind]) => remark(text, 'gonna', { rule, kind })))).toEqual([]);
  });

  it('leaves quoted words, code, links and quoted mail alone', () => {
    const text = 'He said "I could of", `could of`\n> I could of\n';
    const all = [...text.matchAll(/could of/g)].map(({ index }) => remark(text, 'could of', { start: index, end: index + 8 }));
    expect(all).toHaveLength(3);
    expect(grammarMistakes(text, all)).toEqual([]);
    expect(grammarMistakes('I could of', [remark('I could of', 'could of')], [{ start: 0, end: 10 }])).toEqual([]);
  });

  it('writes "An" as people do, and shows nothing it has no answer for', () => {
    const text = 'A hour ago';
    expect(grammarMistakes(text, [remark(text, 'A', { rule: 'AnA', kind: 'Miscellaneous', instead: ['AN'] })])[0].instead).toEqual(['An']);
    expect(grammarMistakes(text, [remark(text, 'hour', { instead: ['hour', ''] })])).toEqual([]);
  });

  it('knows the slips of every day', () => {
    const words = (text: string) => grammarMistakes(text, []).map((one) => [one.word, one.instead?.[0]]);
    expect(words('Your welcome! Its raining, and your not here. Your the best.')).toEqual([['Your', "You're"], ['Its', "It's"], ['your', "you're"], ['Your', "You're"]]);
    expect(words('Your going to love it. I hope your going to come, and your gonna sing!')).toEqual([['Your', "You're"], ['your', "you're"], ['your', "you're"]]);
    expect(words('I am glad about your going to church. We talked of your going to college.')).toEqual([]);
    expect(words('Your dog wagged its tail. Your very own room, its time zone and its going rate. Thanks for your welcome. Your welcome letter came.')).toEqual([]);
  });

  it('gives the spelling the first word where both mark the same place', () => {
    const spelling = [{ start: 4, end: 8, word: 'dont' }];
    expect(together(spelling, [{ start: 0, end: 8, word: 'She dont' }, { start: 9, end: 12, word: 'see' }]).map((one) => one.word)).toEqual(['dont', 'see']);
  });
});
