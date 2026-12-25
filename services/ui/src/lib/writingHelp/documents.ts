/** Writing help for Workspaces documents: the client side of the one shared
 * improve route (the same rules as the mail composer, one server function). */
import { apiClient } from '../../services/api';
import type { ImproveTextAnswer } from './useImproveText';

/** Ask the household's local model to improve document text. The text is
 * never logged or stored; nothing changes in the document by itself. */
export async function improveDocumentText(text: string): Promise<ImproveTextAnswer> {
  // The model may queue behind other work: allow far more than the usual 15 s.
  return (await apiClient.post('/api/documents/improve', { text }, { timeout: 180_000 })).data;
}

/** What a failed improve may say to the reader: the server's plain sentence
 * when there is one, else the fallback. */
export function improveErrorText(error: unknown, fallback = 'Could not improve the text. Try again.'): string {
  const err = error as { response?: { data?: { detail?: string } }; message?: string } | null;
  if (err?.response?.data?.detail) return err.response.data.detail;
  if (err?.message) return err.message;
  return fallback;
}
