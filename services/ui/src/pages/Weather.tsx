import { useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, CloudOff, RefreshCw, X } from 'lucide-react';
import { useWeather } from '../hooks/useWeather';
import { useAuth } from '../context/AuthContext';
import { useMediaQuery } from '../hooks/useMediaQuery';
import { WeatherAlerts, WeatherStaleBanner } from '../components/weather/WeatherBanners';
import WeatherHero from '../components/weather/WeatherHero';
import TodayPlanner from '../components/weather/TodayPlanner';
import ForecastList from '../components/weather/ForecastList';
import DetailTiles from '../components/weather/DetailTiles';
import WeatherDetailSheet from '../components/weather/WeatherDetailSheet';
import WeatherEnergyLine from '../components/weather/WeatherEnergyLine';
import { prefers24Hour } from '../components/weather/format';
import type { DetailTarget } from '../components/weather/types';
import { api } from '../services/api';
import { formatClock, type WeatherAlert } from '../lib/weather';

/**
 * Breakpoints are viewport widths, but the app shell's sidebar already takes
 * 272px of it, so they are set where the *content* is wide enough: two columns
 * from 1024px (about 712px of content), three from 1200px (about 864px), which
 * is also where the 24-hour strip is wide enough to wrap instead of scroll.
 */
const TABLET_QUERY = '(min-width: 1024px)';
const DESKTOP_QUERY = '(min-width: 1200px)';
const SIDE_PANEL_QUERY = '(min-width: 900px)';

/**
 * /weather: one scrollable page, phone first.
 *
 * Cached forecast notice, the reminders that concern this person, the current
 * reading over the animated scene, today's plan and next 24 hours, the 10-day
 * list, and the detail grid. Every reading taps through to a sheet; on tablet
 * landscape and desktop the sheet opens as a side panel instead of a bottom
 * sheet.
 */
