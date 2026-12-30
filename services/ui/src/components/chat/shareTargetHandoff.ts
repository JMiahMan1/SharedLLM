/**
 * One-shot handoff: items shared in from another app, staged for a specific
 * family conversation. The message field (Composer) takes the text when that conversation opens
 * and puts it in the message field (below any text already written).
 * Attachments are shown in the attachment tray.
 */

import type { ShareTargetAttachment } from '../../plugins/shareTarget';

let pending: { token: string; text?: string; attachments: ShareTargetAttachment[] } | null = null;
const listeners = new Set<() => void>();

function notify(): void {
  listeners.forEach((fn) => fn());
}

export interface StagedShare {
  token: string;
  text?: string;
  attachments: ShareTargetAttachment[];
}

/** Stage a share for a specific conversation. */
export function stageShare(token: string, text: string | undefined, attachments: ShareTargetAttachment[]): void {
  if (!token) return;
  // Ignore if there's nothing to share (empty text and no attachments)
  const hasText = typeof text === 'string' && text.length > 0;
  const hasAttachments = attachments && attachments.length > 0;
  if (!hasText && !hasAttachments) return;
  pending = { token, text, attachments };
  notify();
}

/** Take the staged share for a conversation, once. */
export function takeStagedShare(token: string): { text?: string; attachments: ShareTargetAttachment[] } | null {
  if (!pending || pending.token !== token) return null;
  const result = { text: pending.text, attachments: pending.attachments };
  pending = null;
  return result;
}

/** For backward compatibility. */
export { takeStagedShare as takeStagedShareText };

/** Drop any staged share (cancel). */
export function clearStagedShare(): void {
  pending = null;
}

/** For backward compatibility. */
export { clearStagedShare as clearStagedShareText };

/** For tests. */
export function peekStagedShare(): { token: string; text?: string; attachments: ShareTargetAttachment[] } | null {
  return pending;
}

/** Subscribe to share staging changes . */
export function subscribeStagedShare(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}