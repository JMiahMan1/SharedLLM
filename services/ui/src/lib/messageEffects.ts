/**
 * "Send with an effect": hearts, confetti, fireworks or a gentle glow play once
 * over a message when the other person first sees it. Both chats use this list;
 * the family chat keeps the word beside the message (services/gateway/chat_effects.py),
 * the private chat seals it inside the message.
 */
export const EFFECTS = [
  { kind: 'hearts', emoji: '\u{1F496}', label: 'Hearts' },
  { kind: 'confetti', emoji: '\u{1F389}', label: 'Confetti' },
  { kind: 'fireworks', emoji: '\u{1F386}', label: 'Fireworks' },
  { kind: 'glow', emoji: '\u2728', label: 'Gentle glow' },
] as const;

export type EffectKind = (typeof EFFECTS)[number]['kind'];

/** The effect a message carries, or undefined for none or one this version does not know. */
export function readEffect(value: unknown): EffectKind | undefined {
  return EFFECTS.find((effect) => effect.kind === value)?.kind;
}

/** An effect plays only on a recent message: opening an old chat must not set off a week of fireworks. */
export const EFFECT_PLAYS_FOR_S = 24 * 60 * 60;
/** Most messages remembered as played; the oldest go first. */
const MAX_PLAYED = 300;
const PLAYED_KEY = 'jarvis_effects_played_v1';

function played(): string[] {
  try {
    const list: unknown = JSON.parse(window.localStorage.getItem(PLAYED_KEY) || '[]');
    return Array.isArray(list) ? list.filter((key): key is string => typeof key === 'string') : [];
  } catch {
    return [];
  }
}

/** Whether to play the effect of `key` ("conversation:message") now. True once per device; only the key is stored. */
export function takeEffectTurn(key: string, sentAt: number | undefined, now = Date.now() / 1000): boolean {
  if (!sentAt || now - sentAt > EFFECT_PLAYS_FOR_S) return false;
  const seen = played();
  if (seen.includes(key)) return false;
  try {
    window.localStorage.setItem(PLAYED_KEY, JSON.stringify([...seen, key].slice(-MAX_PLAYED)));
  } catch {
    // Without storage it may play again after a reload; that is all.
  }
  return true;
}
