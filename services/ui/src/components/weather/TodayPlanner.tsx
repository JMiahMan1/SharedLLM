import { Link } from 'react-router-dom';
import { Sunrise, Sunset, Umbrella } from 'lucide-react';
import {
  formatClock,
  planningHints,
  round,
  type WeatherHour,
  type WeatherResponse,
} from '../../lib/weather';
import { WeatherGlyph } from '../widgets/WeatherGlyph';
import { buildStripItems, hintIcon, moonForForecast } from './format';

/**
 * Today's plan: the plain-language hints (rain window, best outdoor window,
 * UV, freeze, jacket) and the next 24 hours with sunrise and sunset in place.
 * Tapping an hour opens its detail sheet.
 */
export default function TodayPlanner({
  data,
  nowTs,
  use24h,
  isAdmin,
  hasAlerts,
  onSelectHour,
}: {
  data: WeatherResponse;
  nowTs: number;
  use24h: boolean;
  isAdmin: boolean;
  hasAlerts: boolean;
  onSelectHour: (hour: WeatherHour) => void;
}) {
  const offset = data.utc_offset_seconds || 0;
  const hints = planningHints(data, 0);
  const items = buildStripItems(data, nowTs);
  const moonPhase = moonForForecast(data);

  return (
    <section className="glass-panel space-y-3 rounded-3xl p-4" data-testid="weather-today-planner">
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <div className="flex items-center gap-2">
          <h2 className="text-xs font-black uppercase tracking-widest text-slate-400">Today&apos;s plan</h2>
          <span className="inline-flex items-center gap-1 text-[11px] text-slate-400">
            <Umbrella size={11} className="text-sky-300" aria-hidden="true" /> Precip chance
          </span>
        </div>
        {!hasAlerts && (
          <Link
            to={isAdmin ? '/admin' : '/settings'}
            className="inline-flex min-h-11 items-center text-xs font-medium text-sky-300 hover:underline"
          >
            Weather reminders
          </Link>
        )}
      </div>

      <ul className="flex flex-wrap gap-2" data-testid="weather-planning-hints">
        {hints.length > 0 ? (
          hints.map((hint) => {
            const Icon = hintIcon(hint);
            return (
              <li
                key={hint}
                className="inline-flex max-w-full items-center gap-1.5 rounded-full border border-white/10 bg-white/5 px-3 py-1.5 text-xs leading-snug text-slate-200"
              >
                <Icon size={13} className="shrink-0 text-sky-300" aria-hidden="true" />
                {hint}
              </li>
            );
          })
        ) : (
          <li className="text-xs text-slate-400">No planning hints for today.</li>
        )}
      </ul>

      <div
        className="flex touch-pan-x gap-2 overflow-x-auto pb-1 [mask-image:linear-gradient(to_right,#000_calc(100%-20px),transparent)] min-[1200px]:flex-wrap min-[1200px]:overflow-visible min-[1200px]:pb-0 min-[1200px]:[mask-image:none]"
        data-testid="weather-hourly-strip"
        role="group"
        aria-label="Next 24 hours"
      >
        {items.length === 0 && <p className="py-2 text-xs text-slate-400">No hour-by-hour forecast yet.</p>}
        {items.map((item, index) => {
          if (item.kind === 'sun') {
            const isRise = item.event === 'sunrise';
            return (
              <div
                key={`sun-${item.event}-${item.ts}`}
                data-testid={isRise ? 'hourly-sunrise-marker' : 'hourly-sunset-marker'}
                className="flex min-h-[84px] min-w-[64px] shrink-0 flex-col items-center justify-between rounded-xl border border-amber-400/20 bg-amber-500/10 px-2 py-2.5 text-center min-[1200px]:grow"
              >
                <span className="text-[11px] font-medium text-amber-200">
                  {formatClock(item.ts, offset, use24h)}
                </span>
                {isRise ? (
                  <Sunrise size={18} className="text-amber-300" aria-hidden="true" />
                ) : (
                  <Sunset size={18} className="text-orange-300" aria-hidden="true" />
                )}
                <span className="text-[11px] font-semibold text-amber-100">
                  {isRise ? 'Sunrise' : 'Sunset'}
                </span>
              </div>
            );
          }
          const hour = item.hour;
          const hourIsDay = hour.is_day == null ? true : Boolean(hour.is_day);
          const time = formatClock(hour.ts, offset, use24h);
          const isNow = index === 0;
          return (
            <button
              key={hour.ts}
              type="button"
              onClick={() => onSelectHour(hour)}
              aria-label={`${hour.label} at ${time}, ${round(hour.temp)} degrees`}
              aria-current={isNow ? 'time' : undefined}
              data-testid={`hour-${hour.ts}`}
              className={`relative flex min-h-[84px] min-w-[62px] shrink-0 flex-col items-center justify-between gap-1.5 rounded-xl border px-2 py-2.5 text-center transition-colors min-[1200px]:grow ${
                isNow
                  ? 'border-sky-400/40 bg-sky-400/10 ring-1 ring-inset ring-sky-400/20'
                  : 'border-white/5 bg-white/[0.03] hover:bg-white/10'
              }`}
            >
              <span className={`flex items-center gap-1 text-[11px] ${isNow ? 'font-semibold text-sky-200' : 'text-slate-400'}`}>
                {time}
                {isNow && <span className="h-1 w-1 rounded-full bg-sky-300" aria-hidden="true" />}
              </span>
              <WeatherGlyph icon={hour.icon} isDay={hourIsDay} size={18} moonPhase={moonPhase} />
              <span className="text-sm font-semibold text-white">{round(hour.temp)}°</span>
              {(hour.precip_prob ?? 0) > 0 ? (
                <span
                  className="inline-flex items-center justify-center gap-0.5 text-[10px] text-sky-300"
                  title="Chance of precipitation"
                >
                  <Umbrella size={10} className="shrink-0" aria-hidden="true" />
                  {Math.round(hour.precip_prob!)}
                  <span className="sr-only">% chance of precipitation</span>
                </span>
              ) : (
                <span className="text-[10px]">{'\u00A0'}</span>
              )}
            </button>
          );
        })}
      </div>
    </section>
  );
}
