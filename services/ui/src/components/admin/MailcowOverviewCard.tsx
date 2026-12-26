import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Activity, Loader2 } from 'lucide-react';
import {
  getMailcowOverview,
  mailErrorText,
  type MailcowOverviewPart,
} from '../../lib/mail';
import { HEADER_ACTION } from '../ui/PageHeader';
import MailcowLogsSection from './MailcowLogsSection';

const KEY = ['mail', 'mailcow-overview'];

const bytes = (value: number | undefined): string => {
  if (value === undefined || Number.isNaN(value)) return '?';
  if (value < 1024) return `${value} B`;
  const units = ['KiB', 'MiB', 'GiB', 'TiB'];
  let size = value / 1024;
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit += 1;
  }
  return `${size.toFixed(size >= 100 || Number.isInteger(size) ? 0 : 1)} ${units[unit]}`;
};

/** MailCow passes on the words of `df` ("11G", "28%"); a plain number is a size in bytes or a share. */
const size = (value: string | number): string => (typeof value === 'number' ? bytes(value) : value);
const share = (value: string | number): string => (typeof value === 'number' ? `${Math.round(value)}%` : value);

const when = (unix: number | undefined): string => {
  if (unix === undefined || Number.isNaN(unix) || unix <= 0) return 'never';
  const date = new Date(unix * 1000);
  if (Number.isNaN(date.getTime())) return 'never';
  return date.toLocaleString();
};

/** The heading row of the card: icon, title, and the Try again button when something went wrong. */
function Head({ failed, onRetry }: { failed: boolean; onRetry: () => void }) {
  return (
    <div className="flex flex-wrap items-start gap-3">
      <Activity size={20} className="mt-0.5 shrink-0 text-sky-300" aria-hidden />
      <div className="min-w-0 flex-1 basis-48">
        <h3 className="text-base font-semibold text-white">MailCow overview</h3>
        <p className="mt-1 break-words text-sm text-slate-300">
          The numbers from your mail server: mailboxes, queue, disk and more.
        </p>
      </div>
      {failed && (
        <button type="button" className={HEADER_ACTION} onClick={onRetry}>Try again</button>
      )}
    </div>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-x-3">
      <dt className="text-sm text-slate-300">{label}</dt>
      <dd className="text-sm font-semibold text-white">{value}</dd>
    </div>
  );
}

/** One part: a short list of label/value rows, or the reason it is unavailable. */
function Part({ name, part }: { name: string; part: MailcowOverviewPart | undefined }) {
  if (!part) return null;
  if (!part.ok) {
    return (
      <div className="break-words rounded-xl border border-amber-400/30 bg-amber-400/10 p-3 text-sm">
        <p className="font-semibold text-amber-200">{name} unavailable</p>
        <p className="mt-0.5 text-slate-200">{part.message || 'MailCow did not answer.'}</p>
        {part.hint && <p className="mt-0.5 text-slate-300">{part.hint}</p>}
      </div>
    );
  }
  const data = (part.data ?? {}) as Record<string, unknown>;
  const rows: Array<[string, string]> = [];
  if (name === 'Mailboxes') {
    const m = data as { total?: number; active?: number; used_bytes?: number; last_sign_ins?: Record<string, number> };
    rows.push(
      ['Mailboxes', `${m.total ?? '?'} (${m.active ?? '?'} active)`],
      ['Storage used by mail', bytes(m.used_bytes)],
      ...Object.entries(m.last_sign_ins ?? {}).sort((a, b) => b[1] - a[1]).map(
        ([address, at]) => [`Last sign-in ${address}`, when(at)] as [string, string],
      ),
    );
  } else if (name === 'Domains') {
    const d = data as { total?: number; active?: number };
    rows.push(['Domains', `${d.total ?? '?'} (${d.active ?? '?'} active)`]);
  } else if (name === 'Mail queue') {
    rows.push(['Waiting in the queue', String(data.waiting ?? '?')]);
  } else if (name === 'Quarantine') {
    rows.push(['Held by the quarantine', String(data.held ?? '?')]);
  } else if (name === 'Services') {
    const states = Object.entries(data as Record<string, string>);
    const up = states.filter(([, state]) => state === 'running');
    const down = states.filter(([, state]) => state !== 'running');
    rows.push(
      ['Services running', `${up.length} of ${states.length}`],
      ...down.map(([service, state]) => [service, state] as [string, string]),
    );
  } else if (name === 'Disk') {
    const d = data as { disk?: string; used?: string | number; total?: string | number; used_percent?: string | number };
    if (d.used_percent !== undefined) rows.push(['Disk usage', share(d.used_percent)]);
    if (d.used !== undefined && d.total !== undefined) {
      rows.push(['Space used', `${size(d.used)} of ${size(d.total)}`]);
    }
    if (d.disk) rows.push(['Disk', d.disk]);
  } else if (name === 'Version') {
    rows.push(['MailCow version', String(data ?? '?')]);
  }
  if (rows.length === 0) return null;
  return (
    <div className="min-w-0">
      <h4 className="text-sm font-semibold text-white">{name}</h4>
      <dl className="mt-1 grid gap-0.5">
        {rows.map(([label, value]) => <Row key={label} label={label} value={value} />)}
      </dl>
    </div>
  );
}

/** Admin: the numbers from the household's connected MailCow, one failing part never hides the rest. */
export default function MailcowOverviewCard() {
  const qc = useQueryClient();
  const overview = useQuery({ queryKey: KEY, queryFn: getMailcowOverview, retry: false });
  const retry = () => void qc.invalidateQueries({ queryKey: KEY });
  const partFailed = !!overview.data?.configured
    && Object.values(overview.data.parts).some((part) => part && !part.ok);

  return (
    <section className="glass-panel rounded-2xl border border-white/10 p-4 sm:p-5" aria-label="MailCow overview" data-testid="mailcow-overview-card">
      <Head failed={partFailed || !!overview.error} onRetry={retry} />
      <div aria-live="polite" className="mt-3 text-sm">
        {overview.isPending && (
          <p className="flex items-center gap-2 text-slate-300">
            <Loader2 size={16} className="animate-spin motion-reduce:animate-none" aria-hidden /> Counting
          </p>
        )}
        {overview.error && (
          <p className="break-words text-red-300" role="alert">{mailErrorText(overview.error, 'Could not load the MailCow overview')}</p>
        )}
        {overview.data && !overview.data.configured && (
          <p className="text-slate-300">Connect MailCow first, then this shows its numbers.</p>
        )}
        {overview.data?.configured && (
          <dl className="mt-2 grid gap-4 sm:grid-cols-2">
            <Part name="Mailboxes" part={overview.data.parts.mailboxes} />
            <Part name="Domains" part={overview.data.parts.domains} />
            <Part name="Mail queue" part={overview.data.parts.queue} />
            <Part name="Quarantine" part={overview.data.parts.quarantine} />
            <Part name="Services" part={overview.data.parts.services} />
            <Part name="Disk" part={overview.data.parts.disk} />
            <Part name="Version" part={overview.data.parts.version} />
          </dl>
        )}
      </div>
      <MailcowLogsSection configured={overview.data?.configured === true} />
    </section>
  );
}
