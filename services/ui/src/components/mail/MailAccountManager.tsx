import { useState, type FormEvent } from 'react';
import { Pencil, Plus, Save, Trash2, X } from 'lucide-react';
import {
  createMailAccount,
  deleteMailAccount,
  mailErrorText,
  updateMailAccount,
  type MailAccountConfigInput,
  type MailAccountSummary,
} from '../../lib/mail';
import { HEADER_ACTION } from '../ui/PageHeader';
import PasswordField from '../ui/PasswordField';

interface Props {
  accounts: MailAccountSummary[];
  activeAccountId: string | null;
  onChanged: () => void;
  onClose: () => void;
}

type FormState = {
  label: string;
  provider: string;
  from_address: string;
  imap_host: string;
  imap_port: string;
  imap_tls: boolean;
  imap_user: string;
  imap_pass: string;
  smtp_host: string;
  smtp_port: string;
  smtp_tls: boolean;
  smtp_user: string;
  smtp_pass: string;
};

const EMPTY: FormState = {
  label: '',
  provider: 'generic',
  from_address: '',
  imap_host: '',
  imap_port: '993',
  imap_tls: true,
  imap_user: '',
  imap_pass: '',
  smtp_host: '',
  smtp_port: '587',
  smtp_tls: true,
  smtp_user: '',
  smtp_pass: '',
};

function toPayload(form: FormState, includeSecrets: boolean): MailAccountConfigInput {
  const payload: MailAccountConfigInput = {
    label: form.label.trim(),
    provider: form.provider.trim() || 'generic',
    from_address: form.from_address.trim() || undefined,
    imap_host: form.imap_host.trim(),
    imap_port: Number(form.imap_port) || 993,
    imap_tls: form.imap_tls,
    imap_user: form.imap_user.trim(),
    smtp_host: form.smtp_host.trim() || undefined,
    smtp_port: form.smtp_port ? Number(form.smtp_port) : undefined,
    smtp_tls: form.smtp_tls,
    smtp_user: form.smtp_user.trim() || undefined,
  };
  if (includeSecrets || form.imap_pass) payload.imap_pass = form.imap_pass;
  if (form.smtp_pass) payload.smtp_pass = form.smtp_pass;
  return payload;
}

function formFromAccount(account: MailAccountSummary): FormState {
  // The summary doesn't carry server details; start from defaults and keep identity fields.
  return {
    ...EMPTY,
    label: account.label || '',
    provider: account.provider || 'generic',
    from_address: account.from_address || '',
  };
}

const INPUT =
  'min-h-11 w-full min-w-0 rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-white placeholder:text-slate-500';
const LABEL = 'grid gap-1 text-xs text-slate-300';

/**
 * Add, edit, and delete the signed-in user's own IMAP/SMTP mail accounts.
 * Passwords are only sent when entered; leaving them blank on edit keeps the
 * existing secret on the server.
 */
