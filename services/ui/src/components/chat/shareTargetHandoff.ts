/**
 * One-shot handoff: a text shared in from another app, staged for a specific
 * family conversation. ChatPanel takes it when that conversation opens and puts
 * it in the message field (above nothing, below any text already written).
 */
let pending: { token: string; text: string } | null = null;

export function stageShareText(token: string, text: string): void {
  if (!token || !text) return;
  pending = { token, text };
}

/** Take the staged text for a conversation, once. */
export function takeStagedShareText(token: string): string | null {
  if (!pending || pending.token !== token) return null;
  const text = pending.text;
  pending = null;
  return text || null;
}

/** Drop any staged text (cancel). */
export function clearStagedShareText(): void {
  pending = null;
}

/** For tests. */
export function peekStagedShareText(): { token: string; text: string } | null {
  return pending;
}
