/**
 * Writing help, first piece: spelling while typing, on the device.
 * No text is sent anywhere. The switch and "my words" are kept for each person.
 */
import { storageGetSync, storageSet } from '../storage';
import type { Mistake, Span } from './spelling';
import type { SpellingRequest } from './spellingWorker';

export type { Mistake, Span } from './spelling';
export { useTextareaSpelling } from './useTextareaSpelling';
export type { AskedPlainWord } from './useTextareaSpelling';

let worker: Worker | null = null;
let last = 0;
const waiting = new Map<number, { resolve: (value: never) => void; reject: (error: Error) => void }>();

function failAll() {
  worker?.terminate();
  worker = null;
  for (const one of waiting.values()) one.reject(new Error('The spelling check stopped'));
  waiting.clear();
}

type Ask<T> = T extends unknown ? Omit<T, 'id'> : never;

function ask<T>(request: Ask<SpellingRequest>): Promise<T> {
  if (!worker) {
    worker = new Worker(new URL('./spellingWorker.ts', import.meta.url), { type: 'module' });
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
}

export const checkSpelling = (text: string, known: string[], protectedSpans: Span[]) =>
  ask<Mistake[]>({ ask: 'check', text, known, protectedSpans });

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
export { useImproveText, withChanges } from './useImproveText';
export type { TextChange } from './useImproveText';
export { getWritingVoice, saveWritingVoice, deleteWritingVoice, learnWritingVoice, writingVoiceError } from './writingVoice';
export type { WritingVoice, WritingVoiceDraft } from './writingVoice';
