/**
 * The playful emojis a call reaction may carry: the couple's (and the family's)
 * joy in a call. The list must match the gateway's allowlist
 * (services/gateway/calls.py, CALL_REACTIONS) — anything else the relay drops.
 */
export const CALL_REACTIONS = [
  { emoji: '❤️', label: 'Love' },
  { emoji: '💋', label: 'Kiss' },
  { emoji: '😂', label: 'Laugh' },
  { emoji: '👏', label: 'Applause' },
  { emoji: '🎉', label: 'Party' },
] as const;

export type CallReactionEmoji = (typeof CALL_REACTIONS)[number]['emoji'];

/** Whether an incoming signalling value is one of the known reaction emojis. */
export function isCallReaction(value: unknown): value is CallReactionEmoji {
  return CALL_REACTIONS.some((reaction) => reaction.emoji === value);
}