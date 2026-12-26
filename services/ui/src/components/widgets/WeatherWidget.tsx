import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { AlertTriangle, CloudOff, CloudSun, Droplets, Sun, Umbrella, Wind, Zap } from 'lucide-react';
import type { IWidgetProps } from '../../types/widget';
import { useWeather } from '../../hooks/useWeather';
import { api } from '../../services/api';
import { useAuth } from '../../context/AuthContext';
import { useIntegrations } from '../../hooks/useIntegrations';
import {
  dayLabel, hourLabel, planningHints, round,
  type MoonPhase, type WeatherHeadsUp,
} from '../../lib/weather';
import { WeatherGlyph } from './WeatherGlyph';
import { WeatherScene } from '../weather/WeatherScene';

/**
 * Weather on the dashboard (docs/WEATHER.md).
 *
 * One `/api/weather` call: the household's Open-Meteo forecast plus the
 * caller's own "heads up" (the weather reminders that name them). The same
 * query key feeds the Climate widget's outdoor reading, so the two never
 * disagree and the dashboard pays for one request.
 *
 * Sizing follows the grid's ~280px column and 200px rows: `small` is the
 * current reading and today's range, `medium` adds the heads-up and the next
 * twelve hours, `wide` adds the week, and `tall` adds, for admins, how the
 * weather is driving the household's energy use.
 */

function HeadsUp({ items }: { items: WeatherHeadsUp[] }) {
  if (!items.length) return null;
  return (
    <ul className="space-y-1.5" data-testid="weather-heads-up">
      {items.map((item) => (
        <li key={item.id} className="flex gap-2 rounded-xl border border-amber-400/20 bg-amber-500/10 px-2.5 py-1.5">
          <AlertTriangle size={14} className="mt-0.5 shrink-0 text-amber-300" aria-hidden="true" />
          <div className="min-w-0">
            <p className="text-xs font-semibold text-amber-100 [overflow-wrap:anywhere]">{item.title}</p>
            <p className="text-xs text-amber-100/80 [overflow-wrap:anywhere]">{item.body}</p>
          </div>
        </li>
      ))}
    </ul>
  );
}

function EnergyLine() {
  const { data } = useQuery({
    queryKey: ['weather', 'energy'],
    queryFn: () => api.getWeatherEnergy(14),
    staleTime: 30 * 60 * 1000,
    retry: 1,
  });
  if (!data) return null;
  const next = data.projection.slice(1, 4).filter((d) => d.kwh != null);
  if (!data.insights.length && !next.length) {
    return (
      <p className="text-xs text-slate-500">
        Weather and energy are being recorded; a summary appears after the first full day.
      </p>
    );
  }
  return (
    <div className="space-y-1" data-testid="weather-energy">
      <p className="flex items-center gap-1.5 text-xs font-black uppercase tracking-widest text-slate-500">
        <Zap size={11} aria-hidden="true" /> Weather and energy
      </p>
      {data.insights.map((line) => (
        <p key={line} className="text-xs text-slate-300">{line}</p>
      ))}
      {next.length > 0 && (
        <p className="text-xs text-slate-400">
          Expected:{' '}
          {next.map((d, i) => `${dayLabel(d.date, i + 1)} ~${round(d.kwh)} kWh`).join(' | ')}
        </p>
      )}
    </div>
  );
}

