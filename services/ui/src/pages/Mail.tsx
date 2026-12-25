import { useRef, useState, type FormEvent } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Mail as MailIcon, Menu, Pencil, Search, Send, Settings2, SpellCheck, Sparkles, Check, Undo2, X } from 'lucide-react';
import SpellingCard from '../components/writing/SpellingCard';
import { useTextareaSpelling } from '../lib/writingHelp';
import PageHeader, { HEADER_ACTION } from '../components/ui/PageHeader';
import { CardSkeletons, ErrorRetry } from '../components/ui/StateViews';
import MailAccountBanner from '../components/mail/MailAccountBanner';
import MailAccountManager from '../components/mail/MailAccountManager';
import MailFolderList from '../components/mail/MailFolderList';
import MailMessageList from '../components/mail/MailMessageList';
import MailReadingPane from '../components/mail/MailReadingPane';
import {
  actOnMail,
  folderLabel,
  getMailAccount,
  getMailAccounts,
  getMailFolders,
  getMailMessage,
  getMailMessages,
  improveMailText,
  mailErrorText,
  saveDraft,
  searchMail,
  sendMail,
  type MailAction,
  type MailActionAnswer,
  type MailComposePayload,
  type MailMessageDetail,
  type MailMessagesPage,
} from '../lib/mail';
import { confirmDialog } from '../components/ui/confirmDialog';
import { cn } from '../lib/utils';

const PAGE_SIZE = 25;

type ComposeMode = 'new' | 'reply' | 'forward';

interface ComposeState {
  mode: ComposeMode;
  to: string;
  cc: string;
  subject: string;
  body: string;
  inReplyTo?: string;
}

function emptyCompose(mode: ComposeMode = 'new'): ComposeState {
  return { mode, to: '', cc: '', subject: '', body: '' };
}

function replySubject(subject: string): string {
  const s = subject || '';
  return /^re:/i.test(s) ? s : `Re: ${s}`;
}

function forwardSubject(subject: string): string {
  const s = subject || '';
  return /^fwd:/i.test(s) ? s : `Fwd: ${s}`;
}

function quotedBody(detail: MailMessageDetail): string {
  const base = detail.text_body || '';
  const lines = base.split('\n').map((l) => `> ${l}`).join('\n');
  return `\n\nOn ${detail.date}, ${detail.sender} wrote:\n${lines}`;
}

/**
 * Character ranges of the mail composer that the spelling checker must never
 * mark: the quoted-mail attribution line and quoted lines, plus any email
 * address, link or number anywhere in the body. Exported so it can be tested.
 */
// eslint-disable-next-line react-refresh/only-export-components
export function protectedSpans(body: string): { start: number; end: number }[] {
  const spans: { start: number; end: number }[] = [];
  const attr = body.match(/\n\nOn .+ wrote:\n/);
  if (attr) {
    spans.push({ start: attr.index!, end: attr.index! + attr[0].length });
  }
  const lines = body.split('\n');
  let at = 0;
  for (const line of lines) {
    if (line.startsWith('> ')) {
      spans.push({ start: at, end: at + line.length });
    }
    at += line.length + 1;
  }
  // Addresses, links and numbers are never marked either.
  const protectedPattern = /\S+@\S+|https?:\/\/\S+|www\.\S+|\d+/g;
  let match: RegExpExecArray | null;
  while ((match = protectedPattern.exec(body)) !== null) {
    spans.push({ start: match.index, end: match.index + match[0].length });
  }
  return spans;
}

/**
 * The Jarvis Email Client shell (docs/MAIL_PLATFORM_PLAN.md).
 *
 * Mobile-first: the message list and the reading pane are one screen at a time
 * on a phone (a message replaces the list, with a Back button), side by side
 * from a tablet up. Everything this page can see is the signed-in person's own
 * mailbox; there is no admin view, by design.
 */
