import { apiClient } from '../services/api';

/**
 * The Mail page's data: the caller's own mailbox through the gateway's
 * /api/mail routes (services/gateway/mail_routes.py over services/mail).
 *
 * Nothing here names a server, a person or an address: the gateway resolves the
 * signed-in user and the mail service resolves their linked mailbox. Every
 * address is whatever Identity has linked.
 */

export interface MailAccount {
  linked: boolean;
  address: string | null;
  provider: string | null;
}

export interface MailFolder {
  name: string;
  flags: string[];
  special_use: string;
}

export interface MailMessageSummary {
  uid: number;
  subject: string;
  sender: string;
  date: string;
  seen: boolean;
  flagged: boolean;
  snippet: string;
  size: number;
}

export interface MailMessagesPage {
  folder: string;
  page: number;
  page_size: number;
  total: number;
  messages: MailMessageSummary[];
}

export interface MailSearchResult {
  q: string;
  folder: string;
  total: number;
  messages: MailMessageSummary[];
}

export interface MailAttachment {
  filename: string;
  content_type: string;
  size: number;
}

export interface MailMessageDetail {
  uid: number;
  subject: string;
  sender: string;
  date: string;
  seen: boolean;
  flagged: boolean;
  size: number;
  text_body: string;
  html_body: string;
  attachments: MailAttachment[];
}

export interface MailConnectionTest {
  imap: { ok: boolean | null; error: string | null };
  smtp: { configured: boolean; ok: boolean | null; error: string | null };
}

export async function getMailAccount(): Promise<MailAccount> {
  return (await apiClient.get('/api/mail/account')).data;
}

export async function getMailFolders(): Promise<MailFolder[]> {
  return (await apiClient.get('/api/mail/folders')).data?.folders ?? [];
}

export async function getMailMessages(folder: string, page: number, pageSize: number): Promise<MailMessagesPage> {
  return (
    await apiClient.get('/api/mail/messages', { params: { folder, page, page_size: pageSize } })
  ).data;
}

export async function getMailMessage(folder: string, uid: number): Promise<MailMessageDetail> {
  return (await apiClient.get(`/api/mail/messages/${encodeURIComponent(String(uid))}`, { params: { folder } })).data;
}

export async function searchMail(folder: string, q: string): Promise<MailSearchResult> {
  return (await apiClient.get('/api/mail/search', { params: { folder, q } })).data;
}

export async function testMailConnection(): Promise<MailConnectionTest> {
  return (await apiClient.post('/api/mail/connection/test', {})).data;
}

/** What an error from any of the calls above may safely say to the reader. */
export function mailErrorText(error: unknown, fallback = 'Could not reach your mail'): string {
  const err = error as { response?: { data?: { detail?: string } }; message?: string } | null;
  const detail = err?.response?.data?.detail;
  if (detail) return detail;
  if (err?.message) return err.message;
  return fallback;
}

/** A folder's tab label: the server's own name, with INBOX spelled Inbox. */
export function folderLabel(folder: MailFolder): string {
  if (folder.name.toUpperCase() === 'INBOX') return 'Inbox';
  if (folder.special_use) return folder.special_use[0].toUpperCase() + folder.special_use.slice(1);
  return folder.name;
}

/** A short, readable date or the raw header when it is not parseable. */
export function mailDate(value: string): string {
  const parsed = new Date(value);
  if (!value || Number.isNaN(parsed.getTime())) return value || '';
  return parsed.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });
}

/**
 * The document a message body is rendered in: the server's sanitized HTML,
 * inside a CSP that allows no network load at all (remote images and any other
 * beacon are blocked by the browser, not just hidden) and a base target that
 * keeps a followed link out of the reader.
 */
export function mailReaderDocument(html: string): string {
  return [
    '<!doctype html><html><head><meta charset="utf-8">',
    '<meta http-equiv="Content-Security-Policy" content="',
    "default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:",
    '">',
    '<base target="_blank">',
    '</head><body>',
    html,
    '</body></html>',
  ].join('');
}
