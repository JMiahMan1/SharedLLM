import { useState, type FormEvent } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Loader2, Mailbox } from 'lucide-react';
import {
  getMailcowConnection,
  mailErrorText,
  removeMailcowConnection,
  saveMailcowConnection,
  testMailcowConnection,
  type MailcowCheck,
  type MailcowConnection,
  type MailcowConnectionInput,
} from '../../lib/mail';
import { HEADER_ACTION } from '../ui/PageHeader';
import PasswordField from '../ui/PasswordField';
import { confirmDialog } from '../ui/confirmDialog';
import { INPUT, LABEL, PRIMARY } from '../mail/styles';

const KEY = ['mail', 'mailcow-connection'];

function Editor({ stored, onSaved }: { stored: MailcowConnection; onSaved: (message: string) => void }) {
  const [form, setForm] = useState<MailcowConnectionInput>({
    url: stored.url, auth: stored.auth, admin_user: stored.admin_user, secret: '', own_certificate: stored.own_certificate,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [check, setCheck] = useState<MailcowCheck | null>(null);
  const change = (values: Partial<MailcowConnectionInput>) => {
    setForm((before) => ({ ...before, ...values }));
    setCheck(null);
  };
  const withKey = form.auth === 'key';
  const keeps = stored.has_secret && stored.auth === form.auth;

  const run = async (save: boolean) => {
    setBusy(true);
    setError('');
    setCheck(null);
    try {
      const answer = await testMailcowConnection(form);
      setCheck(answer);
      if (save && answer.ok) {
        await saveMailcowConnection(form);
        onSaved(`MailCow is connected, with ${answer.mailboxes} ${answer.mailboxes === 1 ? 'mailbox' : 'mailboxes'}.`);
      }
    } catch (err) {
      setError(mailErrorText(err, 'Could not reach MailCow'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={(e: FormEvent) => { e.preventDefault(); void run(true); }} className="mt-4 grid gap-4" aria-label="MailCow connection">
      <label className={LABEL}>
        <span>MailCow address</span>
        <input className={INPUT} value={form.url} onChange={(e) => change({ url: e.target.value })} required inputMode="url" placeholder="https://mail.example.com" autoComplete="off" autoCapitalize="none" />
      </label>
      <label className={LABEL}>
        <span>Sign in with</span>
        <select className={INPUT} value={form.auth} onChange={(e) => change({ auth: e.target.value as 'key' | 'password', secret: '' })}>
          <option value="key" className="bg-slate-950">API key (recommended)</option>
          <option value="password" className="bg-slate-950">Admin name and password</option>
        </select>
      </label>
      {withKey ? (
        <p className="text-sm text-slate-300">
          In MailCow, open System, Configuration, Access, API. A read-only key is enough. Allow the address of this server there.
        </p>
      ) : (
        <label className={LABEL}>
          <span>Admin name</span>
          <input className={INPUT} value={form.admin_user} onChange={(e) => change({ admin_user: e.target.value })} required autoComplete="off" autoCapitalize="none" />
        </label>
      )}
      <div className={LABEL}>
        <label htmlFor="mailcow-secret">{withKey ? 'API key' : 'Admin password'}{keeps ? ' (leave blank to keep the saved one)' : ''}</label>
        <PasswordField id="mailcow-secret" className={INPUT} value={form.secret} onChange={(e) => change({ secret: e.target.value })} required={!keeps} autoComplete="new-password" />
      </div>
      <label className="flex min-h-11 items-center gap-3 text-sm text-slate-300">
        <input type="checkbox" checked={form.own_certificate} onChange={(e) => change({ own_certificate: e.target.checked })} className="h-5 w-5 shrink-0" />
        <span>MailCow uses a certificate I made myself</span>
      </label>
      <div aria-live="polite" className="text-sm">
        {busy && <p className="flex items-center gap-2 text-slate-300"><Loader2 size={16} className="animate-spin motion-reduce:animate-none" aria-hidden /> Asking MailCow</p>}
        {check?.ok && <p className="text-emerald-300">It works: version {check.version}, {check.mailboxes} mailboxes.</p>}
        {check && !check.ok && (
          <div className="break-words text-rose-300">
            <p>{check.message}</p>
            {check.hint && <p className="mt-1 text-slate-200">{check.hint}</p>}
          </div>
        )}
      </div>
      {error && <p className="text-sm text-rose-300" role="alert">{error}</p>}
      <div className="flex flex-wrap gap-2">
        <button type="submit" className={PRIMARY} disabled={busy}>Test and save</button>
        <button type="button" className={HEADER_ACTION} disabled={busy} onClick={() => void run(false)}>Only test</button>
      </div>
    </form>
  );
}

/** Admin: connect the household's MailCow once, so everyone can link their own mailbox. */
export default function MailcowConnectionCard() {
  const qc = useQueryClient();
  const stored = useQuery({ queryKey: KEY, queryFn: getMailcowConnection, retry: false });
  const [open, setOpen] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  const refresh = (text: string) => {
    setMessage(text);
    setOpen(false);
    void qc.invalidateQueries({ queryKey: KEY });
    void qc.invalidateQueries({ queryKey: ['mail', 'mailcow-mailboxes'] });
  };

  const remove = async () => {
    if (!(await confirmDialog({ title: 'Disconnect MailCow?', body: 'Mailboxes that are already linked keep working. Nobody can link a new one until it is connected again.', confirmLabel: 'Disconnect' }))) return;
    setError('');
    try {
      await removeMailcowConnection();
      refresh('MailCow is disconnected.');
    } catch (err) {
      setError(mailErrorText(err, 'Could not disconnect MailCow'));
    }
  };

  return (
    <section className="glass-panel rounded-2xl border border-white/10 p-4 sm:p-5" aria-label="MailCow" data-testid="mailcow-card">
      <div className="flex flex-wrap items-start gap-3">
        <Mailbox size={20} className="mt-0.5 shrink-0 text-sky-300" aria-hidden />
        <div className="min-w-0 flex-1 basis-48">
          <h3 className="text-base font-semibold text-white">MailCow</h3>
          <p className="mt-1 break-words text-sm text-slate-300">
            {stored.data?.configured
              ? `Connected to ${stored.data.url}`
              : 'Connect your mail server once. Everyone can then link their own mailbox with only its password.'}
          </p>
        </div>
        {stored.data && (
          <div className="flex flex-wrap gap-2">
            <button type="button" className={HEADER_ACTION} aria-expanded={open} onClick={() => { setOpen((v) => !v); setMessage(''); }}>
              {open ? 'Close' : stored.data.configured ? 'Change' : 'Connect'}
            </button>
            {stored.data.configured && !open && (
              <button type="button" className={HEADER_ACTION} onClick={() => void remove()}>Disconnect</button>
            )}
          </div>
        )}
      </div>
      {stored.error && <p className="mt-3 text-sm text-rose-300" role="alert">{mailErrorText(stored.error, 'Could not load the MailCow connection')}</p>}
      {message && <p className="mt-3 text-sm text-emerald-300" role="status">{message}</p>}
      {error && <p className="mt-3 text-sm text-rose-300" role="alert">{error}</p>}
      {open && stored.data && <Editor stored={stored.data} onSaved={refresh} />}
    </section>
  );
}
