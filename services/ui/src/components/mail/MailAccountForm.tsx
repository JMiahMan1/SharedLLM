import { useState, type FormEvent } from 'react';
import { ChevronDown, Search, Send } from 'lucide-react';
import {
  createMailAccount,
  discoverMail,
  mailErrorText,
  sendOwnTestMail,
  testMailAccount,
  updateMailAccount,
  type MailAccountConfigInput,
  type MailAccountSummary,
  type MailProtocolResult,
  type MailTestInput,
} from '../../lib/mail';
import { HEADER_ACTION } from '../ui/PageHeader';
import PasswordField from '../ui/PasswordField';
import MailTestResults from './MailTestResults';
import { INPUT, LABEL, PRIMARY } from './styles';

type FormState = {
  label: string;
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
  dav_url: string;
  pop3_host: string;
  sieve_host: string;
};

const EMPTY: FormState = {
  label: '', from_address: '',
  imap_host: '', imap_port: '993', imap_tls: true, imap_user: '', imap_pass: '',
  smtp_host: '', smtp_port: '465', smtp_tls: true, smtp_user: '', smtp_pass: '',
  dav_url: '', pop3_host: '', sieve_host: '',
};

/** The usual port for each kind of encryption: [from the start, STARTTLS]. */
const PORTS = { imap: ['993', '143'], smtp: ['465', '587'] } as const;

function fromAccount(account: MailAccountSummary): FormState {
  return {
    ...EMPTY,
    label: account.label || '',
    from_address: account.from_address || '',
    imap_host: account.imap_host || '',
    imap_port: String(account.imap_port ?? 993),
    // Older accounts were saved with "TLS" on a STARTTLS port; show what is really used.
    imap_tls: (account.imap_tls ?? true) && account.imap_port !== 143,
    imap_user: account.imap_user || '',
    smtp_host: account.smtp_host || '',
    smtp_port: String(account.smtp_port ?? 587),
    smtp_tls: (account.smtp_tls ?? false) && ![25, 587, 2525].includes(account.smtp_port ?? 587),
    smtp_user: account.smtp_user || '',
    dav_url: account.dav_url || '',
  };
}

function toPayload(form: FormState): MailAccountConfigInput {
  const payload: MailAccountConfigInput = {
    label: form.label.trim() || form.from_address.trim() || form.imap_user.trim(),
    from_address: form.from_address.trim(),
    imap_host: form.imap_host.trim(),
    imap_port: Number(form.imap_port),
    imap_tls: form.imap_tls,
    imap_user: form.imap_user.trim(),
    smtp_host: form.smtp_host.trim(),
    smtp_port: Number(form.smtp_port),
    smtp_tls: form.smtp_tls,
    smtp_user: form.smtp_user.trim(),
    dav_url: form.dav_url.trim(),
  };
  if (form.imap_pass) payload.imap_pass = form.imap_pass;
  if (form.smtp_pass) payload.smtp_pass = form.smtp_pass;
  return payload;
}

/**
 * Add or change one mail account. "Find my settings" fills the servers in from
 * the address; saving tests every server first and only then stores anything.
 */
