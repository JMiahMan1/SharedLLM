import { apiClient } from '../services/api';

/**
 * The Mail page's data: the caller's own mailbox through the gateway's
 * /api/mail routes (services/gateway/mail_routes.py over services/mail).
 */

export interface MailAccount {
  linked: boolean;
  address: string | null;
  provider: string | null;
  account_id?: string | null;
}

export interface MailAccountSummary {
  id: string;
  label: string;
  provider: string;
  from_address: string;
  /** The account's own server settings, for the edit form. A password never comes back. */
  imap_host?: string;
  imap_port?: number;
  imap_tls?: boolean;
  imap_user?: string;
  smtp_host?: string;
  smtp_port?: number;
  smtp_tls?: boolean;
  smtp_user?: string;
  dav_url?: string;
}

export interface MailTestStep {
  step: string;
  ok: boolean;
  message: string;
  hint?: string;
  code?: string;
}

export interface MailProtocolResult {
  protocol: string;
  name: string;
  ok: boolean;
  steps: MailTestStep[];
}

export interface MailTestResult {
  ok: boolean;
  results: MailProtocolResult[];
}

/** What the test takes: the form as it is, plus protocols that are only tried, never stored. */
export type MailTestInput = Partial<MailAccountConfigInput> & {
  account_id?: string;
  pop3_host?: string;
  sieve_host?: string;
};

export interface MailDiscovery {
  found: boolean;
  source: string | null;
  settings: Partial<MailAccountConfigInput>;
}

export interface MailcowMailboxes {
  configured: boolean;
  mailboxes: { address: string; name: string }[];
  suggested: string | null;
}

export interface MailcowConnection {
  configured: boolean;
  url: string;
  auth: 'key' | 'password';
  admin_user: string;
  own_certificate: boolean;
  has_secret: boolean;
}

export interface MailcowConnectionInput {
  url: string;
  auth: 'key' | 'password';
  admin_user: string;
  secret: string;
  own_certificate: boolean;
}

