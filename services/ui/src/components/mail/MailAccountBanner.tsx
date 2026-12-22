import { useState } from 'react';
import { MailCheck, MailWarning, PlugZap, Settings2 } from 'lucide-react';
import { mailErrorText, testMailConnection, type MailAccount, type MailConnectionTest } from '../../lib/mail';
import { HEADER_ACTION } from '../ui/PageHeader';

/**
 * Who this mailbox is, in one line, and whether it answers right now.
 *
 * An unlinked account can be connected by the signed-in user from the account
 * manager. The page never offers to read anyone else's mail - the gateway only
 * ever sends the signed-in user's own username to the mail service.
 */
export default function MailAccountBanner({
  account,
  accountId = null,
  onManage,
}: {
  account: MailAccount;
  accountId?: string | null;
  onManage?: () => void;
}) {
  const [result, setResult] = useState<MailConnectionTest | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const check = async () => {
    setBusy(true);
    setError('');
    try {
      setResult(await testMailConnection(accountId));
    } catch (err) {
      setError(mailErrorText(err, 'Could not check the mailbox connection'));
    } finally {
      setBusy(false);
    }
  };

  if (!account.linked) {
    return (
      <section
        className="glass-panel rounded-2xl border border-amber-400/20 p-4"
        role="status"
        data-testid="mail-unlinked"
      >
        <div className="flex flex-wrap items-start gap-3">
          <MailWarning size={20} className="mt-0.5 shrink-0 text-amber-300" aria-hidden />
          <div className="min-w-0 flex-1">
            <h2 className="text-sm font-semibold text-white">No mailbox linked yet</h2>
            <p className="mt-1 text-sm text-slate-400">
              Add your own IMAP/SMTP mail account to link it to your Jarvis account. Once it is linked,
              your inbox appears here - and only yours: nobody else in the household can read it.
            </p>
          </div>
          {onManage && (
            <button type="button" className={HEADER_ACTION} onClick={onManage} data-testid="mail-add-account-banner">
              <Settings2 size={14} aria-hidden /> Add account
            </button>
          )}
        </div>
      </section>
    );
  }

  return (
    <section className="glass-panel rounded-2xl border border-white/10 p-4" data-testid="mail-account-banner">
      <div className="flex flex-wrap items-center gap-3">
        <MailCheck size={20} className="shrink-0 text-emerald-300" aria-hidden />
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-semibold text-white">{account.address}</p>
          <p className="text-xs text-slate-400">
            {account.provider ? `${account.provider} mailbox` : 'Mailbox'} linked to your account
          </p>
        </div>
        <button type="button" className={HEADER_ACTION} onClick={() => void check()} disabled={busy}>
          <PlugZap size={14} aria-hidden />
          {busy ? 'Checking...' : 'Check connection'}
        </button>
      </div>

      {error && (
        <p role="alert" className="mt-3 text-sm text-red-300">
          {error}
        </p>
      )}
      {result && (
        <ul className="mt-3 space-y-1 text-sm text-slate-300" aria-label="Connection check results">
          <li data-testid="mail-imap-status">
            {result.imap.ok ? 'IMAP connected' : `IMAP not connected${result.imap.error ? `: ${result.imap.error}` : ''}`}
          </li>
          <li data-testid="mail-smtp-status">
            {result.smtp.configured
              ? result.smtp.ok
                ? 'Outgoing server connected'
                : `Outgoing server not connected${result.smtp.error ? `: ${result.smtp.error}` : ''}`
              : 'No outgoing mail server is configured'}
          </li>
        </ul>
      )}
    </section>
  );
}
