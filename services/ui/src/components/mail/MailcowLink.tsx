import { useState, type FormEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import { getMailcowMailboxes, linkMailcow, mailErrorText, type MailProtocolResult } from '../../lib/mail';
import { HEADER_ACTION } from '../ui/PageHeader';
import PasswordField from '../ui/PasswordField';
import MailTestResults from './MailTestResults';
import { INPUT, LABEL, PRIMARY } from './styles';

/** Pick your own MailCow mailbox and prove it with its password; the rest is filled in. */
export default function MailcowLink({ onLinked, onBack }: { onLinked: () => void; onBack: () => void }) {
  const boxes = useQuery({ queryKey: ['mail', 'mailcow-mailboxes'], queryFn: getMailcowMailboxes, retry: false });
  const [picked, setPicked] = useState<string | null>(null);
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [results, setResults] = useState<MailProtocolResult[]>([]);
  const address = picked ?? boxes.data?.suggested ?? '';

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError('');
    setResults([]);
    try {
      const answer = await linkMailcow(address, password);
      if (answer.ok) onLinked();
      else setResults(answer.results);
    } catch (err) {
      setError(mailErrorText(err, 'Could not link the mailbox'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={(e) => void submit(e)} className="grid gap-4" aria-label="Link my MailCow mailbox">
      {boxes.isLoading && <p className="text-sm text-slate-300" role="status">Loading the mailboxes</p>}
      {boxes.error && <p className="text-sm text-rose-300" role="alert">{mailErrorText(boxes.error, 'Could not load the mailboxes')}</p>}
      {boxes.data && boxes.data.mailboxes.length === 0 && (
        <p className="text-sm text-slate-300">MailCow has no active mailbox yet. An admin can add one there.</p>
      )}
      {boxes.data && boxes.data.mailboxes.length > 0 && (
        <>
          <label className={LABEL}>
            <span>Your mailbox</span>
            <select className={INPUT} value={address} onChange={(e) => { setPicked(e.target.value); setResults([]); }} required>
              <option value="" className="bg-slate-950">Choose your mailbox</option>
              {boxes.data.mailboxes.map((box) => (
                <option key={box.address} value={box.address} className="bg-slate-950">
                  {box.name ? `${box.name} (${box.address})` : box.address}
                </option>
              ))}
            </select>
          </label>
          {address && <p className="-mt-2 break-all text-xs text-slate-300">{address}</p>}
          <div className={LABEL}>
            <label htmlFor="mailcow-pass">Password of this mailbox</label>
            <PasswordField id="mailcow-pass" className={INPUT} value={password} onChange={(e) => setPassword(e.target.value)} required autoComplete="current-password" />
          </div>
        </>
      )}
      {error && <p className="text-sm text-rose-300" role="alert">{error}</p>}
      <MailTestResults results={results} busy={busy} waiting="Signing in to your mailbox" />
      <div className="flex flex-wrap gap-2">
        <button type="submit" className={PRIMARY} disabled={busy || !address || !password}>Link this mailbox</button>
        <button type="button" className={HEADER_ACTION} onClick={onBack} disabled={busy}>Back</button>
      </div>
    </form>
  );
}