export default function Mail() {
  const qc = useQueryClient();
  const [accountId, setAccountId] = useState<string>('');
  const [folder, setFolder] = useState('INBOX');
  const [page, setPage] = useState(1);
  const [draft, setDraft] = useState('');
  const [search, setSearch] = useState('');
  const [selectedUid, setSelectedUid] = useState<number | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [compose, setCompose] = useState<ComposeState | null>(null);
  const [composeBusy, setComposeBusy] = useState<'send' | 'draft' | null>(null);
  const [composeError, setComposeError] = useState<string | null>(null);
  const [composeNotice, setComposeNotice] = useState<string | null>(null);
  const [improveBusy, setImproveBusy] = useState(false);
  const [improveError, setImproveError] = useState<string | null>(null);
  const [improveResult, setImproveResult] = useState<{
    original: string;
    improved: string;
    marked: Array<{ start: number; end: number; original: string; improved: string }>;
    replaceStart: number;
    replaceEnd: number;
  } | null>(null);
  const [improveUndo, setImproveUndo] = useState<string | null>(null);
  const composeBodyRef = useRef<HTMLTextAreaElement | null>(null);
  const mirrorRef = useRef<HTMLDivElement | null>(null);
  const setComposeBody = (body: string) => setCompose((current) => (current ? { ...current, body } : current));

  /** The text the person wrote, excluding any quoted mail appended below it. */
  function writtenTextEnd(body: string): number {
    const m = body.match(/\n\nOn .+ wrote:\n/);
    return m ? m.index! : body.length;
  }

  const spelling = useTextareaSpelling(
    composeBodyRef,
    compose?.body ?? '',
    setComposeBody,
    Boolean(compose),
    protectedSpans(compose?.body ?? '')
  );
  const [managingAccounts, setManagingAccounts] = useState(false);
  const [checkedUids, setCheckedUids] = useState<number[]>([]);
  const [acting, setActing] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [undo, setUndo] = useState<{ uids: number[]; count: number; went: string; from: string } | null>(null);
  const [undoBusy, setUndoBusy] = useState(false);

  const accounts = useQuery({ queryKey: ['mail', 'accounts'], queryFn: getMailAccounts });
  const defaultAccountId = accounts.data?.[0]?.id ?? null;
  const effectiveAccountId = accountId || defaultAccountId;

  const accountsSettled = accounts.isFetched || accounts.isError;
  const account = useQuery({
    queryKey: ['mail', 'account', effectiveAccountId],
    queryFn: () => getMailAccount(effectiveAccountId),
    enabled: Boolean(accountId) || accountsSettled,
  });
  const linked = account.data?.linked === true;

  const folders = useQuery({
    queryKey: ['mail', 'folders', effectiveAccountId],
    queryFn: () => getMailFolders(effectiveAccountId),
    enabled: linked,
  });
  const messages = useQuery({
    queryKey: ['mail', 'messages', effectiveAccountId, folder, page, search],
    queryFn: async (): Promise<Pick<MailMessagesPage, 'total' | 'messages'>> => {
      if (search) {
        const result = await searchMail(folder, search, effectiveAccountId);
        return { total: result.total, messages: result.messages };
      }
      return getMailMessages(folder, page, PAGE_SIZE, effectiveAccountId);
    },
    enabled: linked,
  });
  const detail = useQuery({
    queryKey: ['mail', 'message', effectiveAccountId, folder, selectedUid],
    queryFn: () => getMailMessage(folder, selectedUid as number, effectiveAccountId),
    enabled: selectedUid !== null,
  });

  const chooseFolder = (name: string) => {
    setFolder(name);
    setPage(1);
    setSearch('');
    setDraft('');
    setSelectedUid(null);
    setDrawerOpen(false);
    setCheckedUids([]);
    setUndo(null);
    setActionError(null);
  };

  const chooseAccount = (id: string) => {
    setAccountId(id);
    setFolder('INBOX');
    setPage(1);
    setSearch('');
    setDraft('');
    setSelectedUid(null);
    setCompose(null);
    setComposeError(null);
    setComposeNotice(null);
    setCheckedUids([]);
    setUndo(null);
    setActionError(null);
  };

  const submitSearch = (event: FormEvent) => {
    event.preventDefault();
    setSearch(draft.trim());
    setPage(1);
    setCheckedUids([]);
    setSelectedUid(null);
  };

  const clearSearch = () => {
    setCheckedUids([]);
    setSearch('');
    setDraft('');
    setPage(1);
  };

  const openCompose = (mode: ComposeMode, msg?: MailMessageDetail | null) => {
    setComposeError(null);
    setComposeNotice(null);
    if (!msg || mode === 'new') {
      setCompose(emptyCompose('new'));
      return;
    }
    if (mode === 'reply') {
      const sender = msg.sender || '';
      const addrMatch = sender.match(/<([^>]+)>/);
      const to = addrMatch ? addrMatch[1] : sender;
      setCompose({
        mode,
        to,
        cc: '',
        subject: replySubject(msg.subject),
        body: quotedBody(msg),
        inReplyTo: undefined,
      });
      return;
    }
    // forward
    setCompose({
      mode,
      to: '',
      cc: '',
      subject: forwardSubject(msg.subject),
      body: quotedBody(msg),
    });
  };

  const submitCompose = async (action: 'send' | 'draft') => {
    if (!compose) return;
    setComposeBusy(action);
    setComposeError(null);
    setComposeNotice(null);
    const payload: MailComposePayload = {
      to: compose.to,
      cc: compose.cc,
      subject: compose.subject,
      body_text: compose.body,
      in_reply_to: compose.inReplyTo,
    };
    try {
      if (action === 'send') {
        await sendMail(payload, effectiveAccountId);
        setComposeNotice('Message sent.');
        setCompose(null);
      } else {
        await saveDraft(payload, effectiveAccountId);
        setComposeNotice('Draft saved.');
      }
      await qc.invalidateQueries({ queryKey: ['mail', 'messages'] });
      await qc.invalidateQueries({ queryKey: ['mail', 'folders'] });
    } catch (err) {
      setComposeError(mailErrorText(err, action === 'send' ? 'Could not send message' : 'Could not save draft'));
    } finally {
      setComposeBusy(null);
    }
  };

  const improveCompose = async () => {
    if (!compose) return;
    setImproveBusy(true);
    setImproveError(null);
    setImproveResult(null);
    try {
      const area = composeBodyRef.current;
      const selStart = area?.selectionStart ?? 0;
      const selEnd = area?.selectionEnd ?? 0;
      const writtenEnd = writtenTextEnd(compose.body);
      let text: string;
      let replaceStart = 0;
      let replaceEnd = writtenEnd;
      if (selEnd > selStart && selStart >= 0 && selEnd <= writtenEnd) {
        text = compose.body.slice(selStart, selEnd);
        replaceStart = selStart;
        replaceEnd = selEnd;
      } else {
        text = compose.body.slice(0, writtenEnd);
      }
      if (!text.trim()) {
        setImproveError('Nothing to improve.');
        setImproveBusy(false);
        return;
      }
      const result = await improveMailText(text, effectiveAccountId);
      setImproveResult({
        original: text,
        improved: result.improved,
        marked: result.marked,
        replaceStart,
        replaceEnd,
      });
    } catch (err) {
      setImproveError(mailErrorText(err, 'Could not improve the text. Try again.'));
    } finally {
      setImproveBusy(false);
    }
  };

  const applyImprovement = () => {
    if (!compose || !improveResult) return;
    const { improved, replaceStart, replaceEnd, original } = improveResult;
    // Check if the text at the replacement position is still the same
    const currentSlice = compose.body.slice(replaceStart, replaceEnd);
    if (currentSlice !== original) {
      // Text was changed by user while improve was in flight - keep both versions
      setImproveError('The text was changed while improving. Keeping both versions.');
      return;
    }
    const next = compose.body.slice(0, replaceStart) + improved + compose.body.slice(replaceEnd);
    setImproveUndo(compose.body);
    setCompose({ ...compose, body: next });
    setImproveResult(null);
    setImproveNotice('Improvement applied to your message.');
  };

  const [improveNotice, setImproveNotice] = useState<string | null>(null);

  const labelOf = (name: string) => {
    const known = folders.data?.find((entry) => entry.name === name);
    return known ? folderLabel(known) : name;
  };

  const refreshAfterAction = async () => {
    // Every part that shows the messages: the list, the open message and the folders.
    await Promise.all(
      ['messages', 'message', 'folders'].map((part) => qc.invalidateQueries({ queryKey: ['mail', part] })),
    );
  };

  /** What the server said about each message, in one line; null when all went well. */
  const failureText = (answer: MailActionAnswer): string | null => {
    const failed = answer.results.filter((row) => !row.ok);
    if (failed.length === 0) return null;
    const why = failed[0].error || 'The mail server did not do that';
    const total = answer.results.length;
    return failed.length === total ? why : `Done for ${total - failed.length} of ${total}. ${why}`;
  };

  const runAction = async (action: MailAction, uids: number[], target?: string) => {
    if (!uids.length || acting || undoBusy) return;
    const special = folders.data?.find((entry) => entry.name === folder)?.special_use;
    if (action === 'delete' && special === 'trash') {
      const sure = await confirmDialog({
        title: uids.length === 1 ? 'Delete this message for good?' : `Delete ${uids.length} messages for good?`,
        body: 'It is already in the trash. After this it cannot be brought back.',
        confirmLabel: 'Delete for good',
        danger: true,
      });
      if (!sure) return;
    }
    setActing(true);
    setActionError(null);
    setUndo(null);
    try {
      const answer = await actOnMail(action, uids, folder, effectiveAccountId, target);
      setActionError(failureText(answer));
      const done = answer.results.filter((row) => row.ok);
      // Undo only when every message's number in the other folder is known.
      if (answer.target && done.length > 0) {
        const known = done.flatMap((row) => (row.new_uid ? [row.new_uid] : []));
        setUndo({ uids: known.length === done.length ? known : [], count: done.length, went: answer.target, from: folder });
      }
      setCheckedUids([]);
      const leaves = action === 'move' || action === 'archive' || action === 'delete';
      if (leaves && done.some((row) => row.uid === selectedUid)) setSelectedUid(null);
    } catch (err) {
      setActionError(mailErrorText(err, 'Could not do that with your messages'));
    } finally {
      await refreshAfterAction();
      setActing(false);
    }
  };

  const runUndo = async () => {
    if (!undo || undoBusy) return;
    setUndoBusy(true);
    setActionError(null);
    try {
      setActionError(failureText(await actOnMail('move', undo.uids, undo.went, effectiveAccountId, undo.from)));
    } catch (err) {
      setActionError(mailErrorText(err, 'Could not move the messages back'));
    } finally {
      setUndo(null);
      await refreshAfterAction();
      setUndoBusy(false);
    }
  };

  const toggleSelect = (uid: number, checked: boolean) => {
    setCheckedUids((current) => (checked ? [...new Set([...current, uid])] : current.filter((value) => value !== uid)));
  };

  const folderName = folders.data?.find((entry) => entry.name === folder);
  const folderTitle = folderName ? folderLabel(folderName) : folder;
  const rows = messages.data?.messages ?? [];
  const total = messages.data?.total ?? 0;
  const accountOptions = accounts.data ?? [];

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-4 pb-24" data-testid="mail-page">
      <PageHeader
        icon={MailIcon}
        title="Mail"
        subtitle="Your own mailbox: folders, messages and a safe reading pane."
        actions={(
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              className={HEADER_ACTION}
              onClick={() => setManagingAccounts((v) => !v)}
              aria-expanded={managingAccounts}
              aria-controls="mail-account-manager"
              data-testid="mail-manage-accounts"
            >
              <Settings2 size={14} aria-hidden /> {managingAccounts ? 'Hide accounts' : 'Manage accounts'}
            </button>
            {linked && (
              <button type="button" className={HEADER_ACTION} onClick={() => openCompose('new')}>
                <Pencil size={14} aria-hidden /> Compose
              </button>
            )}
          </div>
        )}
      />

      {accountOptions.length > 1 && (
        <label className="flex min-w-0 items-center gap-2 text-sm text-slate-300">
          <span className="shrink-0">Account</span>
          <select
            aria-label="Mail account"
            value={effectiveAccountId ?? ''}
            onChange={(e) => chooseAccount(e.target.value)}
            className="min-h-11 min-w-0 flex-1 rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-white"
          >
            {accountOptions.map((a) => (
              <option key={a.id} value={a.id} className="bg-slate-950">
                {(a.label || a.from_address || a.id) + (a.from_address ? ` (${a.from_address})` : '')}
              </option>
            ))}
          </select>
        </label>
      )}

      {managingAccounts && (
        <div id="mail-account-manager">
          <MailAccountManager
            accounts={accountOptions}
            activeAccountId={effectiveAccountId}
            onChanged={() => {
              void qc.invalidateQueries({ queryKey: ['mail', 'accounts'] });
              void qc.invalidateQueries({ queryKey: ['mail', 'account'] });
              void qc.invalidateQueries({ queryKey: ['mail', 'folders'] });
              void qc.invalidateQueries({ queryKey: ['mail', 'messages'] });
            }}
            onClose={() => setManagingAccounts(false)}
          />
        </div>
      )}

      {account.isLoading && (
        <CardSkeletons count={1} className="grid" height="h-20" label="Loading your mailbox" />
      )}
      {account.error && (
        <ErrorRetry
          title={mailErrorText(account.error, 'Could not load your mailbox')}
          onRetry={() => void account.refetch()}
        />
      )}
      {account.data && (
        <MailAccountBanner
          account={account.data}
          accountId={effectiveAccountId}
          onManage={() => setManagingAccounts(true)}
        />
      )}

      {compose && linked && (
        <section className="rounded-2xl border border-white/10 bg-white/5 p-4" aria-label="Compose message">
          <div className="mb-3 flex items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-white">
              {compose.mode === 'reply' ? 'Reply' : compose.mode === 'forward' ? 'Forward' : 'New message'}
            </h2>
            <button type="button" className={HEADER_ACTION} onClick={() => setCompose(null)} aria-label="Close compose">
              <X size={14} aria-hidden /> Close
            </button>
          </div>
          <div className="grid gap-2">
            <label className="grid gap-1 text-xs text-slate-300">
              <span>To</span>
              <input value={compose.to} onChange={(e) => setCompose({ ...compose, to: e.target.value })} className="min-h-11 min-w-0 rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-white" placeholder="recipient@example.com" />
            </label>
            <label className="grid gap-1 text-xs text-slate-300">
              <span>Cc</span>
              <input value={compose.cc} onChange={(e) => setCompose({ ...compose, cc: e.target.value })} className="min-h-11 min-w-0 rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-white" placeholder="optional" />
            </label>
            <label className="grid gap-1 text-xs text-slate-300">
              <span>Subject</span>
              <input value={compose.subject} onChange={(e) => setCompose({ ...compose, subject: e.target.value })} className="min-h-11 min-w-0 rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-white" />
            </label>
            <div className="grid gap-1 text-xs text-slate-300">
              <div className="flex items-center justify-between gap-2">
                <label htmlFor="mail-compose-body">Message body</label>
                {spelling.available && (
                  <button
                    type="button"
                    role="switch"
                    aria-checked={spelling.on}
                    aria-label="Spelling help"
                    onClick={spelling.toggle}
                    className={`-my-1 flex min-h-11 items-center gap-1.5 rounded-lg px-2 text-xs font-medium hover:bg-white/10 ${spelling.on ? 'text-emerald-300' : 'text-slate-400'}`}
                  >
                    <SpellCheck size={16} className="shrink-0" aria-hidden /> Spelling {spelling.on ? 'on' : 'off'}
                  </button>
                )}
                <button
                  type="button"
                  disabled={improveBusy || !compose.body.trim()}
                  onClick={improveCompose}
                  className="min-h-11 flex items-center gap-1.5 rounded-lg px-2 text-xs font-medium bg-white/5 border border-white/10 text-white hover:bg-white/10 disabled:opacity-40"
                >
                  <Sparkles size={14} className="shrink-0" aria-hidden />
                  {improveBusy ? 'Improving...' : 'Improve my text'}
                </button>
              </div>
              <div className="relative rounded-xl border border-white/10 bg-white/5">
                {spelling.on && spelling.mistakes.length > 0 && (
                  <div
                    aria-hidden="true"
                    className="pointer-events-none absolute inset-0 overflow-hidden whitespace-pre-wrap break-words rounded-xl px-3 py-2 text-sm text-transparent"
                    ref={(el) => {
                      if (el) mirrorRef.current = el;
                    }}
                  >
                    {(() => {
                      const text = compose.body;
                      const parts: Array<{ text: string; bad: boolean; key: string }> = [];
                      let at = 0;
                      for (const m of spelling.mistakes) {
                        if (m.start < at || m.start > text.length) continue;
                        if (m.start > at) parts.push({ text: text.slice(at, m.start), bad: false, key: `t-${at}` });
                        parts.push({ text: text.slice(m.start, m.end), bad: true, key: `m-${m.start}` });
                        at = m.end;
                      }
                      if (at < text.length) parts.push({ text: text.slice(at), bad: false, key: `t-${at}` });
                      if (parts.length === 0) parts.push({ text, bad: false, key: 'all' });
                      return parts.map((p) => p.bad
                        ? <span key={p.key} className="underline decoration-wavy decoration-rose-400 underline-offset-2">{p.text}</span>
                        : <span key={p.key}>{p.text}</span>);
                    })()}
                  </div>
                )}
                <textarea
                  id="mail-compose-body"
                  ref={composeBodyRef}
                  value={compose.body}
                  onChange={(e) => setCompose({ ...compose, body: e.target.value })}
                  onClick={(e) => spelling.pick(e.clientX, e.clientY)}
                  onKeyUp={undefined}
                  onScroll={(e) => {
                    const mirror = mirrorRef.current;
                    const target = e.target as HTMLTextAreaElement;
                    if (mirror) {
                      mirror.scrollTop = target.scrollTop;
                      mirror.scrollLeft = target.scrollLeft;
                    }
                  }}
                  spellCheck={spelling.on}
                  rows={8}
                  className="relative min-w-0 w-full rounded-xl border border-transparent bg-transparent px-3 py-2 text-base text-white"
                />
              </div>
            </div>
          </div>
          {composeError && <p className="mt-2 text-sm text-rose-300" role="alert">{composeError}</p>}
          {improveError && <p className="mt-2 text-sm text-rose-300" role="alert">{improveError}</p>}
          {spelling.asked && <SpellingCard asked={spelling.asked} close={spelling.close} correct={spelling.correct} leave={spelling.leave} />}
          {improveResult && (
            <div className="mt-3 grid gap-2">
              <p className="text-xs font-semibold text-slate-300 uppercase tracking-wider">Suggested improvement</p>
              <div className="grid gap-1">
                <div className="relative rounded-xl border border-white/10 bg-white/5 p-3 text-sm text-white">
                  <p className="mb-1 text-xs text-slate-400">Yours</p>
                  <p className="whitespace-pre-wrap break-words">{improveResult.original}</p>
                </div>
                <div className="relative rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3 text-sm text-emerald-200">
                  <p className="mb-1 text-xs text-emerald-400">Improved</p>
                  <p className="whitespace-pre-wrap break-words">{improveResult.improved}</p>
                </div>
              </div>
              <div className="mt-2 flex flex-wrap gap-2">
                {improveUndo ? (
                  <button
                    type="button"
                    onClick={() => {
                      setCompose({ ...compose, body: improveUndo });
                      setImproveUndo(null);
                      setImproveResult(null);
                      setImproveNotice('Improvement undone.');
                    }}
                    className="min-h-11 flex items-center gap-1.5 rounded-xl px-2 text-xs font-semibold text-slate-300 hover:bg-white/5"
                  >
                    <Undo2 size={14} className="shrink-0" aria-hidden /> Undo
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={() => setImproveResult(null)}
                    className="min-h-11 flex items-center gap-1.5 rounded-xl px-2 text-xs font-semibold text-slate-300 hover:bg-white/5"
                  >
                    <X size={14} className="shrink-0" aria-hidden />
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => void applyImprovement()}
                  disabled={improveBusy}
                  className="min-h-11 flex items-center gap-1.5 rounded-xl bg-emerald-500 border border-emerald-400 px-3 text-xs font-semibold text-emerald-900 hover:bg-emerald-400 disabled:opacity-50"
                >
                  <Check size={14} className="shrink-0" aria-hidden /> Use this
                </button>
                <button
                  type="button"
                  onClick={() => setImproveResult(null)}
                  disabled={improveBusy}
                  className="min-h-11 flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3 text-xs font-semibold text-slate-200 hover:bg-white/10 disabled:opacity-40"
                >
                  Keep mine
                </button>
              </div>
            </div>
          )}
          <div className="mt-3 flex flex-wrap gap-2">
            <button type="button" className={HEADER_ACTION} disabled={composeBusy !== null || !compose.to.trim()} onClick={() => void submitCompose('send')}>
              <Send size={14} aria-hidden /> {composeBusy === 'send' ? 'Sending...' : 'Send'}
            </button>
            <button type="button" className={HEADER_ACTION} disabled={composeBusy !== null} onClick={() => void submitCompose('draft')}>
              {composeBusy === 'draft' ? 'Saving...' : 'Save draft'}
            </button>
          </div>
        </section>
      )}
      {composeNotice && <p className="text-sm text-emerald-300">{composeNotice}</p>}
      {improveNotice && <p className="text-sm text-emerald-300">{improveNotice}</p>}

      {actionError && (
        <p className="text-sm text-rose-300" role="alert" data-testid="mail-action-error">
          {actionError}
        </p>
      )}
      {undo && (
        <div
          className="fixed inset-x-4 bottom-24 z-40 flex flex-wrap items-center gap-2 rounded-2xl border border-white/10 bg-slate-900 p-3 text-sm text-slate-200 shadow-xl lg:left-auto lg:right-6 lg:max-w-lg"
          data-testid="mail-undo-bar"
        >
          <span className="min-w-0 break-words" role="status">
            {undo.count === 1 ? 'Message' : `${undo.count} messages`} moved to {labelOf(undo.went)}.
          </span>
          {undo.uids.length > 0 && (
            <button
              type="button"
              onClick={() => void runUndo()}
              disabled={undoBusy}
              className="inline-flex min-h-11 items-center gap-1 rounded-xl border border-white/10 bg-white/5 px-3 text-slate-100 hover:bg-white/10 disabled:opacity-40"
            >
              <Undo2 size={14} aria-hidden /> {undoBusy ? 'Moving back...' : 'Undo'}
            </button>
          )}
          <button
            type="button"
            onClick={() => setUndo(null)}
            className="inline-flex min-h-11 items-center rounded-xl px-2 text-slate-300 hover:bg-white/5"
          >
            Dismiss
          </button>
        </div>
      )}

      {linked && (
        <>
          <form role="search" onSubmit={submitSearch} className="flex flex-wrap gap-2">
            <label className="sr-only" htmlFor="mail-search-input">
              Search mail
            </label>
            <input
              id="mail-search-input"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              maxLength={200}
              placeholder="Search this folder"
              className="min-h-11 min-w-0 flex-1 basis-48 rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-white placeholder:text-slate-500"
            />
            {search && (
              <button type="button" onClick={clearSearch} className={HEADER_ACTION} aria-label="Clear search">
                <X size={14} aria-hidden /> Clear
              </button>
            )}
            <button type="submit" className={HEADER_ACTION} disabled={!draft.trim()}>
              <Search size={14} aria-hidden /> Search
            </button>
          </form>

          <button
            type="button"
            onClick={() => setDrawerOpen(true)}
            className={cn(HEADER_ACTION, 'md:hidden')}
            aria-haspopup="dialog"
          >
            <Menu size={14} aria-hidden /> Folders: {folderTitle}
          </button>

          <div className="flex min-h-0 flex-col gap-4 md:flex-row md:items-start">
            <aside className="hidden w-52 shrink-0 md:block">
              <MailFolderList
                folders={folders.data ?? []}
                active={folder}
                onSelect={chooseFolder}
                loading={folders.isLoading}
                error={folders.isError}
                onRetry={() => void folders.refetch()}
              />
            </aside>

            {drawerOpen && (
              <div
                className="fixed inset-0 z-50 flex md:hidden"
                role="dialog"
                aria-modal="true"
                aria-label="Mail folders"
                data-testid="mail-folder-drawer"
              >
                <button
                  type="button"
                  className="flex-1 bg-black/60"
                  aria-label="Close folders"
                  onClick={() => setDrawerOpen(false)}
                />
                <div className="w-72 max-w-[85vw] overflow-y-auto bg-slate-950 p-2">
                  <MailFolderList
                    folders={folders.data ?? []}
                    active={folder}
                    onSelect={chooseFolder}
                    loading={folders.isLoading}
                    error={folders.isError}
                    onRetry={() => void folders.refetch()}
                  />
                </div>
              </div>
            )}

            <section className={cn('min-w-0 flex-1', selectedUid !== null && 'hidden md:block')}>
              <MailMessageList
                messages={rows}
                selectedUid={selectedUid}
                onSelect={setSelectedUid}
                loading={messages.isLoading}
                error={messages.isError}
                onRetry={() => void messages.refetch()}
                page={page}
                pageSize={PAGE_SIZE}
                total={total}
                onPage={(next) => {
                  setPage(next);
                  setCheckedUids([]);
                }}
                pageable={!search}
                searching={Boolean(search)}
                query={search}
                selectedUids={checkedUids}
                onToggleSelect={toggleSelect}
                onClearSelection={() => setCheckedUids([])}
                onAct={(action, target) => void runAction(action, checkedUids, target)}
                acting={acting}
                folders={folders.data}
                folder={folder}
              />
            </section>

            <section className={cn('min-w-0 flex-[1.2]', selectedUid === null && 'hidden md:block')}>
              <MailReadingPane
                detail={detail.data ?? null}
                loading={detail.isLoading}
                error={detail.isError}
                onRetry={() => void detail.refetch()}
                onClose={() => setSelectedUid(null)}
                folder={folder}
                accountId={effectiveAccountId}
                onReply={(msg) => openCompose('reply', msg)}
                onForward={(msg) => openCompose('forward', msg)}
                onAct={(action, msg, target) => void runAction(action, [msg.uid], target)}
                acting={acting}
                folders={folders.data}
              />
            </section>
          </div>
        </>
      )}
    </div>
  );
}
