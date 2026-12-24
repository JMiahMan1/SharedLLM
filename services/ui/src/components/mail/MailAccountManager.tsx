import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { AtSign, Mailbox, Pencil, Plus, SlidersHorizontal, Trash2, X } from 'lucide-react';
import { deleteMailAccount, getMailcowMailboxes, mailErrorText, type MailAccountSummary } from '../../lib/mail';
import { HEADER_ACTION } from '../ui/PageHeader';
import MailAccountForm from './MailAccountForm';
import MailcowLink from './MailcowLink';

interface Props {
  accounts: MailAccountSummary[];
  activeAccountId: string | null;
  onChanged: () => void;
  onClose: () => void;
}

type View = { kind: 'list' } | { kind: 'choose' } | { kind: 'mailcow' } | { kind: 'form'; start: 'address' | 'manual'; account: MailAccountSummary | null };

/** The household's own mailbox is set by an admin; only accounts a person added have a number. */
const isOwn = (account: MailAccountSummary) => /^\d+$/.test(String(account.id));
const nameOf = (account: MailAccountSummary) => account.label || account.from_address || 'mail account';

/** Add, change and remove the signed-in person's own mail accounts. */
export default function MailAccountManager({ accounts, activeAccountId, onChanged, onClose }: Props) {
  const [view, setView] = useState<View>({ kind: 'list' });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState('');
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const boxes = useQuery({ queryKey: ['mail', 'mailcow-mailboxes'], queryFn: getMailcowMailboxes, retry: false, enabled: view.kind === 'choose' });

  const open = (next: View) => {
    setView(next);
    setError('');
    setSaved('');
    setConfirmDeleteId(null);
  };

  const done = (message: string) => {
    open({ kind: 'list' });
    setSaved(message);
    onChanged();
  };

  const remove = async (id: string) => {
    setBusy(true);
    setError('');
    try {
      await deleteMailAccount(id);
      done('The account was removed. Its mail stays on the mail server.');
    } catch (err) {
      setError(mailErrorText(err, 'Could not delete the mail account'));
    } finally {
      setBusy(false);
    }
  };

  const choices = [
    ...(boxes.data?.configured
      ? [{ id: 'mailcow', icon: Mailbox, title: 'My MailCow mailbox', text: 'Choose your mailbox and enter its password.', view: { kind: 'mailcow' } as View }]
      : []),
    { id: 'address', icon: AtSign, title: 'Another address', text: 'Enter the address; Jarvis looks up the servers.', view: { kind: 'form', start: 'address', account: null } as View },
    { id: 'manual', icon: SlidersHorizontal, title: 'Enter everything myself', text: 'For when you know the server names.', view: { kind: 'form', start: 'manual', account: null } as View },
  ];

  const title = view.kind === 'list' ? 'Mail accounts'
    : view.kind === 'form' && view.account ? `Edit ${nameOf(view.account)}`
    : view.kind === 'mailcow' ? 'My MailCow mailbox' : 'Add a mail account';

  return (
    <section className="rounded-2xl border border-white/10 bg-white/5 p-4" aria-label="Mail accounts" data-testid="mail-account-manager">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <h2 className="min-w-0 break-words text-base font-semibold text-white">{title}</h2>
        <div className="flex flex-wrap gap-2">
          {view.kind === 'list' && (
            <button type="button" className={HEADER_ACTION} onClick={() => open({ kind: 'choose' })} data-testid="mail-account-add">
              <Plus size={14} aria-hidden /> Add account
            </button>
          )}
          <button type="button" className={HEADER_ACTION} onClick={onClose} aria-label="Close account manager">
            <X size={14} aria-hidden /> Close
          </button>
        </div>
      </div>

      {error && <p className="mb-3 text-sm text-rose-300" role="alert">{error}</p>}
      {saved && <p className="mb-3 text-sm text-emerald-300" role="status">{saved}</p>}

      {view.kind === 'list' && accounts.length === 0 && <p className="text-sm text-slate-300">No mail accounts yet.</p>}
      {view.kind === 'list' && accounts.length > 0 && (
        <ul className="space-y-2" aria-label="Configured mail accounts">
          {accounts.map((account) => (
            <li key={account.id} className="flex flex-wrap items-center gap-3 rounded-xl border border-white/10 bg-white/5 p-3" data-testid="mail-account-row">
              <div className="min-w-0 flex-1 basis-48">
                <p className="break-words text-sm font-medium text-white">
                  {nameOf(account)}
                  {account.id === activeAccountId && <span className="ml-2 text-xs text-emerald-300">open now</span>}
                </p>
                {account.from_address && account.from_address !== nameOf(account) && (
                  <p className="break-all text-xs text-slate-300">{account.from_address}</p>
                )}
                {!isOwn(account) && <p className="mt-1 text-xs text-slate-300">Set up by an admin</p>}
              </div>
              {isOwn(account) && (
                <div className="flex flex-wrap gap-2">
                  {confirmDeleteId === account.id ? (
                    <>
                      <button type="button" className={HEADER_ACTION} onClick={() => void remove(account.id)} aria-label={`Confirm delete ${nameOf(account)}`} disabled={busy}>
                        Remove account
                      </button>
                      <button type="button" className={HEADER_ACTION} onClick={() => setConfirmDeleteId(null)} disabled={busy}>Keep it</button>
                    </>
                  ) : (
                    <>
                      <button type="button" className={HEADER_ACTION} onClick={() => open({ kind: 'form', start: 'manual', account })} aria-label={`Edit ${nameOf(account)}`} disabled={busy}>
                        <Pencil size={14} aria-hidden /> Edit
                      </button>
                      <button type="button" className={HEADER_ACTION} onClick={() => { setConfirmDeleteId(account.id); setError(''); }} aria-label={`Delete ${nameOf(account)}`} disabled={busy}>
                        <Trash2 size={14} aria-hidden /> Delete
                      </button>
                    </>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}

      {view.kind === 'choose' && (
        <div className="grid gap-3">
          <ul className="grid gap-3 md:grid-cols-3" aria-label="Ways to add an account">
            {choices.map(({ id, icon: Icon, title: name, text, view: next }) => (
              <li key={id}>
                <button
                  type="button"
                  onClick={() => open(next)}
                  data-testid={`mail-choice-${id}`}
                  className="flex h-full w-full items-start gap-3 rounded-xl border border-white/10 bg-white/5 p-4 text-left hover:bg-white/10"
                >
                  <Icon size={20} className="mt-0.5 shrink-0 text-sky-300" aria-hidden />
                  <span className="min-w-0">
                    <span className="block text-sm font-semibold text-white">{name}</span>
                    <span className="mt-1 block text-sm text-slate-300">{text}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
          <div><button type="button" className={HEADER_ACTION} onClick={() => open({ kind: 'list' })}>Back</button></div>
        </div>
      )}

      {view.kind === 'mailcow' && (
        <MailcowLink onLinked={() => done('Your mailbox is linked.')} onBack={() => open({ kind: 'choose' })} />
      )}

      {view.kind === 'form' && (
        <MailAccountForm
          account={view.account}
          start={view.start}
          onSaved={() => done(view.account ? 'The changes are saved.' : 'The account is added.')}
          onCancel={() => open({ kind: view.account ? 'list' : 'choose' })}
        />
      )}
    </section>
  );
}