export interface MailcowCheck {
  ok: boolean;
  version?: string;
  mailboxes?: number;
  message?: string;
  hint?: string;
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

export interface MailComposePayload {
  from_address?: string;
  to: string[] | string;
  cc?: string[] | string;
  bcc?: string[] | string;
  subject: string;
  body_text: string;
  body_html?: string;
  in_reply_to?: string;
  references?: string;
}

/** One message the server acted (or did not act) on. */
export interface MailActionResult {
  uid: number;
  ok: boolean;
  error: string;
  /** Its number in the folder it went to. Undo needs it: the old number may be another message there. */
  new_uid: number | null;
}

export interface MailActionAnswer {
  action: string;
  folder: string;
  target: string | null;
  ok: boolean;
  failed: number;
  results: MailActionResult[];
}

export type MailAction =
  | 'mark_read'
  | 'mark_unread'
  | 'star'
  | 'unstar'
  | 'move'
  | 'archive'
  | 'delete';

export interface MailAccountConfigInput {
  label: string;
  provider?: string;
  from_address?: string;
  imap_host: string;
  imap_port: number;
  imap_tls: boolean;
  imap_user: string;
  imap_pass?: string;
  smtp_host?: string;
  smtp_port?: number;
  smtp_tls?: boolean;
  smtp_user?: string;
  smtp_pass?: string;
  dav_url?: string;
}

function accountParams(accountId?: string | null): Record<string, string> {
  return accountId ? { account_id: accountId } : {};
}

export async function getMailAccounts(): Promise<MailAccountSummary[]> {
  return (await apiClient.get('/api/mail/accounts')).data?.accounts ?? [];
}

export async function createMailAccount(payload: MailAccountConfigInput): Promise<MailAccountSummary> {
  return (await apiClient.post('/api/mail/accounts', payload)).data;
}

export async function updateMailAccount(id: string | number, payload: Partial<MailAccountConfigInput>): Promise<MailAccountSummary> {
  return (await apiClient.patch(`/api/mail/accounts/${encodeURIComponent(String(id))}`, payload)).data;
}

export async function deleteMailAccount(id: string | number): Promise<void> {
  await apiClient.delete(`/api/mail/accounts/${encodeURIComponent(String(id))}`);
}

/** Real sign-ins to real servers take longer than an ordinary call. */
const SLOW = { timeout: 40_000 };

export async function testMailAccount(payload: MailTestInput): Promise<MailTestResult> {
  return (await apiClient.post('/api/mail/accounts/test', payload, SLOW)).data;
}

export async function sendOwnTestMail(payload: MailTestInput): Promise<MailProtocolResult> {
  return (await apiClient.post('/api/mail/accounts/test-mail', payload, SLOW)).data;
}

export async function discoverMail(address: string): Promise<MailDiscovery> {
  return (await apiClient.post('/api/mail/accounts/discover', { address }, SLOW)).data;
}

export async function getMailcowMailboxes(): Promise<MailcowMailboxes> {
  return (await apiClient.get('/api/mail/mailcow/mailboxes', SLOW)).data;
}

export async function linkMailcow(address: string, password: string): Promise<MailTestResult> {
  return (await apiClient.post('/api/mail/mailcow/link', { address, password }, SLOW)).data;
}

export async function getMailcowConnection(): Promise<MailcowConnection> {
  return (await apiClient.get('/api/mail/mailcow/connection')).data;
}

export interface MailcowOverviewPart<T = unknown> {
  ok: boolean;
  data?: T;
  message?: string;
  hint?: string;
  code?: string;
}

export interface MailcowOverview {
  configured: boolean;
  url?: string;
  parts: {
    mailboxes?: MailcowOverviewPart<{ total: number; active: number; used_bytes: number; last_sign_ins: Record<string, number> }>;
    domains?: MailcowOverviewPart<{ total: number; active: number }>;
    queue?: MailcowOverviewPart<{ waiting: number }>;
    quarantine?: MailcowOverviewPart<{ held: number }>;
    services?: MailcowOverviewPart<Record<string, string>>;
    disk?: MailcowOverviewPart<{ disk?: string; used?: string | number; total?: string | number; used_percent?: string | number }>;
    version?: MailcowOverviewPart<string>;
  };
}

export async function getMailcowOverview(): Promise<MailcowOverview> {
  return (await apiClient.get('/api/mail/mailcow/overview', SLOW)).data;
}

export interface MailcowHistoryPoint {
  /** ISO text when the snapshot was taken. */
  at: string;
  mailboxes_used: number | undefined;
  mailboxes_total: number | undefined;
  mailboxes_active: number | undefined;
  queue_waiting: number | undefined;
  quarantine_held: number | undefined;
  disk_used: number | undefined;
  disk_total: number | undefined;
  disk_used_percent: number | undefined;
}

export async function getMailcowHistory(period: 'day' | 'week' | '90day' = 'day'): Promise<{status: string, period: string, points: MailcowHistoryPoint[]}> {
  return (await apiClient.get('/api/mail/mailcow/history', { ...SLOW, params: { period } })).data;
}

export type MailcowLogKind = 'postfix' | 'dovecot' | 'rspamd-history' | 'netfilter';

export interface MailcowLogLine {
  time: string;
  level: string;
  text: string;
}

export interface MailcowLogs {
  configured: boolean;
  kind: string;
  ok?: boolean;
  message?: string;
  hint?: string;
  code?: string;
  lines: MailcowLogLine[];
}

export async function getMailcowLogs(kind: MailcowLogKind, limit = 200): Promise<MailcowLogs> {
  return (await apiClient.get('/api/mail/mailcow/logs', { ...SLOW, params: { kind, limit } })).data;
}

export async function testMailcowConnection(payload: MailcowConnectionInput): Promise<MailcowCheck> {
  return (await apiClient.post('/api/mail/mailcow/connection/test', payload, SLOW)).data;
}

export async function saveMailcowConnection(payload: MailcowConnectionInput): Promise<MailcowConnection> {
  return (await apiClient.put('/api/mail/mailcow/connection', payload, SLOW)).data;
}

export async function removeMailcowConnection(): Promise<MailcowConnection> {
  return (await apiClient.delete('/api/mail/mailcow/connection')).data;
}

export async function getMailAccount(accountId?: string | null): Promise<MailAccount> {
  return (await apiClient.get('/api/mail/account', { params: accountParams(accountId) })).data;
}

export async function getMailFolders(accountId?: string | null): Promise<MailFolder[]> {
  return (await apiClient.get('/api/mail/folders', { params: accountParams(accountId) })).data?.folders ?? [];
}

export async function getMailMessages(
  folder: string,
  page: number,
  pageSize: number,
  accountId?: string | null,
): Promise<MailMessagesPage> {
  return (
    await apiClient.get('/api/mail/messages', {
      params: { folder, page, page_size: pageSize, ...accountParams(accountId) },
    })
  ).data;
}

export async function getMailMessage(folder: string, uid: number, accountId?: string | null): Promise<MailMessageDetail> {
  return (
    await apiClient.get(`/api/mail/messages/${encodeURIComponent(String(uid))}`, {
      params: { folder, ...accountParams(accountId) },
    })
  ).data;
}

export async function searchMail(folder: string, q: string, accountId?: string | null): Promise<MailSearchResult> {
  return (await apiClient.get('/api/mail/search', { params: { folder, q, ...accountParams(accountId) } })).data;
}

export async function testMailConnection(accountId?: string | null): Promise<MailConnectionTest> {
  return (await apiClient.post('/api/mail/connection/test', {}, { params: accountParams(accountId) })).data;
}

export async function actOnMail(
  action: MailAction,
  uids: number[],
  folder: string,
  accountId?: string | null,
  target?: string | null,
): Promise<MailActionAnswer> {
  return (
    await apiClient.post(
      '/api/mail/messages/actions',
      { action, uids, folder, target: target ?? null },
      { params: accountParams(accountId) },
    )
  ).data;
}

export async function sendMail(payload: MailComposePayload, accountId?: string | null): Promise<{ ok: boolean }> {
  return (await apiClient.post('/api/mail/messages/send', payload, { params: accountParams(accountId) })).data;
}

export async function saveDraft(payload: MailComposePayload, accountId?: string | null): Promise<{ ok: boolean }> {
  return (await apiClient.post('/api/mail/drafts', payload, { params: accountParams(accountId) })).data;
}

/** Ask the household's local model to improve text; never logs or stores it. */
export interface ImproveTextResult {
  ok: boolean;
  improved: string;
  marked: Array<{ start: number; end: number; original: string; improved: string }>;
  notes: string[];
}

export async function improveMailText(text: string, accountId?: string | null): Promise<ImproveTextResult> {
  return (await apiClient.post('/api/mail/improve', { text }, { params: accountParams(accountId) })).data;
}

export function mailAttachmentUrl(uid: number, index: number, folder: string, accountId?: string | null): string {
  const params = new URLSearchParams({ folder, ...accountParams(accountId) });
  return `/api/mail/messages/${encodeURIComponent(String(uid))}/attachments/${encodeURIComponent(String(index))}?${params.toString()}`;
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

/** Who it is from, for a list: the name when there is one, else the address. */
export function senderName(sender: string): string {
  const named = sender.match(/^\s*"?([^"<]*?)"?\s*<([^>]*)>\s*$/);
  return (named ? named[1] || named[2] : sender.trim()) || 'Unknown sender';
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
 * Whether a message body references an image that would load over the network.
 * Remote images stay blocked until a person asks to load them.
 */
export function mailHasRemoteImages(html: string): boolean {
  return (
    /<img\b[^>]*\bsrc\s*=\s*(?:"|')?\s*(?:https?:)?\/\//i.test(html)
    || /<(?:img|source)\b[^>]*\bsrcset\s*=\s*(?:"|')?[^"']*(?:https?:)?\/\//i.test(html)
    || /url\(\s*(?:"|')?\s*(?:https?:)?\/\//i.test(html)
  );
}

/**
 * The document a message body is rendered in: the server's sanitized HTML,
 * inside a locked-down iframe and a CSP that blocks every network load unless
 * a person allows images for this message (or turns on Always load images).
 * Scripts and all other network requests stay blocked by the browser.
 */
export function mailReaderDocument(html: string, allowImages = false): string {
  return [
    '<!doctype html><html><head><meta charset="utf-8">',
    '<meta http-equiv="Content-Security-Policy" content="',
    `default-src 'none'; img-src data:${allowImages ? ' https: http:' : ''}; style-src 'unsafe-inline'; font-src data:`,
    '">',
    '<base target="_blank">',
    '</head><body>',
    html,
    '</body></html>',
  ].join('');
}
