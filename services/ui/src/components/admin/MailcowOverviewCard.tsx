import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { Activity, Loader2 } from 'lucide-react';
import {
  getMailcowHistory,
  getMailcowOverview,
  mailErrorText,
  type MailcowHistoryPoint,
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

const shortDate = (iso: string | undefined, periodDays: number): string => {
  if (!iso) return '?';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '?';
  if (periodDays === 1) {
    return date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
  }
  return date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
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

type Period = 'day' | 'week' | '90day';

const PERIODS: Array<{ value: Period; label: string; days: number }> = [
  { value: 'day', label: 'Day', days: 1 },
  { value: 'week', label: 'Week', days: 7 },
  { value: '90day', label: '90 days', days: 90 },
];

//: At most this many bars per chart on screen. Newest always included.
const MAX_DISPLAY_POINTS = 48;

/** Thin a series down to at most ``MAX_DISPLAY_POINTS`` for display.
    The newest point is always kept. Intermediate points are averaged
    per time bucket so the trend stays visible on small screens. */
function thinForDisplay(points: MailcowHistoryPoint[], maxPoints: number): MailcowHistoryPoint[] {
  if (points.length <= maxPoints) return points;
  // Always keep the newest.
  const newest = points[points.length - 1];
  const older = points.slice(0, -1);
  const bucketCount = maxPoints - 1;
  const bucketSize = Math.max(1, Math.ceil(older.length / bucketCount));
  const thinned: MailcowHistoryPoint[] = [];
  for (let i = 0; i < older.length; i += bucketSize) {
    const bucket = older.slice(i, i + bucketSize);
    const avg = (key: keyof MailcowHistoryPoint) => {
      const vals = bucket.map((p) => p[key]).filter((v): v is number => typeof v === 'number');
      if (vals.length === 0) return undefined;
      return vals.reduce((a, b) => a + b, 0) / vals.length;
    };
    thinned.push({
      at: bucket[bucket.length - 1].at,
      mailboxes_used: avg('mailboxes_used'),
      mailboxes_total: avg('mailboxes_total'),
      mailboxes_active: avg('mailboxes_active'),
      queue_waiting: avg('queue_waiting'),
      quarantine_held: avg('quarantine_held'),
      disk_used_percent: avg('disk_used_percent'),
      disk_used: avg('disk_used'),
      disk_total: avg('disk_total'),
    });
  }
  thinned.push(newest);
  return thinned;
}

/** One mini history bar chart for a single MailCow metric.
    Missing values (None) are drawn as gaps -- not as zero. */
function HistoryChart({
  points,
  label,
  valueOf,
  format,
  periodDays,
}: {
  points: MailcowHistoryPoint[];
  label: string;
  valueOf: (p: MailcowHistoryPoint) => number | undefined | null;
  format: (v: number | undefined | null) => string;
  periodDays: number;
}) {
  const display = thinForDisplay(points, MAX_DISPLAY_POINTS);
  if (display.length < 2) return null;

  const numeric = display.map((p) => valueOf(p)).filter((v): v is number => typeof v === 'number');
  const max = numeric.length > 0 ? Math.max(1, ...numeric) : 1;
  const min = numeric.length > 0 ? Math.min(...numeric) : 0;
  const latest = valueOf(display[display.length - 1]);
  const first = display[0];
  const last = display[display.length - 1];

  return (
    <figure
      className="mt-2 min-w-0"
      aria-label={`${label} history over ${periodDays} day${periodDays === 1 ? '' : 's'}. Lowest ${format(min)}, highest ${format(max)}, latest ${format(latest)}.`}
      data-testid={`mailcow-history-${label.toLowerCase().replace(/\s+/g, '-')}`}
    >
      <h4 className="text-sm font-semibold text-white mb-1">{label}</h4>
      <div className="flex items-end gap-[2px] h-20 sm:h-24" role="group">
        {display.map((p, i) => {
          const v = valueOf(p);
          const isGap = v === undefined || v === null;
          const pct = isGap ? 0 : Math.max(2, Math.round((v / max) * 100));
          return (
            <div
              key={i}
              data-testid={`mailcow-bar-${label}-${i}`}
              className="flex-1 min-w-[3px] flex flex-col justify-end h-full"
              title={isGap ? 'No data' : format(v)}
            >
              {isGap ? (
                <div className="w-full bg-white/5 h-[2px] rounded-sm" />
              ) : (
                <div
                  className="w-full rounded-sm bg-gradient-to-t from-sky-400/70 to-sky-300"
                  style={{ height: `${pct}%` }}
                />
              )}
            </div>
          );
        })}
      </div>
      <figcaption className="flex items-center justify-between mt-1 text-xs text-slate-400 min-w-0">
        <span>{shortDate(first.at, periodDays)}</span>
        <span>{shortDate(last.at, periodDays)}</span>
      </figcaption>
    </figure>
  );
}

/** The history section: shows a chart per metric, or "no history yet" when empty. */
function HistorySection({
  points,
  periodDays,
}: {
  points: MailcowHistoryPoint[];
  periodDays: number;
}) {
  if (points.length === 0) {
    return (
      <div className="mt-3 rounded-xl border border-white/10 bg-white/5 p-3 text-sm min-w-0">
        <p className="text-slate-300">No MailCow history yet. History is collected once an hour.</p>
      </div>
    );
  }
  return (
    <section className="mt-3 rounded-xl border border-white/10 bg-white/5 p-3 min-w-0" aria-label="MailCow history charts">
      <h3 className="text-sm font-semibold text-white mb-2">History</h3>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 min-w-0">
        <HistoryChart
          points={points}
          label="Mailboxes used"
          valueOf={(p) => p.mailboxes_used}
          format={(v) => (v === undefined || v === null ? '?' : size(v))}
          periodDays={periodDays}
        />
        <HistoryChart
          points={points}
          label="Queue waiting"
          valueOf={(p) => p.queue_waiting}
          format={(v) => (v === undefined || v === null ? '?' : String(v))}
          periodDays={periodDays}
        />
        <HistoryChart
          points={points}
          label="Quarantine held"
          valueOf={(p) => p.quarantine_held}
          format={(v) => (v === undefined || v === null ? '?' : String(v))}
          periodDays={periodDays}
        />
        <HistoryChart
          points={points}
          label="Disk usage %"
          valueOf={(p) => p.disk_used_percent}
          format={(v) => (v === undefined || v === null ? '?' : `${v}%`)}
          periodDays={periodDays}
        />
      </div>
    </section>
  );
}

/** Period selector: Day / Week / 90 days. */
function PeriodSelector({
  period,
  onChange,
}: {
  period: Period;
  onChange: (p: Period) => void;
}) {
  return (
    <div className="flex items-center gap-2 min-w-0">
      <label className="text-xs text-slate-400 shrink-0">History</label>
      <div className="flex border border-white/10 rounded-lg bg-white/5" role="group" aria-label="History period">
        {PERIODS.map((p) => (
          <button
            key={p.value}
            type="button"
            role="radio"
            aria-checked={period === p.value}
            onClick={() => onChange(p.value)}
            data-testid={`period-${p.value}`}
            className={`px-3 py-1.5 min-h-11 text-xs font-medium shrink-0 ${
              period === p.value
                ? 'bg-white/20 text-white'
                : 'text-slate-300 hover:bg-white/10'
            }`}
          >
            {p.label}
          </button>
        ))}
      </div>
    </div>
  );
}

/** Admin: the numbers from the household's connected MailCow, one failing part never hides the rest. */
export default function MailcowOverviewCard() {
  const qc = useQueryClient();
  const [period, setPeriod] = useState<Period>('90day');
  const overview = useQuery({ queryKey: KEY, queryFn: getMailcowOverview, retry: false });
  const history = useQuery({
    queryKey: [...KEY, 'history', period],
    queryFn: () => getMailcowHistory(period),
    retry: false,
  });
  const retry = () => void qc.invalidateQueries({ queryKey: KEY });
  const partFailed = !!overview.data?.configured
    && Object.values(overview.data.parts).some((part) => part && !part.ok);

  const periodInfo = PERIODS.find((p) => p.value === period)!;

  return (
    <section className="glass-panel rounded-2xl border border-white/10 p-4 sm:p-5" aria-label="MailCow overview" data-testid="mailcow-overview-card">
      <Head failed={partFailed || !!overview.error} onRetry={retry} />
      <div aria-live="polite" className="mt-3 text-sm">
        {(overview.isPending || history.isPending) && (
          <p className="flex items-center gap-2 text-slate-300">
            <Loader2 size={16} className="animate-spin motion-reduce:animate-none" aria-hidden /> Loading
          </p>
        )}
        {overview.error && (
          <p className="break-words text-red-300" role="alert">{mailErrorText(overview.error, 'Could not load the MailCow overview')}</p>
        )}
        {overview.data && !overview.data.configured && (
          <p className="text-slate-300">Connect MailCow first, then this shows its numbers and history.</p>
        )}
        {overview.data?.configured && (
          <>
            <dl className="mt-2 grid gap-4 sm:grid-cols-2">
              <Part name="Mailboxes" part={overview.data.parts.mailboxes} />
              <Part name="Domains" part={overview.data.parts.domains} />
              <Part name="Mail queue" part={overview.data.parts.queue} />
              <Part name="Quarantine" part={overview.data.parts.quarantine} />
              <Part name="Services" part={overview.data.parts.services} />
              <Part name="Disk" part={overview.data.parts.disk} />
              <Part name="Version" part={overview.data.parts.version} />
            </dl>
            <div className="mt-3 flex items-start justify-between gap-3 min-w-0">
              <PeriodSelector period={period} onChange={setPeriod} />
            </div>
            <HistorySection points={history.data?.points ?? []} periodDays={periodInfo.days} />
          </>
        )}
      </div>
      <MailcowLogsSection configured={overview.data?.configured === true} />
    </section>
  );
}
