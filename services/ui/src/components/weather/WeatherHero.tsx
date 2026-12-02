import { Link } from 'react-router-dom';
import { MapPin, RefreshCw, Settings } from 'lucide-react';
import { round, type WeatherResponse } from '../../lib/weather';
import { WeatherGlyph } from '../widgets/WeatherGlyph';
import { WeatherScene } from './WeatherScene';
import { formatAge, moonForForecast } from './format';

/**
 * The current reading over the animated sky: where, how warm, what it feels
 * like, today's range, and the two actions that belong to it.
 */
export default function WeatherHero({
  data,
  nowTs,
  isFetching,
  onRefresh,
  desktop = false,
}: {
  data: WeatherResponse;
  nowTs: number;
  isFetching: boolean;
  onRefresh: () => void;
  /** On desktop the hero does not stretch edge to edge; keep it readable. */
  desktop?: boolean;
}) {
  const { current, units, daily } = data;
  const today = daily[0];
  const isDay = Boolean(current.is_day);
  const moonPhase = moonForForecast(data);
  const place = data.location?.name || 'Home';

  return (
    <section
      className={`glass-panel relative overflow-hidden rounded-[28px] ${desktop ? 'min-h-[320px] max-w-[720px]' : 'min-h-[268px]'}`}
      data-testid="weather-hero"
      aria-label="Current conditions"
    >
      <WeatherScene forecast={data} now={nowTs} />
      <div className="relative z-10 flex min-h-[268px] flex-col justify-between gap-5 p-4 sm:p-6">
        <div className="flex items-start justify-between gap-3">
          <div className="flex min-w-0 items-center gap-1.5">
            <MapPin size={16} className="shrink-0 on-scene-accent" aria-hidden="true" />
            <h1 className="truncate text-base font-semibold on-scene sm:text-lg">{place}</h1>
            <span className="on-scene-card shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider on-scene-muted">
              {data.personal ? 'My place' : 'Household'}
            </span>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <button
              type="button"
              onClick={onRefresh}
              aria-label="Refresh forecast"
              className="on-scene-button inline-flex min-h-11 min-w-11 items-center justify-center rounded-xl"
            >
              <RefreshCw size={17} className={isFetching ? 'animate-spin' : ''} aria-hidden="true" />
            </button>
            <Link
              to="/settings"
              aria-label="Weather settings"
              className="on-scene-button inline-flex min-h-11 min-w-11 items-center justify-center rounded-xl"
            >
              <Settings size={17} aria-hidden="true" />
            </Link>
          </div>
        </div>

        <div className="flex items-end justify-between gap-3">
          <div className="min-w-0">
            <p className="flex items-baseline gap-1 on-scene">
              <span className="text-6xl font-black leading-none tracking-tight sm:text-7xl">
                {round(current.temp)}
              </span>
              <span className="text-2xl font-semibold on-scene-muted sm:text-3xl">{units.temp}</span>
            </p>
            <p className="mt-1.5 text-lg font-semibold on-scene sm:text-xl">{current.label}</p>
            <p className="mt-0.5 text-xs on-scene-muted">
              Feels like {round(current.feels_like)}
              {units.temp}
            </p>
            {today && (
              <p className="mt-0.5 text-xs on-scene-muted">
                High {round(today.high)}° | Low {round(today.low)}°
              </p>
            )}
          </div>
          <WeatherGlyph
            icon={current.icon}
            isDay={isDay}
            size={76}
            label={current.label}
            moonPhase={moonPhase}
          />
        </div>

        <p className="text-[11px] on-scene-subtle">Updated {formatAge(data.fetched_at)}</p>
      </div>
    </section>
  );
}
