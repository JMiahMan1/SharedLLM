import { useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Loader2, RefreshCw } from 'lucide-react';
import { getMailcowLogs, mailErrorText, type MailcowLogKind, type MailcowLogLine } from '../../lib/mail';
import { HEADER_ACTION } from '../ui/PageHeader';
import { INPUT, LABEL } from '../mail/styles';

const KEY = ['mail', 'mailcow-logs'];

const PARTS: Array<{ value: MailcowLogKind; label: string }> = [
  { value: 'postfix', label: 'Mail delivery' },
  { value: 'dovecot', label: 'Mail boxes' },
  { value: 'rspamd-history', label: 'Spam filter' },
  { value: 'netfilter', label: 'Sign-in blocks' },
];

const LEVELS = ['all', 'error', 'warning', 'notice', 'info', 'debug'] as const;
type Level = (typeof LEVELS)[number];

const levelLabel = (level: Level): string => {
  switch (level) {
    case 'all': return 'All levels';
    case 'error': return 'Errors';
    case 'warning': return 'Warnings';
    case 'notice': return 'Notices';
    case 'info': return 'Info';
    case 'debug': return 'Debug';
  }
};

const levelName = (level: string): string => ({ error: 'Error', warning: 'Warning', notice: 'Notice', debug: 'Debug' })[level] ?? 'Info';

const levelTone = (level: string): string => {
  switch (level) {
    case 'error': return 'text-red-200 bg-red-400/10 border-red-400/30';
    case 'warning': return 'text-amber-200 bg-amber-400/10 border-amber-400/30';
    case 'notice': return 'text-sky-200 bg-sky-400/10 border-sky-400/30';
    case 'debug': return 'text-slate-300 bg-white/5 border-white/10';
    default: return 'text-emerald-200 bg-emerald-400/10 border-emerald-400/30';
  }
};

/** In the reader's own time zone; what is not a time stays as MailCow wrote it. */
const localTime = (time: string): string => {
  const at = new Date(time);
  return Number.isNaN(at.getTime()) ? time : at.toLocaleString();
};

function LineCard({ line }: { line: MailcowLogLine }) {
  const level = line.level || 'info';
  return (
    <li className="min-w-0 overflow-hidden rounded-xl border border-white/10 bg-white/5 p-3" data-testid="mailcow-log-line">
      <div className="flex flex-wrap items-start gap-x-3 gap-y-1">
        <p className="min-w-0 text-xs text-slate-400 break-words">
          <time>{line.time ? localTime(line.time) : 'No time'}</time>
        </p>
        <span className={`inline-flex min-h-6 items-center rounded-full border px-2 py-0.5 text-xs font-medium ${levelTone(level)}`}>
          {levelName(level)}
        </span>
      </div>
      <p className="mt-2 whitespace-normal break-words [overflow-wrap:anywhere] text-sm leading-6 text-slate-100">{line.text || 'No details for this line.'}</p>
    </li>
  );
}

/** Admin-only MailCow logs: pick a part, filter, and read the newest safe lines. */
export default function MailcowLogsSection({ configured }: { configured: boolean }) {
  const qc = useQueryClient();
  const [kind, setKind] = useState<MailcowLogKind>('postfix');
  const [level, setLevel] = useState<Level>('all');
  const [words, setWords] = useState('');
  const query = useQuery({
    queryKey: [...KEY, kind],
    queryFn: () => getMailcowLogs(kind, 200),
    retry: false,
    enabled: configured,
  });

  const lines = query.data?.lines ?? [];
  const filtered = useMemo(() => {
    const needle = words.trim().toLowerCase();
    return lines.filter((line) => {
      if (level !== 'all' && (line.level || 'info') !== level) return false;
      if (!needle) return true;
      const hay = `${localTime(line.time)} ${line.level} ${line.text}`.toLowerCase();
      return hay.includes(needle);
    });
  }, [lines, level, words]);

  const reload = () => void qc.invalidateQueries({ queryKey: [...KEY, kind] });
  const loadError = query.error ? mailErrorText(query.error, 'Could not load the logs') : (!query.data?.ok && query.data?.message ? query.data.message : '');
  const loadHint = !query.error && !query.data?.ok ? (query.data?.hint || '') : '';

  return (
    <section className="mt-6 border-t border-white/10 pt-4" aria-label="MailCow logs" data-testid="mailcow-logs-section">
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1 basis-48">
          <h4 className="text-base font-semibold text-white">Logs</h4>
          <p className="mt-1 break-words text-sm text-slate-300">
            The newest lines from MailCow. Addresses are shortened and message content is never shown.
          </p>
        </div>
        <button type="button" className={HEADER_ACTION} onClick={reload} aria-label="Load logs again">
          <RefreshCw size={16} aria-hidden />
          <span>Load again</span>
        </button>
      </div>

      <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        <label className={LABEL}>
          <span>Part</span>
          <select
            className={INPUT}
            value={kind}
            onChange={(e) => setKind(e.target.value as MailcowLogKind)}
            aria-label="Log part"
            data-testid="mailcow-logs-kind"
          >
            {PARTS.map((part) => (
              <option key={part.value} value={part.value} className="bg-slate-950">{part.label}</option>
            ))}
          </select>
        </label>
        <label className={LABEL}>
          <span>Level</span>
          <select
            className={INPUT}
            value={level}
            onChange={(e) => setLevel(e.target.value as Level)}
            aria-label="Log level"
            data-testid="mailcow-logs-level"
          >
            {LEVELS.map((value) => (
              <option key={value} value={value} className="bg-slate-950">{levelLabel(value)}</option>
            ))}
          </select>
        </label>
        <label className={`${LABEL} sm:col-span-2 xl:col-span-1`}>
          <span>Words</span>
          <input
            className={INPUT}
            type="search"
            value={words}
            onChange={(e) => setWords(e.target.value)}
            placeholder="Filter by words"
            aria-label="Filter logs by words"
            data-testid="mailcow-logs-words"
            autoComplete="off"
            spellCheck={false}
          />
        </label>
      </div>

      <div aria-live="polite" className="mt-4 min-w-0">
        {!configured && (
          <p className="text-sm text-slate-300">Connect MailCow first, then its logs show up here.</p>
        )}
        {configured && query.isPending && (
          <p className="flex items-center gap-2 text-sm text-slate-300">
            <Loader2 size={16} className="animate-spin motion-reduce:animate-none" aria-hidden /> Loading logs
          </p>
        )}
        {configured && !query.isPending && loadError && (
          <div className="rounded-xl border border-red-400/30 bg-red-400/10 p-3 text-sm" role="alert">
            <p className="font-semibold text-red-200">Could not load these logs</p>
            <p className="mt-1 break-words text-slate-200">{loadError}</p>
            {loadHint && <p className="mt-1 break-words text-slate-300">{loadHint}</p>}
          </div>
        )}
        {configured && !query.isPending && !loadError && filtered.length === 0 && (
          <div className="rounded-xl border border-white/10 bg-white/5 p-4 text-sm text-slate-300" data-testid="mailcow-logs-empty">
            <p className="font-medium text-white">No log lines to show</p>
            <p className="mt-1 break-words">
              {lines.length === 0
                ? 'There are no lines for this part right now.'
                : 'Nothing matches this level or these words. Try another filter.'}
            </p>
          </div>
        )}
        {configured && !query.isPending && !loadError && filtered.length > 0 && (
          <ul className="grid min-w-0 gap-3" aria-label="Log lines">
            {filtered.map((line, index) => (
              <LineCard key={`${line.time}-${index}-${line.text.slice(0, 24)}`} line={line} />
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
