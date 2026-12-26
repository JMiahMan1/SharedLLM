import type { openOfficeText } from './index';

/** Documents with unsaved words whose tab went away, for example because another page was opened. Kept until they are back. */
export interface Draft {
  opened: Awaited<ReturnType<typeof openOfficeText>>;
  words: Node[];
  /** Which file the words belong to. */
  print: string;
}

const drafts = new Map<string, Draft>();
const nameOf = (workspace: string, path: string) => `${workspace}\n${path}`;

export const keepDraft = (workspace: string, path: string, draft: Draft) => { drafts.set(nameOf(workspace, path), draft); };

export function takeDraft(workspace: string, path: string): Draft | undefined {
  const draft = drafts.get(nameOf(workspace, path));
  drafts.delete(nameOf(workspace, path));
  return draft;
}

/** Not a secret, only "is it the same file": FNV-1a over all bytes, with the length. */
export function fingerprint(bytes: ArrayBuffer): string {
  let hash = 0x811c9dc5;
  for (const byte of new Uint8Array(bytes)) hash = Math.imul(hash ^ byte, 0x01000193);
  return `${bytes.byteLength}-${(hash >>> 0).toString(16)}`;
}
