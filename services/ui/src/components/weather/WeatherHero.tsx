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
      className={`glass-panel @container relative h-full overflow-hidden rounded-[28px] ${
        desktop ? 'min-h-[340px] max-w-[720px]' : 'min-h-[280px]'
      }`}
      data-testid="weather-hero"
      aria-label="Current conditions"
    >
      <WeatherScene forecast={data} now={nowTs} />
      {/* Soft scrims top and bottom keep the reading crisp over a bright sky. */}
      <div
        className="absolute inset-x-0 top-0 h-24 bg-gradient-to-b from-black/30 to-transparent"
        aria-hidden="true"
      />
      <div
        className="absolute inset-x-0 bottom-0 h-1/2 bg-gradient-to-t from-black/50 via-black/10 to-transparent"
        aria-hidden="true"
      />
      <div className="relative z-10 flex h-full min-h-[280px] flex-col justify-between gap-6 p-5 sm:p-6">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-[0.16em] on-scene-subtle">
              <MapPin size={12} className="shrink-0 on-scene-accent" aria-hidden="true" />
              {data.personal ? 'My place' : 'Household'}
            </p>
            <h1 className="mt-0.5 truncate text-lg font-semibold on-scene sm:text-xl">{place}</h1>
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
            <p className="flex items-start gap-1 on-scene">
              <span className="text-7xl font-black leading-[0.82] tracking-[-0.04em] tabular-nums @[340px]:text-8xl">
                {round(current.temp)}
              </span>
              <span className="mt-1.5 text-2xl font-semibold on-scene-muted @[340px]:mt-2 @[340px]:text-3xl">
                {units.temp}
              </span>
            </p>
            <p className="mt-2 text-lg font-semibold leading-tight on-scene @[380px]:text-2xl">{current.label}</p>
            <p className="mt-1 text-xs on-scene-muted sm:text-sm">
              Feels like {round(current.feels_like)}
              {units.temp}
            </p>
            {today && (
              <p className="mt-1 text-xs font-medium on-scene-muted sm:text-sm">
                High {round(today.high)}° | Low {round(today.low)}°
              </p>
            )}
          </div>
          <WeatherGlyph
            icon={current.icon}
            isDay={isDay}
            size={80}
            label={current.label}
            moonPhase={moonPhase}
          />
        </div>

        <p className="flex items-center gap-1.5 text-[11px] on-scene-subtle">
          <span className="h-1.5 w-1.5 rounded-full bg-emerald-300/90" aria-hidden="true" />
          Updated {formatAge(data.fetched_at)}
        </p>
      </div>
    </section>
  );
}