export default function MailAccountManager({ accounts, activeAccountId, onChanged, onClose }: Props) {
  const [mode, setMode] = useState<'idle' | 'add' | 'edit'>('idle');
  const [editingId, setEditingId] = useState<string | null>(null);
  const [form, setForm] = useState<FormState>(EMPTY);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  const startAdd = () => {
    setMode('add');
    setEditingId(null);
    setForm(EMPTY);
    setError(null);
    setConfirmDeleteId(null);
  };

  const startEdit = (account: MailAccountSummary) => {
    setMode('edit');
    setEditingId(account.id);
    setForm(formFromAccount(account));
    setError(null);
    setConfirmDeleteId(null);
  };

  const cancel = () => {
    setMode('idle');
    setEditingId(null);
    setForm(EMPTY);
    setError(null);
  };

  const set = <K extends keyof FormState>(key: K, value: FormState[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (mode === 'add') {
        const payload = toPayload(form, true);
        if (!payload.imap_pass) {
          setError('IMAP password is required for a new account.');
          return;
        }
        await createMailAccount(payload);
      } else if (mode === 'edit' && editingId) {
        const payload = toPayload(form, false);
        // Don't send blank secrets or blank server fields on edit - server keeps existing.
        const patch: Partial<MailAccountConfigInput> = { ...payload };
        if (!form.imap_pass) delete patch.imap_pass;
        if (!form.smtp_pass) delete patch.smtp_pass;
        if (!form.imap_host.trim()) delete patch.imap_host;
        if (!form.imap_user.trim()) delete patch.imap_user;
        if (!form.smtp_host.trim()) delete patch.smtp_host;
        if (!form.smtp_user.trim()) delete patch.smtp_user;
        if (!form.from_address.trim()) delete patch.from_address;
        await updateMailAccount(editingId, patch);
      }
      cancel();
      onChanged();
    } catch (err) {
      setError(mailErrorText(err, mode === 'add' ? 'Could not add the mail account' : 'Could not update the mail account'));
    } finally {
      setBusy(false);
    }
  };

  const remove = async (id: string) => {
    setBusy(true);
    setError(null);
    try {
      await deleteMailAccount(id);
      if (editingId === id) cancel();
      setConfirmDeleteId(null);
      onChanged();
    } catch (err) {
      setError(mailErrorText(err, 'Could not delete the mail account'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="rounded-2xl border border-white/10 bg-white/5 p-4" aria-label="Mail accounts" data-testid="mail-account-manager">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <h2 className="text-sm font-semibold text-white">Mail accounts</h2>
          <p className="mt-0.5 text-xs text-slate-400">Add or manage your own IMAP/SMTP mail accounts.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          {mode === 'idle' && (
            <button type="button" className={HEADER_ACTION} onClick={startAdd} data-testid="mail-account-add">
              <Plus size={14} aria-hidden /> Add account
            </button>
          )}
          <button type="button" className={HEADER_ACTION} onClick={onClose} aria-label="Close account manager">
            <X size={14} aria-hidden /> Close
          </button>
        </div>
      </div>

      {error && <p className="mb-3 text-sm text-rose-300" role="alert">{error}</p>}

      {accounts.length === 0 && mode === 'idle' && (
        <p className="text-sm text-slate-400">No mail accounts configured yet.</p>
      )}

      {accounts.length > 0 && (
        <ul className="mb-3 space-y-2" aria-label="Configured mail accounts">
          {accounts.map((account) => {
            const isActive = account.id === activeAccountId;
            const confirming = confirmDeleteId === account.id;
            return (
              <li key={account.id} className="flex flex-wrap items-center gap-2 rounded-xl border border-white/10 bg-white/5 p-3" data-testid="mail-account-row">
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-white">
                    {account.label || account.from_address || account.id}
                    {isActive ? <span className="ml-2 text-xs text-emerald-300">(active)</span> : null}
                  </p>
                  <p className="truncate text-xs text-slate-400">
                    {[account.from_address, account.provider].filter(Boolean).join(' | ') || 'Mail account'}
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    className={HEADER_ACTION}
                    onClick={() => startEdit(account)}
                    aria-label={`Edit ${account.label || account.from_address || 'mail account'}`}
                    disabled={busy}
                  >
                    <Pencil size={14} aria-hidden /> Edit
                  </button>
                  {confirming ? (
                    <>
                      <button
                        type="button"
                        className={HEADER_ACTION}
                        onClick={() => void remove(account.id)}
                        aria-label={`Confirm delete ${account.label || account.from_address || 'mail account'}`}
                        disabled={busy}
                      >
                        Confirm delete
                      </button>
                      <button type="button" className={HEADER_ACTION} onClick={() => setConfirmDeleteId(null)} disabled={busy}>
                        Cancel
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      className={HEADER_ACTION}
                      onClick={() => { setConfirmDeleteId(account.id); setError(null); }}
                      aria-label={`Delete ${account.label || account.from_address || 'mail account'}`}
                      disabled={busy}
                    >
                      <Trash2 size={14} aria-hidden /> Delete
                    </button>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}

      {(mode === 'add' || mode === 'edit') && (
        <form onSubmit={(e) => void submit(e)} className="grid gap-3 border-t border-white/10 pt-3" aria-label={mode === 'add' ? 'Add mail account form' : 'Edit mail account form'}>
          <h3 className="text-sm font-medium text-white">{mode === 'add' ? 'Add mail account' : 'Edit mail account'}</h3>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className={LABEL}>
              <span>Account label *</span>
              <input className={INPUT} value={form.label} onChange={(e) => set('label', e.target.value)} required placeholder="Personal mail" autoComplete="off" />
            </label>
            <label className={LABEL}>
              <span>From address</span>
              <input className={INPUT} type="email" value={form.from_address} onChange={(e) => set('from_address', e.target.value)} placeholder="you@example.com" autoComplete="email" />
            </label>
            <label className={LABEL}>
              <span>Provider</span>
              <input className={INPUT} value={form.provider} onChange={(e) => set('provider', e.target.value)} placeholder="generic" autoComplete="off" />
            </label>
          </div>

          <fieldset className="grid gap-3 rounded-xl border border-white/10 p-3">
            <legend className="px-1 text-xs font-medium text-slate-300">IMAP (incoming)</legend>
            <div className="grid gap-3 sm:grid-cols-2">
              <label className={LABEL}>
                <span>{mode === 'add' ? 'IMAP host *' : 'IMAP host (leave blank to keep)'}</span>
                <input className={INPUT} value={form.imap_host} onChange={(e) => set('imap_host', e.target.value)} required={mode === 'add'} placeholder="imap.example.com" autoComplete="off" />
              </label>
              <label className={LABEL}>
                <span>IMAP port {mode === 'add' ? '*' : ''}</span>
                <input className={INPUT} type="number" min={1} max={65535} value={form.imap_port} onChange={(e) => set('imap_port', e.target.value)} required={mode === 'add'} />
              </label>
              <label className={LABEL}>
                <span>{mode === 'add' ? 'IMAP username *' : 'IMAP username (leave blank to keep)'}</span>
                <input className={INPUT} value={form.imap_user} onChange={(e) => set('imap_user', e.target.value)} required={mode === 'add'} placeholder="you@example.com" autoComplete="username" />
              </label>
              <div className={LABEL}>
                <label htmlFor="mail-imap-pass">{mode === 'add' ? 'IMAP password *' : 'IMAP password (leave blank to keep)'}</label>
                <PasswordField id="mail-imap-pass" className={INPUT} value={form.imap_pass} onChange={(e) => set('imap_pass', e.target.value)} required={mode === 'add'} placeholder={mode === 'edit' ? 'Unchanged' : ''} autoComplete="new-password" />
              </div>
            </div>
            <label className="flex min-h-11 items-center gap-2 text-sm text-slate-300">
              <input type="checkbox" checked={form.imap_tls} onChange={(e) => set('imap_tls', e.target.checked)} className="h-5 w-5 rounded border-white/20 bg-white/5" />
              <span>Use TLS for IMAP</span>
            </label>
          </fieldset>

          <fieldset className="grid gap-3 rounded-xl border border-white/10 p-3">
            <legend className="px-1 text-xs font-medium text-slate-300">SMTP (outgoing)</legend>
            <div className="grid gap-3 sm:grid-cols-2">
              <label className={LABEL}>
                <span>SMTP host</span>
                <input className={INPUT} value={form.smtp_host} onChange={(e) => set('smtp_host', e.target.value)} placeholder="smtp.example.com" autoComplete="off" />
              </label>
              <label className={LABEL}>
                <span>SMTP port</span>
                <input className={INPUT} type="number" min={1} max={65535} value={form.smtp_port} onChange={(e) => set('smtp_port', e.target.value)} />
              </label>
              <label className={LABEL}>
                <span>SMTP username</span>
                <input className={INPUT} value={form.smtp_user} onChange={(e) => set('smtp_user', e.target.value)} placeholder="you@example.com" autoComplete="username" />
              </label>
              <div className={LABEL}>
                <label htmlFor="mail-smtp-pass">{mode === 'add' ? 'SMTP password' : 'SMTP password (leave blank to keep)'}</label>
                <PasswordField id="mail-smtp-pass" className={INPUT} value={form.smtp_pass} onChange={(e) => set('smtp_pass', e.target.value)} placeholder={mode === 'edit' ? 'Unchanged' : ''} autoComplete="new-password" />
              </div>
            </div>
            <label className="flex min-h-11 items-center gap-2 text-sm text-slate-300">
              <input type="checkbox" checked={form.smtp_tls} onChange={(e) => set('smtp_tls', e.target.checked)} className="h-5 w-5 rounded border-white/20 bg-white/5" />
              <span>Use TLS for SMTP</span>
            </label>
          </fieldset>

          <div className="flex flex-wrap gap-2">
            <button type="submit" className={HEADER_ACTION} disabled={busy}>
              <Save size={14} aria-hidden /> {busy ? 'Saving...' : mode === 'add' ? 'Add account' : 'Save changes'}
            </button>
            <button type="button" className={HEADER_ACTION} onClick={cancel} disabled={busy}>
              Cancel
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
