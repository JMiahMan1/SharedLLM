/**
 * Writing help while typing: spelling and grammar, both on the device.
 * No text is sent anywhere. The switch and "my words" are kept for each person.
 */
import { getServerOrigin } from '../serverUrl';
import { storageGetSync, storageSet } from '../storage';
import type { Mistake, Span } from './spelling';
import type { GrammarRequest } from './grammarWorker';
import type { SpellingRequest } from './spellingWorker';

export type { Mistake, Span } from './spelling';
export { useTextareaSpelling } from './useTextareaSpelling';
export type { AskedPlainWord } from './useTextareaSpelling';
export { useAutoCorrect } from './useAutoCorrect';

/** One worker and the answers it still owes. */
function helper<Request extends { id: number }>(start: () => Worker) {
  type Ask = Request extends unknown ? Omit<Request, 'id'> : never;
  let worker: Worker | null = null;
  let last = 0;
  const waiting = new Map<number, { resolve: (value: never) => void; reject: (error: Error) => void }>();
  const failAll = () => {
    worker?.terminate();
    worker = null;
    for (const one of waiting.values()) one.reject(new Error('The writing help stopped'));
    waiting.clear();
  };
  return <T>(request: Ask): Promise<T> => {
    if (!worker) {
      worker = start();
      worker.onerror = failAll;
      worker.onmessage = ({ data }: MessageEvent<{ id: number; result?: never; error?: string }>) => {
        const one = waiting.get(data.id);
        waiting.delete(data.id);
        if (data.error) one?.reject(new Error(data.error));
        else one?.resolve(data.result as never);
      };
    }
    last += 1;
    const id = last;
    return new Promise<T>((resolve, reject) => {
      waiting.set(id, { resolve: resolve as (value: never) => void, reject });
      worker?.postMessage({ ...request, id });
    });
  };
}

const ask = helper<SpellingRequest>(() => new Worker(new URL('./spellingWorker.ts', import.meta.url), { type: 'module' }));
const askGrammar = helper<GrammarRequest>(() => new Worker(new URL('./grammarWorker.ts', import.meta.url), { type: 'module' }));

export const checkSpelling = (text: string, known: string[], protectedSpans: Span[]) =>
  ask<Mistake[]>({ ask: 'check', text, known, protectedSpans });

/** The file sits beside the web pages of this app's own server, not in the phone app's update (nginx.conf, Dockerfile). */
export const checkGrammar = async (text: string, protectedSpans: Span[]) =>
  askGrammar<Mistake[]>({ file: `${getServerOrigin()}/grammar/harper.wasm?v=${__HARPER_VERSION__}`, text, protectedSpans });

export const suggestSpelling = (word: string) => ask<string[]>({ ask: 'suggest', word });

function mine(what: string): string {
  try {
    const { username } = JSON.parse(storageGetSync('jarvis_user') ?? '{}') as { username?: string };
    return `writing_help_${what}_${username ?? ''}`;
  } catch {
    return `writing_help_${what}_`;
  }
}

export const spellingOn = () => storageGetSync(mine('spelling')) !== 'off';
export const setSpellingOn = (on: boolean) => void storageSet(mine('spelling'), on ? 'on' : 'off');

export const autoCorrectOn = () => storageGetSync(mine('auto_correct')) === 'on';
export const setAutoCorrectOn = (on: boolean) => void storageSet(mine('auto_correct'), on ? 'on' : 'off');

export function myWords(): string[] {
  try {
    const words = JSON.parse(storageGetSync(mine('words')) ?? '[]') as unknown;
    return Array.isArray(words) ? words.filter((word): word is string => typeof word === 'string') : [];
  } catch {
    return [];
  }
}

export function addMyWord(word: string): void {
  void storageSet(mine('words'), JSON.stringify([...new Set([...myWords(), word])]));
}
export { together } from './grammar';
export { useImproveText, withChanges } from './useImproveText';
export type { TextChange } from './useImproveText';
export { getWritingVoice, saveWritingVoice, deleteWritingVoice, learnWritingVoice, learnWritingVoiceFromDocuments, writingVoiceError } from './writingVoice';
export type { WritingVoice, WritingVoiceDraft, LearnFromDocuments } from './writingVoice';
