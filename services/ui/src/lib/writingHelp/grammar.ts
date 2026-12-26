/** Grammar, without a page or a network: which of the checker's remarks a writer gets to see. */
import { leftAlone, type Mistake, type Span } from './spelling';

/** One remark of the checker (Harper), in its own words. */
export interface Remark {
  start: number;
  end: number;
  rule: string;
  kind: string;
  message: string;
  /** What may stand there instead; '' takes the words out. */
  instead: string[];
}

/** Plain faults only. Style, dashes, formality and dialect are the writer's own: the tone is not corrected. */
const FAULTS = new Set(['Agreement', 'BoundaryError', 'Capitalization', 'Eggcorn', 'Grammar', 'Malapropism', 'Punctuation', 'Repetition', 'Typo', 'Usage', 'WordChoice']);
/** Faults the checker files under a kind that is mostly taste, and taste it files under faults. */
const ALSO = new Set(['AnA']);
const TASTE = /comma|dash|hyphen|ellips|quot|exclam|currency|spaces|title.?case|longsentence/i;

/** Very common slips the checker does not know. */
const OWN: { find: RegExp; instead: string; why: string }[] = [
  { find: /(?<!\bfor )\byour(?= (?:welcome(?=\s*(?:[.!?,)]|$|to\b|and\b))|not(?![-\w])|so(?![-\w])|the\b))/gi, instead: "you're", why: "Short for \"you are\": you're." },
  // "I am glad about your going to church" is right: only where a sentence or a part of one begins.
  { find: /(?<=^|[.!?,;:\n]\s?|\b(?:if|that|think|know|when|and|but|so|hope|because|sure|say|heard|where|what|since|while) )your(?= (?:going to|gonna)\b)/gi, instead: "you're", why: "Short for \"you are\": you're." },
  { find: /\bits(?= (?:raining|snowing|been\b|not(?![-\w])|okay\b|going to\b|getting\b|time (?:to|for)\b))/gi, instead: "it's", why: "Short for \"it is\" or \"it has\": it's." },
];

const sameCase = (as: string, word: string) => (/^\p{Lu}/u.test(as) ? word[0].toUpperCase() + word.slice(1) : word);

export function grammarMistakes(text: string, remarks: Remark[], protectedSpans: Span[] = []): Mistake[] {
  const away = [...protectedSpans, ...leftAlone(text)];
  const own = OWN.flatMap(({ find, instead, why }) => [...text.matchAll(find)].map((hit): Mistake => ({
    start: hit.index, end: hit.index + hit[0].length, word: hit[0], why, instead: [sameCase(hit[0], instead)],
  })));
  const theirs = remarks
    .filter(({ kind, rule }) => ALSO.has(rule) || (FAULTS.has(kind) && !TASTE.test(rule)))
    .map(({ start, end, message, instead, rule }): Mistake => {
      const word = text.slice(start, end);
      // It answers "A hour" with "AN".
      const fit = (one: string) => (rule === 'AnA' ? sameCase(word, one.toLowerCase()) : one);
      return { start, end, word, why: message.replace(/`([^`]*)`/g, '"$1"'), instead: [...new Set(instead.map(fit))].filter((one) => one && one !== word).slice(0, 4) };
    });
  const found: Mistake[] = [];
  for (const one of [...own, ...theirs].filter((m) => m.instead?.length && !/\n/.test(m.word))) {
    const touches = (other: Span) => one.start < other.end && other.start < one.end;
    if (!away.some(touches) && !found.some(touches)) found.push(one);
  }
  return found.sort((a, b) => a.start - b.start);
}

/** One list for the page; where both have something to say, the spelling comes first. */
export function together(spelling: Mistake[], grammar: Mistake[]): Mistake[] {
  return [...spelling, ...grammar.filter((one) => !spelling.some((other) => one.start < other.end && other.start < one.end))]
    .sort((a, b) => a.start - b.start);
}
