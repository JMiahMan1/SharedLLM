/** Holds the dictionary and does the checking away from the typing. Nothing written here leaves the device. */
import nspell from 'nspell';
import affUrl from '../../../node_modules/dictionary-en/index.aff?url';
import dicUrl from '../../../node_modules/dictionary-en/index.dic?url';
import { findMistakes, suggestionsFor, type Span } from './spelling';

export type SpellingRequest =
  | { id: number; ask: 'check'; text: string; known: string[]; protectedSpans: Span[] }
  | { id: number; ask: 'suggest'; word: string };

async function file(url: string): Promise<string> {
  const answer = await fetch(url);
  if (!answer.ok) throw new Error(`The dictionary did not load (${answer.status})`);
  return answer.text();
}

let dictionary: Promise<ReturnType<typeof nspell>> | null = null;

function speller() {
  dictionary ??= Promise.all([file(affUrl), file(dicUrl)]).then(([aff, dic]) => nspell(aff, dic));
  // A dictionary that did not load (no network yet) is asked for again next time.
  dictionary.catch(() => { dictionary = null; });
  return dictionary;
}

self.onmessage = async ({ data }: MessageEvent<SpellingRequest>) => {
  try {
    const spell = await speller();
    const result = data.ask === 'check'
      ? findMistakes(data.text, spell, data.known, data.protectedSpans)
      : suggestionsFor(data.word, spell);
    self.postMessage({ id: data.id, result });
  } catch (error) {
    self.postMessage({ id: data.id, error: String(error) });
  }
};
