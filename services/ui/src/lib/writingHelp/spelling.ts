/** Spelling, without a page or a network: which words to mark, and what to offer for one. */

export interface Span {
  start: number;
  end: number;
}

export interface Mistake extends Span {
  word: string;
  /** Grammar only: what is wrong, and what may stand there instead. */
  why?: string;
  instead?: string[];
}

/** What the dictionary (nspell) can say. */
export interface Speller {
  correct(word: string): boolean;
  suggest(word: string): string[];
}

/** Never marked: code, addresses, quoted words, dates and anything with a number in it. */
const LEFT_ALONE = [
  /```[\s\S]*?(?:```|$)/g,
  /`[^`\n]+`/g,
  /\]\([^)\s]*\)/g,
  /\b(?:https?:\/\/|www\.)\S+/gi,
  /\S+@\S+/g,
  /[@#/~]\S+/g,
  /\S*[\w-]\.\w+(?:\/\S*)?/g,
  /"[^"\n]*"|\u201c[^\u201d\n]*\u201d/g,
  /^>.*$/gm,
  /\S*\d\S*/g,
];

const WORD = /\p{L}[\p{L}\p{M}]*(?:['\u2019]\p{L}+)*/gu;

const plain = (word: string) => word.replace(/\u2019/g, "'");

export function leftAlone(text: string): Span[] {
  return LEFT_ALONE.flatMap((what) => [...text.matchAll(what)].map((m) => ({ start: m.index, end: m.index + m[0].length })));
}

/** A name in the middle of a sentence ("we met Aubree there"): the writer knows how it is spelled. */
function isName(text: string, start: number, word: string): boolean {
  if (!/^\p{Lu}\p{Ll}/u.test(word)) return false;
  const before = text.slice(0, start).replace(/["'\u201c\u2018(*_[]+$/, '');
  return /[^\s.!?:\n][ \t]+$/.test(before);
}

export function findMistakes(text: string, speller: Speller, known: Iterable<string> = [], protectedSpans: Span[] = []): Mistake[] {
  const fine = new Set([...known].map((word) => plain(word).toLowerCase()));
  const spans = [...protectedSpans, ...leftAlone(text)].sort((a, b) => a.start - b.start);
  const found: Mistake[] = [];
  let furthest = 0;
  let next = 0;
  for (const match of text.matchAll(WORD)) {
    const [start, end, word] = [match.index, match.index + match[0].length, plain(match[0])];
    while (next < spans.length && spans[next].start < end) furthest = Math.max(furthest, spans[next++].end);
    if (start < furthest) continue;
    // Single letters and short forms in capitals (NASA) are no words to look up.
    if (word.length < 2 || word === word.toUpperCase()) continue;
    const base = word.replace(/'s$/i, '');
    if (fine.has(word.toLowerCase()) || fine.has(base.toLowerCase()) || isName(text, start, word)) continue;
    if (speller.correct(word) || speller.correct(base)) continue;
    found.push({ start, end, word: match[0] });
  }
  return found;
}

/** Slips the dictionary's own order gets wrong. */
const COMMON: Record<string, string> = { alot: 'a lot', aswell: 'as well', infact: 'in fact', noone: 'no one' };

/** The likeliest first: two letters swapped is the most common slip of all. */
export function suggestionsFor(word: string, speller: Speller, limit = 5): string[] {
  const asked = plain(word);
  const swapped: string[] = [];
  for (let i = 0; i + 1 < asked.length; i += 1) {
    const one = asked.slice(0, i) + asked[i + 1] + asked[i] + asked.slice(i + 2);
    if (one !== asked && speller.correct(one)) swapped.push(one);
  }
  const common = COMMON[asked.toLowerCase()];
  return [...new Set([...(common ? [common] : []), ...swapped, ...speller.suggest(asked)])].slice(0, limit);
}
