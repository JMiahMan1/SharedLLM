import { useMemo, useState } from 'react';
import { CloudOff, RefreshCw, Sun } from 'lucide-react';
import { useWeather } from '../hooks/useWeather';
import { useAuth } from '../context/AuthContext';
import { WeatherAlerts, WeatherStaleBanner } from '../components/weather/WeatherBanners';
import WeatherHero from '../components/weather/WeatherHero';
import TodayPlanner from '../components/weather/TodayPlanner';
import ForecastList from '../components/weather/ForecastList';
import DetailTiles from '../components/weather/DetailTiles';
import WeatherDetailSheet from '../components/weather/WeatherDetailSheet';
import WeatherEnergyLine from '../components/weather/WeatherEnergyLine';
import { prefers24Hour } from '../components/weather/format';
import type { DetailTarget } from '../components/weather/types';

/**
 * /weather: one scrollable page, phone first.
 *
 * Cached forecast notice, the reminders that concern this person, the current
 * reading over the animated scene, today's plan and next 24 hours, the 10-day
 * list, and the detail grid. Every reading taps through to a simple sheet for
 * now; full trend charts and the map are later phases of the redesign.
 */
export default function Weather() {
  const { data, isLoading, error, refetch, isFetching } = useWeather();
  const isAdmin = useAuth().role === 'admin';
  const [target, setTarget] = useState<DetailTarget | null>(null);
  const use24h = useMemo(() => prefers24Hour(), []);
  const [fallbackNowTs] = useState(() => Math.floor(Date.now() / 1000));

  if (isLoading) {
    return (
      <div className="mx-auto max-w-4xl space-y-4 p-3 sm:p-5" aria-busy="true">
        <div className="glass-panel flex min-h-[220px] flex-col items-center justify-center gap-2 rounded-3xl p-6 text-center">
          <Sun size={32} className="animate-pulse text-sky-300" aria-hidden="true" />
          <p className="text-sm text-slate-400">Loading forecast...</p>
        </div>
        <div className="glass-panel h-36 animate-pulse rounded-2xl" aria-hidden="true" />
        <div className="glass-panel h-48 animate-pulse rounded-2xl" aria-hidden="true" />
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="mx-auto max-w-4xl space-y-4 p-3 sm:p-5">
        <div className="glass-panel flex min-h-[220px] flex-col items-center justify-center gap-3 rounded-3xl p-6 text-center">
          <CloudOff size={32} className="text-slate-500" aria-hidden="true" />
          <p className="max-w-sm text-sm text-slate-300" role="status">
            The forecast is unavailable right now.
          </p>
          <button
            type="button"
            onClick={() => refetch()}
            className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-white/10 bg-white/5 px-4 text-sm font-medium text-white hover:bg-white/10"
          >
            <RefreshCw size={15} aria-hidden="true" /> Try again
          </button>
        </div>
      </div>
    );
  }

  const nowTs = data.current.ts ?? data.fetched_at ?? fallbackNowTs;
  const heads = data.heads_up ?? [];

  return (
    <div
      className="mx-auto w-full max-w-4xl space-y-4 overflow-x-hidden p-3 sm:p-5"
      data-testid="weather-page"
    >
      {data.stale && (
        <WeatherStaleBanner fetchedAt={data.fetched_at} isFetching={isFetching} onRefresh={() => refetch()} />
      )}

      <WeatherAlerts items={heads} isAdmin={isAdmin} />

      <WeatherHero data={data} nowTs={nowTs} isFetching={isFetching} onRefresh={() => refetch()} />

      <TodayPlanner
        data={data}
        nowTs={nowTs}
        use24h={use24h}
        isAdmin={isAdmin}
        hasAlerts={heads.length > 0}
        onSelectHour={(hour) => setTarget({ kind: 'hour', hour })}
      />

      <ForecastList
        data={data}
        onSelectDay={(day, index) => setTarget({ kind: 'day', day, index })}
      />

      <DetailTiles
        data={data}
        nowTs={nowTs}
        use24h={use24h}
        onOpen={(metric) => setTarget({ kind: 'metric', metric })}
      />

      {isAdmin && <WeatherEnergyLine />}

      <WeatherDetailSheet
        target={target}
        onClose={() => setTarget(null)}
        data={data}
        use24h={use24h}
      />
    </div>
  );
}