export default function Weather() {
  const { data, isLoading, error, refetch, isFetching } = useWeather();
  const isAdmin = useAuth().role === 'admin';
  const [target, setTarget] = useState<DetailTarget | null>(null);
  const use24h = useMemo(() => prefers24Hour(), []);
  const [fallbackNowTs] = useState(() => Math.floor(Date.now() / 1000));
  const [searchParams, setSearchParams] = useSearchParams();
  const alertId = searchParams.get('alert') || '';
  const alertsQuery = useQuery({
    queryKey: ['weather-alerts'],
    queryFn: () => api.getWeatherAlerts(),
    staleTime: 5 * 60 * 1000,
    refetchInterval: 5 * 60 * 1000,
    retry: 1,
  });
  const selectedAlert: WeatherAlert | null = alertId
    ? (alertsQuery.data?.items || []).find((a) => a.id === alertId) ?? null
    : null;

  const alertDetail = alertId ? (
    <section
      className="space-y-3 rounded-2xl border border-amber-400/30 bg-amber-500/10 p-4 sm:p-5"
      data-testid="weather-alert-detail"
      aria-label="Weather alert details"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <p className="text-[11px] font-black uppercase tracking-widest text-amber-200">Weather alert</p>
          <h2 className="text-lg font-bold leading-snug text-white sm:text-xl">
            {selectedAlert?.title || selectedAlert?.event || 'Weather alert'}
          </h2>
          {selectedAlert?.area ? <p className="text-xs text-amber-100/90">{selectedAlert.area}</p> : null}
        </div>
        <button
          type="button"
          aria-label="Close alert details"
          onClick={() => {
            const next = new URLSearchParams(searchParams);
            next.delete('alert');
            setSearchParams(next, { replace: true });
          }}
          className="inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-xl border border-white/10 bg-white/5 text-slate-200 hover:bg-white/10"
        >
          <X size={16} aria-hidden="true" />
        </button>
      </div>
      {alertsQuery.isLoading ? (
        <p className="text-sm text-amber-100">Loading alert details...</p>
      ) : selectedAlert ? (
        <div className="min-w-0 space-y-3 break-words text-sm text-amber-50">
          {(selectedAlert.severity || selectedAlert.urgency || selectedAlert.ends) && (
            <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-amber-100/90">
              {selectedAlert.severity ? <span>Severity: {selectedAlert.severity}</span> : null}
              {selectedAlert.urgency ? <span>Urgency: {selectedAlert.urgency}</span> : null}
              {selectedAlert.ends ? <span>Until {formatClock(selectedAlert.ends, data?.utc_offset_seconds || 0, use24h)}</span> : null}
            </div>
          )}
          {selectedAlert.description ? (
            <div>
              <p className="mb-1 text-[11px] font-bold uppercase tracking-wider text-amber-200">What is happening</p>
              <p className="whitespace-pre-wrap leading-relaxed">{selectedAlert.description}</p>
            </div>
          ) : null}
          {selectedAlert.instruction ? (
            <div>
              <p className="mb-1 text-[11px] font-bold uppercase tracking-wider text-amber-200">What to do</p>
              <p className="whitespace-pre-wrap leading-relaxed">{selectedAlert.instruction}</p>
            </div>
          ) : null}
          {!selectedAlert.description && !selectedAlert.instruction ? (
            <p className="leading-relaxed">{selectedAlert.body || selectedAlert.headline || selectedAlert.event}</p>
          ) : null}
        </div>
      ) : (
        <p className="text-sm text-amber-100">This alert is no longer active. Check the forecast below for current conditions.</p>
      )}
    </section>
  ) : null;

  const isTablet = useMediaQuery(TABLET_QUERY);
  const isDesktop = useMediaQuery(DESKTOP_QUERY);
  const sidePanel = useMediaQuery(SIDE_PANEL_QUERY);

  if (isLoading) {
    return (
      <div className="mx-auto w-full max-w-4xl space-y-4 p-3 sm:p-5" aria-busy="true">
        {alertDetail}
        <p className="sr-only" role="status">Loading forecast...</p>
        <div className="glass-panel relative min-h-[272px] overflow-hidden rounded-[28px]">
          <div className="absolute inset-0 bg-gradient-to-b from-sky-700/70 via-sky-900/80 to-slate-950" aria-hidden="true" />
          <div className="relative flex min-h-[272px] flex-col justify-between p-5">
            <span className="block h-4 w-28 rounded bg-white/15" />
            <div className="space-y-3">
              <span className="block h-16 w-40 rounded-2xl bg-white/15" />
              <span className="block h-4 w-36 rounded bg-white/10" />
              <span className="block h-3 w-28 rounded bg-white/10" />
            </div>
            <span className="block h-3 w-20 rounded bg-white/10" />
          </div>
        </div>
        <div className="glass-panel h-40 animate-pulse rounded-3xl" aria-hidden="true" />
        <div className="grid grid-cols-2 gap-2.5" aria-hidden="true">
          {[0, 1, 2, 3, 4, 5, 6, 7].map((i) => (
            <div key={i} className="glass-panel h-[118px] animate-pulse rounded-2xl" />
          ))}
        </div>
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="mx-auto max-w-4xl space-y-4 p-3 sm:p-5">
        {alertDetail}
        <div className="glass-panel relative flex min-h-[240px] flex-col items-center justify-center gap-3 overflow-hidden rounded-3xl p-6 text-center">
          <div
            className="absolute inset-0 bg-gradient-to-br from-sky-900/40 via-slate-900/30 to-slate-950/50"
            aria-hidden="true"
          />
          <div className="relative flex flex-col items-center gap-3">
            <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-white/5 ring-1 ring-white/10">
              <CloudOff size={24} className="on-scene-muted" aria-hidden="true" />
            </span>
            <div>
              <h1 className="text-base font-semibold on-scene">Weather is offline</h1>
              <p className="mt-1 max-w-sm text-sm on-scene-muted" role="status">
                The forecast is unavailable right now. Everything else keeps working.
              </p>
            </div>
            <button
              type="button"
              onClick={() => refetch()}
              className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-white/10 bg-white/5 px-4 text-sm font-medium on-scene hover:bg-white/10"
            >
              <RefreshCw size={15} aria-hidden="true" /> Try again
            </button>
          </div>
        </div>
      </div>
    );
  }

  const nowTs = data.current.ts ?? data.fetched_at ?? fallbackNowTs;
  const heads = data.heads_up ?? [];

  return (
    <div
      className={`mx-auto w-full space-y-4 overflow-x-hidden p-3 sm:p-5 ${isDesktop ? 'max-w-[1240px]' : 'max-w-4xl'}`}
      data-testid="weather-page"
    >
      {alertDetail}

      {alertsQuery.data?.items && alertsQuery.data.items.length > 0 && (
        <div
          className="space-y-2 rounded-2xl border border-amber-400/25 bg-amber-500/10 p-3.5"
          data-testid="weather-active-alerts"
        >
          <p className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-amber-200">
            <AlertTriangle size={14} aria-hidden="true" /> Active weather alerts
          </p>
          <ul className="space-y-1.5">
            {alertsQuery.data.items.map((a) => (
              <li key={a.id}>
                <button
                  type="button"
                  onClick={() => {
                    const next = new URLSearchParams(searchParams);
                    next.set('alert', a.id);
                    setSearchParams(next, { replace: true });
                  }}
                  className="min-h-11 w-full break-words rounded-lg px-2 py-1.5 text-left text-xs text-amber-100 hover:bg-white/5"
                >
                  <span className="font-semibold">{a.title || a.event}</span>
                  {a.severity ? <span className="text-amber-200/80"> ({a.severity})</span> : null}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
      {data.stale && (
        <WeatherStaleBanner fetchedAt={data.fetched_at} isFetching={isFetching} onRefresh={() => refetch()} />
      )}

      <WeatherAlerts items={heads} isAdmin={isAdmin} />

      {isDesktop ? (
        // Desktop: the current reading, the 10-day list and the detail tiles
        // share the top row; today's plan sits under them at full width, where
        // all 24 hours fit as a wrapped grid instead of a scroller.
        <>
          <div className="grid grid-cols-1 items-stretch gap-4 lg:grid-cols-3">
            <WeatherHero
              data={data}
              nowTs={nowTs}
              isFetching={isFetching}
              onRefresh={() => refetch()}
              desktop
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
          </div>
          <TodayPlanner
            data={data}
            nowTs={nowTs}
            use24h={use24h}
            isAdmin={isAdmin}
            hasAlerts={heads.length > 0}
            onSelectHour={(hour) => setTarget({ kind: 'hour', hour })}
          />
        </>
      ) : isTablet ? (
        // Tablet and narrow desktop: two columns. Hero and today's plan on the
        // left, detail tiles on the right, the 10-day list full width below.
        <>
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div className="space-y-4">
              <WeatherHero
                data={data}
                nowTs={nowTs}
                isFetching={isFetching}
                onRefresh={() => refetch()}
              />
              <TodayPlanner
                data={data}
                nowTs={nowTs}
                use24h={use24h}
                isAdmin={isAdmin}
                hasAlerts={heads.length > 0}
                onSelectHour={(hour) => setTarget({ kind: 'hour', hour })}
              />
            </div>
            <div className="space-y-4">
              <DetailTiles
                data={data}
                nowTs={nowTs}
                use24h={use24h}
                onOpen={(metric) => setTarget({ kind: 'metric', metric })}
              />
            </div>
          </div>
          <ForecastList
            data={data}
            onSelectDay={(day, index) => setTarget({ kind: 'day', day, index })}
          />
        </>
      ) : (
        // Phone: one column, thumb first.
        <>
          <WeatherHero
            data={data}
            nowTs={nowTs}
            isFetching={isFetching}
            onRefresh={() => refetch()}
          />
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
        </>
      )}

      {isAdmin && <WeatherEnergyLine />}

      {target != null && (
        <WeatherDetailSheet
          target={target}
          onClose={() => setTarget(null)}
          data={data}
          use24h={use24h}
          sidePanel={sidePanel}
        />
      )}
    </div>
  );
}
