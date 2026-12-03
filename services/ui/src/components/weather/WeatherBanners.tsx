import { Link } from 'react-router-dom';
import { AlertTriangle, CloudOff, RefreshCw } from 'lucide-react';
import type { WeatherHeadsUp } from '../../lib/weather';
import { formatAge } from './format';

/** The cached-forecast notice, shown before anything else when Open-Meteo is away. */
export function WeatherStaleBanner({
  fetchedAt,
  isFetching,
  onRefresh,
}: {
  fetchedAt: number;
  isFetching: boolean;
  onRefresh: () => void;
}) {
  return (
    <div
      className="flex items-center justify-between gap-3 rounded-2xl border border-amber-400/30 bg-amber-500/10 px-4 py-2.5 text-xs text-amber-100"
      role="status"
      data-testid="weather-stale-banner"
    >
      <span className="flex min-w-0 items-center gap-2">
        <CloudOff size={15} className="shrink-0 text-amber-300" aria-hidden="true" />
        <span className="min-w-0">Showing cached forecast from {formatAge(fetchedAt)}.</span>
      </span>
      <button
        type="button"
        onClick={onRefresh}
        className="inline-flex min-h-11 shrink-0 items-center gap-1.5 rounded-lg px-2.5 font-medium text-amber-200 hover:bg-white/5"
      >
        <RefreshCw size={13} className={isFetching ? 'animate-spin' : ''} aria-hidden="true" />
        Refresh
      </button>
    </div>
  );
}

/** Weather reminders that concern this person, kept prominent under the hero. */
export function WeatherAlerts({
  items,
  isAdmin,
}: {
  items: WeatherHeadsUp[];
  isAdmin: boolean;
}) {
  if (items.length === 0) return null;
  return (
    <section
      className="space-y-2.5 rounded-2xl border border-amber-400/25 bg-amber-500/[0.08] p-3.5 shadow-[inset_3px_0_0_0_rgba(251,191,36,0.55)]"
      aria-label="Weather alerts"
      data-testid="weather-alerts-banner"
    >
      <div className="flex items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-amber-200">
          <span className="flex h-6 w-6 items-center justify-center rounded-lg bg-amber-400/15 ring-1 ring-inset ring-amber-400/25">
            <AlertTriangle size={13} aria-hidden="true" />
          </span>
          Weather alerts
        </h2>
        <Link
          to={isAdmin ? '/admin' : '/settings'}
          className="inline-flex min-h-11 items-center gap-1 text-xs font-medium text-amber-200 underline-offset-2 hover:underline"
        >
          Weather reminders
        </Link>
      </div>
      <ul className="space-y-2">
        {items.map((item) => (
          <li key={item.id} className="flex gap-2 text-xs leading-relaxed text-amber-100">
            <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-amber-300" aria-hidden="true" />
            <span>
              <span className="font-semibold">{item.title}:</span> {item.body}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