export default function MailAccountForm({ account, start, onSaved, onCancel }: {
  account: MailAccountSummary | null;
  /** `address`: ask for the address first. `manual`: every field at once. */
  start: 'address' | 'manual';
  onSaved: () => void;
  onCancel: () => void;
}) {
  const [form, setForm] = useState<FormState>(() => (account ? fromAccount(account) : EMPTY));
  const [showServers, setShowServers] = useState(start === 'manual' || account !== null);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [working, setWorking] = useState<'' | 'find' | 'test' | 'mail' | 'save'>('');
  const [results, setResults] = useState<MailProtocolResult[]>([]);
  const busy = working !== '';
  const failed = results.some((r) => !r.ok);

  const change = (values: Partial<FormState>) => {
    setForm((before) => ({ ...before, ...values }));
    setResults([]);
  };

  const setEncryption = (kind: 'imap' | 'smtp', direct: boolean) => {
    const usual: readonly string[] = PORTS[kind];
    const port = form[`${kind}_port`];
    const next = usual.includes(port) || port === '' ? usual[direct ? 0 : 1] : port;
    change(kind === 'imap' ? { imap_tls: direct, imap_port: next } : { smtp_tls: direct, smtp_port: next });
  };

  const run = async (what: typeof working, fallback: string, work: () => Promise<void>) => {
    setWorking(what);
    setError('');
    try {
      await work();
    } catch (err) {
      setError(mailErrorText(err, fallback));
    } finally {
      setWorking('');
    }
  };

  const testInput = (): MailTestInput => ({
    ...toPayload(form),
    pop3_host: form.pop3_host.trim(),
    sieve_host: form.sieve_host.trim(),
    ...(account ? { account_id: account.id } : {}),
  });

  const find = () => run('find', 'Could not look for the settings', async () => {
    const address = form.from_address.trim();
    const answer = await discoverMail(address);
    const s = answer.settings;
    change({
      imap_user: s.imap_user || address,
      smtp_user: s.smtp_user || address,
      ...(s.imap_host ? { imap_host: s.imap_host, imap_port: String(s.imap_port), imap_tls: Boolean(s.imap_tls) } : {}),
      ...(s.smtp_host ? { smtp_host: s.smtp_host, smtp_port: String(s.smtp_port), smtp_tls: Boolean(s.smtp_tls) } : {}),
    });
    setShowServers(true);
    setNotice(answer.found
      ? 'Settings found. Check them, then test and save.'
      : 'No settings were found for this address. Your mail provider lists them in its help pages.');
  });

  const store = async () => {
    const payload = toPayload(form);
    if (account) await updateMailAccount(account.id, payload);
    else await createMailAccount(payload);
    onSaved();
  };

  const test = () => run('test', 'Could not run the test', async () => setResults((await testMailAccount(testInput())).results));

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!showServers) {
      void find();
      return;
    }
    void run('test', 'Could not save the mail account', async () => {
      const answer = await testMailAccount(testInput());
      setResults(answer.results);
      if (answer.ok) await store();
    });
  };

  const encryption = (kind: 'imap' | 'smtp') => (
    <label className={LABEL}>
      <span>Encryption</span>
      <select className={INPUT} value={form[`${kind}_tls`] ? 'direct' : 'starttls'} onChange={(e) => setEncryption(kind, e.target.value === 'direct')}>
        <option value="direct" className="bg-slate-950">SSL/TLS</option>
        <option value="starttls" className="bg-slate-950">STARTTLS</option>
      </select>
    </label>
  );

  return (
    <form onSubmit={submit} className="grid gap-4" aria-label={account ? 'Edit mail account form' : 'Add mail account form'}>
      <div className="grid gap-4 sm:grid-cols-2">
        <label className={LABEL}>
          <span>Mail address</span>
          <input className={INPUT} type="email" value={form.from_address} onChange={(e) => change({ from_address: e.target.value })} required placeholder="you@example.com" autoComplete="email" />
        </label>
        <div className={LABEL}>
          <label htmlFor="mail-imap-pass">{account ? 'New password (leave blank to keep the old one)' : 'Password'}</label>
          <PasswordField id="mail-imap-pass" className={INPUT} value={form.imap_pass} onChange={(e) => change({ imap_pass: e.target.value })} required={!account} autoComplete="new-password" />
        </div>
      </div>

      {notice && <p className="text-sm text-slate-200" role="status">{notice}</p>}

      {showServers && (
        <>
          <label className={LABEL}>
            <span>Name for this account (optional)</span>
            <input className={INPUT} value={form.label} onChange={(e) => change({ label: e.target.value })} placeholder="Personal mail" autoComplete="off" />
          </label>
          <fieldset className="grid gap-4 rounded-xl border border-white/10 p-3">
            <legend className="px-1 text-sm font-medium text-slate-200">Incoming mail (IMAP)</legend>
            <label className={LABEL}>
              <span>Incoming server</span>
              <input className={INPUT} value={form.imap_host} onChange={(e) => change({ imap_host: e.target.value })} required placeholder="imap.example.com" autoComplete="off" autoCapitalize="none" />
            </label>
            <div className="grid grid-cols-2 gap-4">
              {encryption('imap')}
              <label className={LABEL}>
                <span>Port</span>
                <input className={INPUT} type="number" inputMode="numeric" min={1} max={65535} value={form.imap_port} onChange={(e) => change({ imap_port: e.target.value })} required aria-label="Incoming port" />
              </label>
            </div>
            <label className={LABEL}>
              <span>User name</span>
              <input className={INPUT} value={form.imap_user} onChange={(e) => change({ imap_user: e.target.value })} required aria-label="Incoming user name" placeholder="you@example.com" autoComplete="off" autoCapitalize="none" />
            </label>
          </fieldset>
          <fieldset className="grid gap-4 rounded-xl border border-white/10 p-3">
            <legend className="px-1 text-sm font-medium text-slate-200">Outgoing mail (SMTP)</legend>
            <label className={LABEL}>
              <span>Outgoing server (leave blank to only read mail)</span>
              <input className={INPUT} value={form.smtp_host} onChange={(e) => change({ smtp_host: e.target.value })} placeholder="smtp.example.com" autoComplete="off" autoCapitalize="none" />
            </label>
            <div className="grid grid-cols-2 gap-4">
              {encryption('smtp')}
              <label className={LABEL}>
                <span>Port</span>
                <input className={INPUT} type="number" inputMode="numeric" min={1} max={65535} value={form.smtp_port} onChange={(e) => change({ smtp_port: e.target.value })} required aria-label="Outgoing port" />
              </label>
            </div>
          </fieldset>
          <details className="group rounded-xl border border-white/10 px-3">
            <summary className="flex min-h-11 cursor-pointer list-none items-center justify-between gap-2 text-sm text-slate-200 [&::-webkit-details-marker]:hidden">
              More settings
              <ChevronDown size={16} className="shrink-0 transition-transform group-open:rotate-180 motion-reduce:transition-none" aria-hidden />
            </summary>
            <div className="grid gap-4 pb-3">
              <label className={LABEL}>
                <span>Outgoing user name (blank: the same as incoming)</span>
                <input className={INPUT} value={form.smtp_user} onChange={(e) => change({ smtp_user: e.target.value })} autoComplete="off" autoCapitalize="none" />
              </label>
              <div className={LABEL}>
                <label htmlFor="mail-smtp-pass">Outgoing password (blank: the same as incoming)</label>
                <PasswordField id="mail-smtp-pass" className={INPUT} value={form.smtp_pass} onChange={(e) => change({ smtp_pass: e.target.value })} autoComplete="new-password" />
              </div>
              <label className={LABEL}>
                <span>Calendar and contacts address (CalDAV)</span>
                <input className={INPUT} type="url" value={form.dav_url} onChange={(e) => change({ dav_url: e.target.value })} placeholder="https://mail.example.com/dav/" autoComplete="off" />
              </label>
              <p className="text-sm text-slate-300">These two are only tested, not saved:</p>
              <label className={LABEL}>
                <span>POP3 server</span>
                <input className={INPUT} value={form.pop3_host} onChange={(e) => change({ pop3_host: e.target.value })} placeholder="pop.example.com" autoComplete="off" autoCapitalize="none" />
              </label>
              <label className={LABEL}>
                <span>Mail filter server (ManageSieve)</span>
                <input className={INPUT} value={form.sieve_host} onChange={(e) => change({ sieve_host: e.target.value })} placeholder="mail.example.com" autoComplete="off" autoCapitalize="none" />
              </label>
            </div>
          </details>
        </>
      )}

      {error && <p className="text-sm text-red-300" role="alert">{error}</p>}
      <MailTestResults
        results={results}
        busy={working === 'test' || working === 'find' || working === 'mail'}
        waiting={working === 'find' ? 'Looking for the settings' : working === 'mail' ? 'Sending the test mail' : undefined}
      />

      <div className="flex flex-wrap gap-2">
        {showServers ? (
          <>
            <button type="submit" className={PRIMARY} disabled={busy}>Test and save</button>
            {failed && (
              <button type="button" className={HEADER_ACTION} disabled={busy} onClick={() => void run('save', 'Could not save the mail account', store)}>
                Save anyway
              </button>
            )}
            <button type="button" className={HEADER_ACTION} disabled={busy} onClick={() => void test()}>Only test</button>
            {form.smtp_host.trim() && (
              <button
                type="button"
                className={HEADER_ACTION}
                disabled={busy}
                onClick={() => void run('mail', 'Could not send the test mail', async () => setResults([await sendOwnTestMail(testInput())]))}
              >
                <Send size={14} aria-hidden /> Send me a test mail
              </button>
            )}
          </>
        ) : (
          <button type="submit" className={PRIMARY} disabled={busy}><Search size={16} aria-hidden /> Find my settings</button>
        )}
        <button type="button" className={HEADER_ACTION} onClick={onCancel} disabled={busy}>{account ? 'Cancel' : 'Back'}</button>
      </div>
    </form>
  );
}