export default function WeatherWidget({ settingsButton, userSettings }: IWidgetProps) {
  const size = userSettings.size;
  const isAdmin = useAuth().role === 'admin';
  // Energy use is read from the home hub's meters: with no hub there is none to show.
  const { anyHub } = useIntegrations();
  const { data, isLoading, error } = useWeather();

  const header = (
    <div className="flex shrink-0 items-center justify-between gap-2">
      <div className="flex min-w-0 items-center gap-2">
        <Sun size={16} className="shrink-0 text-sky-300" aria-hidden="true" />
        <h3 className="truncate text-sm font-bold text-white">
          Weather{data?.location?.name && data.location.name !== 'Home' ? ` | ${data.location.name}` : ''}
        </h3>
      </div>
      {settingsButton}
    </div>
  );

  if (isLoading) {
    return (
      <div className="glass-panel flex h-full flex-col rounded-2xl p-4">
        {header}
        <div className="flex flex-1 flex-col items-center justify-center gap-2 text-center" aria-busy="true">
          <CloudSun size={28} className="animate-pulse text-slate-600" aria-hidden="true" />
          <p className="text-xs text-slate-500">Reading the forecast...</p>
        </div>
      </div>
    );
  }

  if (error || !data) {
    const msg = error instanceof Error ? error.message : '';
    const noPlace = /home location/i.test(msg) || /\b404\b/.test(msg);
    return (
      <div className="glass-panel flex h-full flex-col rounded-2xl p-4">
        {header}
        {/* A calm, centred empty state: the card keeps its place on the board
            and reads as "nothing to show", not as something broken. */}
        <div className="flex flex-1 flex-col items-center justify-center gap-2 px-2 text-center">
          <CloudOff size={28} className="text-slate-600" aria-hidden="true" />
          <p className="max-w-[16rem] text-xs text-slate-400" role="status">
            {noPlace
              ? anyHub
                ? 'No home location for the forecast yet. An admin sets Home on Devices > Rooms & places.'
                : 'No home location for the forecast yet. An admin can set one in Admin > Weather reminders.'
              : 'The forecast is unavailable right now. It will try again shortly.'}
          </p>
        </div>
      </div>
    );
  }

  const { current, units } = data;
  const today = data.daily[0];
  const roomy = size !== 'small';
  const showWeek = size === 'wide' || size === 'tall';
  const heads = data.heads_up ?? [];
  const hours = data.hourly.slice(0, 12);
  const weekDays = data.daily.slice(0, 5);
  const hints = planningHints(data, 0);
  const hintDisplay = roomy && hints.length > 0 ? (
    <p className="text-xs text-sky-200/90 [overflow-wrap:anywhere]" data-testid="weather-widget-hint">{hints[0]}</p>
  ) : null;

  const isDay = Boolean(current.is_day);
  const moonPhase: MoonPhase | undefined = today?.moon_phase
    ? {
        phase: today.moon_phase,
        illumination: today.moon_illumination ?? 50,
        age_days: today.moon_age_days ?? 0,
      }
    : current.moon_phase
      ? {
          phase: current.moon_phase,
          illumination: current.moon_illumination ?? 50,
          age_days: current.moon_age_days ?? 0,
        }
      : undefined;

  return (
    <div className="glass-panel relative flex h-full flex-col gap-3 overflow-hidden rounded-2xl p-4" data-testid="weather-widget">
      <WeatherScene forecast={data} compact />
      <div className="pointer-events-none absolute inset-0 bg-gradient-to-b from-slate-950/15 via-slate-950/55 to-slate-950/85" aria-hidden="true" />
      <div className="relative z-10 flex h-full min-h-0 flex-col gap-3">
        {header}

      <Link
        to="/weather"
        aria-label="Open full weather forecast"
        className="flex min-h-[44px] shrink-0 items-center gap-3 rounded-xl transition-colors hover:bg-white/5"
        data-testid="weather-widget-link"
      >
        <WeatherGlyph
          icon={current.icon}
          isDay={isDay}
          size={roomy ? 40 : 32}
          label={current.label}
          moonPhase={moonPhase}
        />
        <div className="min-w-0">
          <p className="text-3xl font-bold leading-none text-white" data-testid="weather-now">
            {round(current.temp)}{units.temp}
          </p>
          <p className="mt-1 text-xs text-slate-300 [overflow-wrap:anywhere]">
            {current.label}
            {today ? ` | H ${round(today.high)}° L ${round(today.low)}°` : ''}
          </p>
        </div>
        {roomy && (
          <div className="ml-auto shrink-0 space-y-0.5 text-right text-xs text-slate-400">
            <p>Feels {round(current.feels_like)}°</p>
            <p className="flex items-center justify-end gap-1">
              <Wind size={11} aria-hidden="true" />
              <span><span className="sr-only">Wind </span>{round(current.wind)} {units.wind}</span>
            </p>
            <p className="flex items-center justify-end gap-1" title="Humidity">
              <Droplets size={11} aria-hidden="true" />
              <span>Humidity {round(current.humidity)}%</span>
            </p>
          </div>
        )}
      </Link>

      {hintDisplay}

      {roomy && (
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto">
          <HeadsUp items={heads} />

          {hours.length > 0 && (
            <ol className="flex touch-pan-x gap-3 overflow-x-auto pb-1" aria-label="Next 12 hours">
              {hours.map((h) => {
                const hDay = h.is_day == null ? true : Boolean(h.is_day);
                return (
                  <li key={h.ts} className="relative flex w-11 shrink-0 flex-col items-center gap-1 text-center">
                    <span className="text-xs text-slate-500">{hourLabel(h.ts, data.utc_offset_seconds)}</span>
                    <WeatherGlyph icon={h.icon} isDay={hDay} label={h.label} moonPhase={moonPhase} />
                    <span className="text-xs font-semibold text-white">{round(h.temp)}°</span>
                    <span
                      className={`inline-flex items-center justify-center gap-0.5 text-xs ${(h.precip_prob ?? 0) >= 50 ? 'text-sky-300' : 'text-slate-500'}`}
                      title="Chance of precipitation"
                    >
                      <Umbrella size={9} className="shrink-0" aria-hidden="true" />
                      {round(h.precip_prob)}%
                      <span className="sr-only"> chance of precipitation</span>
                    </span>
                  </li>
                );
              })}
            </ol>
          )}

          {showWeek && (
            <ul className="space-y-1" aria-label="This week">
              {weekDays.map((d, i) => {
                return (
                  <li key={d.date} className="relative flex items-center gap-2 text-xs">
                    <span className="w-10 shrink-0 text-slate-400">{dayLabel(d.date, i)}</span>
                    <WeatherGlyph icon={d.icon} size={14} label={d.label} />
                    {(d.precip_prob ?? 0) >= 20 ? (
                      <span
                        className="inline-flex w-12 shrink-0 items-center justify-end gap-0.5 text-sky-300"
                        title="Chance of precipitation"
                      >
                        <Umbrella size={11} className="shrink-0" aria-hidden="true" />
                        {round(d.precip_prob)}%
                        <span className="sr-only"> chance of precipitation</span>
                      </span>
                    ) : (
                      <span className="w-12 shrink-0" />
                    )}
                    <span className="ml-auto text-slate-400">{round(d.low)}°</span>
                    <span className="w-8 text-right font-semibold text-white">{round(d.high)}°</span>
                  </li>
                );
              })}
            </ul>
          )}

          {size === 'tall' && isAdmin && anyHub && <EnergyLine />}
        </div>
      )}

      {!roomy && heads.length > 0 && (
        <p className="text-xs text-amber-200 [overflow-wrap:anywhere]">{heads[0].title}</p>
      )}

      {data.stale && (
        <p className="shrink-0 text-xs text-slate-500">Showing the last forecast; Open-Meteo is not answering.</p>
      )}
      </div>
    </div>
  );
}
