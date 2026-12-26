import { useState, type FormEvent } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { BookOpen, Loader2 } from 'lucide-react';
import {
  absErrorText,
  getAbsConnection,
  removeAbsConnection,
  saveAbsConnection,
  testAbsConnection,
  type AbsCheck,
  type AbsConnection,
  type AbsConnectionInput,
} from '../../lib/abs';
import { HEADER_ACTION } from '../ui/PageHeader';
import PasswordField from '../ui/PasswordField';
import { confirmDialog } from '../ui/confirmDialog';
import { INPUT, LABEL, PRIMARY } from '../mail/styles';

const KEY = ['abs', 'abs-connection'];

function Editor({ stored, onSaved }: { stored: AbsConnection; onSaved: (message: string) => void }) {
  const [form, setForm] = useState<AbsConnectionInput>({
    url: stored.url, auth: stored.auth, admin_user: stored.admin_user, secret: '',
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [check, setCheck] = useState<AbsCheck | null>(null);
  const change = (values: Partial<AbsConnectionInput>) => {
    setForm((before) => ({ ...before, ...values }));
    setCheck(null);
  };
  const withKey = form.auth === 'api_key';
  const keeps = stored.has_secret && stored.auth === form.auth;

  const run = async (save: boolean) => {
    setBusy(true);
    setError('');
    setCheck(null);
    try {
      const answer = await testAbsConnection(form);
      setCheck(answer);
      if (save && answer.ok) {
        await saveAbsConnection(form);
        onSaved(`Audiobookshelf is connected${answer.version ? `, version ${answer.version}` : ''}.`);
      }
    } catch (err) {
      setError(absErrorText(err, 'Could not reach Audiobookshelf'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={(e: FormEvent) => { e.preventDefault(); void run(true); }} className="mt-4 grid gap-4" aria-label="Audiobookshelf connection">
      <label className={LABEL}>
        <span>Audiobookshelf address</span>
        <input className={INPUT} value={form.url} onChange={(e) => change({ url: e.target.value })} required inputMode="url" placeholder="https://abs.example.com" autoComplete="off" autoCapitalize="none" />
      </label>
      <label className={LABEL}>
        <span>Sign in with</span>
        <select className={INPUT} value={form.auth} onChange={(e) => change({ auth: e.target.value as 'api_key' | 'password', secret: '' })}>
          <option value="api_key" className="bg-slate-950">API key (recommended)</option>
          <option value="password" className="bg-slate-950">Administrator name and password</option>
        </select>
      </label>
      {!withKey ? (
        <label className={LABEL}>
          <span>Administrator name</span>
          <input className={INPUT} value={form.admin_user} onChange={(e) => change({ admin_user: e.target.value })} required autoComplete="off" autoCapitalize="none" />
        </label>
      ) : null}
      <div className={LABEL}>
        <label htmlFor="abs-secret">{withKey ? 'API key' : 'Administrator password'}{keeps ? ' (leave blank to keep the saved one)' : ''}</label>
        <PasswordField id="abs-secret" className={INPUT} value={form.secret} onChange={(e) => change({ secret: e.target.value })} required={!keeps} autoComplete="new-password" />
      </div>
      <div aria-live="polite" className="text-sm">
        {busy && <p className="flex items-center gap-2 text-slate-300"><Loader2 size={16} className="animate-spin motion-reduce:animate-none" aria-hidden /> Asking Audiobookshelf</p>}
        {check?.ok && (
          <p className="text-emerald-300">
            It works. {check.version ? `Audiobookshelf version ${check.version}.` : ''} {check.message}
          </p>
        )}
        {check && !check.ok && (
          <div className="break-words text-red-300">
            <p>{check.message}</p>
            {check.hint && <p className="mt-1 text-slate-200">{check.hint}</p>}
          </div>
        )}
      </div>
      {error && <p className="text-sm text-red-300" role="alert">{error}</p>}
      <div className="flex flex-wrap gap-2">
        <button type="submit" className={PRIMARY} disabled={busy}>Test and save</button>
        <button type="button" className={HEADER_ACTION} disabled={busy} onClick={() => void run(false)}>Only test</button>
      </div>
    </form>
  );
}

/** Admin: connect the household's Audiobookshelf once, with its administrator's key. */
export default function AbsConnectionCard() {
  const qc = useQueryClient();
  const stored = useQuery({ queryKey: KEY, queryFn: getAbsConnection, retry: false });
  const [open, setOpen] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  const refresh = (text: string) => {
    setMessage(text);
    setOpen(false);
    void qc.invalidateQueries({ queryKey: KEY });
  };

  const remove = async () => {
    if (!(await confirmDialog({ title: 'Disconnect Audiobookshelf?', body: 'Nobody can use the household connection until it is set up again.', confirmLabel: 'Disconnect' }))) return;
    setError('');
    try {
      await removeAbsConnection();
      refresh('Audiobookshelf is disconnected.');
    } catch (err) {
      setError(absErrorText(err, 'Could not disconnect Audiobookshelf'));
    }
  };

  return (
    <section className="glass-panel rounded-2xl border border-white/10 p-4 sm:p-5" aria-label="Audiobookshelf" data-testid="abs-card">
      <div className="flex flex-wrap items-start gap-3">
        <BookOpen size={20} className="mt-0.5 shrink-0 text-amber-300" aria-hidden />
        <div className="min-w-0 flex-1 basis-48">
          <h3 className="text-base font-semibold text-white">Audiobookshelf</h3>
          <p className="mt-1 break-words text-sm text-slate-300">
            {stored.data?.configured
              ? `Connected to ${stored.data.url}`
              : 'Connect your audiobookshelf server once. The administrator\'s key links the household.'}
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
      {stored.error && <p className="mt-3 text-sm text-red-300" role="alert">{absErrorText(stored.error, 'Could not load the Audiobookshelf connection')}</p>}
      {message && <p className="mt-3 text-sm text-emerald-300" role="status">{message}</p>}
      {error && <p className="mt-3 text-sm text-red-300" role="alert">{error}</p>}
      {open && stored.data && <Editor stored={stored.data} onSaved={refresh} />}
    </section>
  );
}
