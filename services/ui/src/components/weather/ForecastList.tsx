import { useState } from 'react';
import { ChevronRight, Umbrella } from 'lucide-react';
import { dayLabel, round, type WeatherDay, type WeatherResponse } from '../../lib/weather';
import { WeatherGlyph } from '../widgets/WeatherGlyph';
import { dayFullLabel, moonForDay } from './format';

/**
 * The 10-day list (7 shown first, 10 when there are that many): weekday,
 * condition, chance of precipitation and a shared low-to-high range bar. The
 * whole row opens the day's detail sheet.
 */
export default function ForecastList({
  data,
  onSelectDay,
}: {
  data: WeatherResponse;
  onSelectDay: (day: WeatherDay, index: number) => void;
}) {
  const [showAll, setShowAll] = useState(false);
  const days = data.daily;
  const visible = days.slice(0, showAll ? 10 : 7);
  const lows = days.map((d) => d.low).filter((v): v is number => v != null);
  const highs = days.map((d) => d.high).filter((v): v is number => v != null);
  const weekMin = lows.length ? Math.min(...lows) : 0;
  const weekMax = highs.length ? Math.max(...highs) : 100;
  const span = Math.max(1, weekMax - weekMin);
  const currentTemp = data.current.temp;
  const heading = days.length >= 10 ? '10-day forecast' : days.length > 0 ? `${days.length}-day forecast` : 'Daily forecast';

  return (
    <section className="glass-panel space-y-2 rounded-3xl p-4" data-testid="weather-daily-list">
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <div className="flex items-center gap-2">
          <h2 className="text-xs font-black uppercase tracking-widest text-slate-400">{heading}</h2>
          <span className="inline-flex items-center gap-1 text-[11px] text-slate-400">
            <Umbrella size={11} className="text-sky-300" aria-hidden="true" /> Precip chance
          </span>
        </div>
        {days.length > 7 && (
          <button
            type="button"
            data-testid="toggle-days"
            onClick={() => setShowAll((v) => !v)}
            className="ml-auto inline-flex min-h-11 items-center rounded-full border border-white/10 px-3 text-xs font-semibold text-sky-300 hover:bg-white/5"
          >
            {showAll ? 'Show 7 days' : `Show ${Math.min(10, days.length)} days`}
          </button>
        )}
      </div>

      {visible.length === 0 ? (
        <p className="py-3 text-sm text-slate-400">No daily forecast yet.</p>
      ) : (
        <ul className="divide-y divide-white/5">
          {visible.map((day, index) => {
            const low = day.low ?? weekMin;
            const high = day.high ?? weekMax;
            const leftPct = ((low - weekMin) / span) * 100;
            const widthPct = Math.max(8, ((high - low) / span) * 100);
            const showDot = index === 0 && currentTemp != null && Number.isFinite(currentTemp);
            const dotPct = showDot ? Math.max(0, Math.min(100, ((currentTemp - weekMin) / span) * 100)) : 0;
            return (
              <li key={day.date} className="py-0.5">
                <button
                  type="button"
                  onClick={() => onSelectDay(day, index)}
                  aria-haspopup="dialog"
                  aria-label={`${dayFullLabel(day.date)}, ${day.label}, high ${round(day.high)}, low ${round(day.low)}${
                    (day.precip_prob ?? 0) > 0 ? `, ${Math.round(day.precip_prob!)} percent chance of precipitation` : ''
                  }`}
                  data-testid={`day-row-${day.date}`}
                  className={`flex min-h-[56px] w-full items-center gap-1.5 rounded-xl px-1.5 py-1.5 text-left transition-colors hover:bg-white/5 ${
                    index === 0 ? 'bg-sky-400/[0.07] ring-1 ring-inset ring-sky-400/10' : ''
                  }`}
                >
                  <span
                    className={`w-10 shrink-0 text-sm font-semibold ${index === 0 ? 'text-sky-300' : 'text-white'}`}
                  >
                    {dayLabel(day.date, index)}
                  </span>
                  <WeatherGlyph icon={day.icon} size={20} moonPhase={moonForDay(day)} />
                  <span
                    className="inline-flex w-8 shrink-0 items-center justify-end gap-0.5 text-xs text-sky-300 tabular-nums"
                    title="Chance of precipitation"
                  >
                    {(day.precip_prob ?? 0) > 0 ? (
                      <>
                        <Umbrella size={11} className="shrink-0" aria-hidden="true" />
                        {Math.round(day.precip_prob!)}
                        <span className="sr-only">% chance of precipitation</span>
                      </>
                    ) : null}
                  </span>
                  <span className="w-7 shrink-0 text-right text-xs text-slate-400 tabular-nums">{round(day.low)}°</span>
                  <div className="relative h-2 min-w-[32px] flex-1 overflow-hidden rounded-full bg-white/[0.08] ring-1 ring-inset ring-white/5">
                    <div
                      className="absolute inset-y-0 rounded-full bg-gradient-to-r from-sky-400 via-amber-300 to-rose-400 shadow-[0_0_10px_rgba(56,189,248,0.35)]"
                      data-testid={`day-range-${day.date}`}
                      style={{ left: `${leftPct}%`, width: `${Math.min(100 - leftPct, widthPct)}%` }}
                    />
                    {showDot && (
                      <span
                        className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-slate-900 bg-white shadow"
                        style={{ left: `${dotPct}%` }}
                        aria-hidden="true"
                      />
                    )}
                  </div>
                  <span className="w-7 shrink-0 text-right text-sm font-semibold text-white tabular-nums">
                    {round(day.high)}°
                  </span>
                  <ChevronRight size={14} className="shrink-0 text-slate-500" aria-hidden="true" />
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
