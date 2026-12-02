import { useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  AlertTriangle,
  CloudOff,
  Compass,
  Droplets,
  Eye,
  Gauge,
  MapPin,
  RefreshCw,
  Settings,
  Sun,
  Sunrise,
  Sunset,
  Umbrella,
  Wind,
  X,
} from 'lucide-react';
import { useWeather } from '../hooks/useWeather';
import { useAuth } from '../context/AuthContext';
import { WeatherGlyph, MoonPhaseGlyph } from '../components/widgets/WeatherGlyph';
import { WeatherScene } from '../components/weather/WeatherScene';
import { api } from '../services/api';
import {
  dayLabel,
  formatClock,
  parseLocalIsoTs,
  planningHints,
  round,
  uvLevel,
  windCardinal,
  type MoonPhase,
  type WeatherAlert,
  type WeatherDay,
  type WeatherHour,
} from '../lib/weather';

type StripItem =
  | { kind: 'hour'; ts: number; hour: WeatherHour }
  | { kind: 'sun'; ts: number; event: 'sunrise' | 'sunset' };

function prefers24Hour(): boolean {
  try {
    const resolved = new Intl.DateTimeFormat(undefined, { hour: 'numeric' }).resolvedOptions();
    return resolved.hourCycle === 'h23' || resolved.hourCycle === 'h24';
  } catch {
    return false;
  }
}

function formatAge(fetchedAtSec: number): string {
  const mins = Math.max(1, Math.round((Date.now() / 1000 - fetchedAtSec) / 60));
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.round(mins / 60);
  return `${hrs}h ago`;
}

function formatVisibility(meters: number | null | undefined, system: string): string {
  if (meters == null || !Number.isFinite(meters)) return '-';
  if (system === 'metric') {
    const km = meters / 1000;
    return km >= 10 ? `${Math.round(km)} km` : `${km.toFixed(1)} km`;
  }
  const mi = meters / 1609.344;
  return mi >= 10 ? `${Math.round(mi)} mi` : `${mi.toFixed(1)} mi`;
}

function SunArc({
  sunriseIso,
  sunsetIso,
  nowTs,
  offsetSeconds,
  use24h,
}: {
  sunriseIso: string | null;
  sunsetIso: string | null;
  nowTs: number;
  offsetSeconds: number;
  use24h: boolean;
}) {
  const sr = parseLocalIsoTs(sunriseIso, offsetSeconds);
  const ss = parseLocalIsoTs(sunsetIso, offsetSeconds);
  let progress = 0;
  let daytime = false;
  if (sr != null && ss != null && ss > sr) {
    daytime = nowTs >= sr && nowTs <= ss;
    progress = Math.max(0, Math.min(1, (nowTs - sr) / (ss - sr)));
  }
  // Semicircle arc from (10, 50) to (110, 50), radius 50
  const angle = Math.PI * (1 - progress);
  const sunX = 60 + 50 * Math.cos(angle);
  const sunY = 50 - 50 * Math.sin(angle);

  return (
    <div className="space-y-2" data-testid="sun-arc">
      <svg viewBox="0 0 120 58" className="mx-auto h-14 w-full max-w-[160px]" aria-hidden="true">
        <line x1="6" y1="50" x2="114" y2="50" stroke="currentColor" strokeOpacity="0.2" strokeWidth="1.5" />
        <path
          d="M 10 50 A 50 50 0 0 1 110 50"
          fill="none"
          stroke="currentColor"
          strokeOpacity="0.25"
          strokeWidth="2"
          strokeDasharray="3 3"
        />
        {daytime && (
          <circle cx={sunX} cy={sunY} r="5" className="fill-amber-300" />
        )}
      </svg>
      <div className="flex items-center justify-between text-xs text-slate-300">
        <span className="flex items-center gap-1">
          <Sunrise size={13} className="text-amber-300" aria-hidden="true" />
          {sr != null ? formatClock(sr, offsetSeconds, use24h) : '-'}
        </span>
        <span className="flex items-center gap-1">
          <Sunset size={13} className="text-orange-300" aria-hidden="true" />
          {ss != null ? formatClock(ss, offsetSeconds, use24h) : '-'}
        </span>
      </div>
    </div>
  );
}

export default function Weather() {
  const { data, isLoading, error, refetch, isFetching } = useWeather();
  const isAdmin = useAuth().role === 'admin';
  const [showAllDays, setShowAllDays] = useState(false);
  const [selectedDate, setSelectedDate] = useState<string | null>(null);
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
        <div className="space-y-3 text-sm text-amber-50">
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

  if (isLoading) {
    return (
      <div className="mx-auto max-w-4xl space-y-4 p-4" aria-busy="true">
        {alertDetail}
        <div className="glass-panel flex min-h-[220px] flex-col items-center justify-center gap-2 rounded-3xl p-6 text-center">
          <Sun size={32} className="animate-pulse text-sky-300" aria-hidden="true" />
          <p className="text-sm text-slate-400">Loading forecast...</p>
        </div>
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="mx-auto max-w-4xl space-y-4 p-4">
        {alertDetail}
        <div className="glass-panel flex min-h-[220px] flex-col items-center justify-center gap-3 rounded-3xl p-6 text-center">
          <CloudOff size={32} className="text-slate-500" aria-hidden="true" />
          <p className="max-w-sm text-sm text-slate-300" role="status">
            The forecast is unavailable right now.
          </p>
          <button
            type="button"
            onClick={() => refetch()}
            className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-white/10 bg-white/5 px-4 text-sm font-medium text-white hover:bg-white/10"
          >
            <RefreshCw size={15} aria-hidden="true" /> Try again
          </button>
        </div>
      </div>
    );
  }

  const { current, units, daily, hourly } = data;
  const offset = data.utc_offset_seconds || 0;
  const today = daily[0];
  const isDay = Boolean(current.is_day);
  const nowTs = current.ts ?? data.fetched_at ?? fallbackNowTs;
  const todayMoon: MoonPhase | undefined = today?.moon_phase
    ? {
        phase: today.moon_phase,
        illumination: today.moon_illumination ?? 50,
        age_days: today.moon_age_days ?? 0,
      }
    : undefined;

  const todayHints = planningHints(data, 0);
  const heads = data.heads_up ?? [];

  // Build 24h strip with inline sunrise & sunset markers
  const next24 = hourly.slice(0, 24);
  const stripStart = next24[0]?.ts ?? nowTs;
  const stripEnd = (next24[next24.length - 1]?.ts ?? nowTs) + 3600;
  const stripItems: StripItem[] = next24.map((hour) => ({ kind: 'hour', ts: hour.ts, hour }));

  for (const d of daily.slice(0, 2)) {
    const sr = parseLocalIsoTs(d.sunrise, offset);
    if (sr != null && sr >= stripStart && sr <= stripEnd) {
      stripItems.push({ kind: 'sun', ts: sr, event: 'sunrise' });
    }
    const ss = parseLocalIsoTs(d.sunset, offset);
    if (ss != null && ss >= stripStart && ss <= stripEnd) {
      stripItems.push({ kind: 'sun', ts: ss, event: 'sunset' });
    }
  }
  stripItems.sort((a, b) => a.ts - b.ts);

  // 5-day vs 7-day range bounds
  const visibleDays = showAllDays ? daily.slice(0, 7) : daily.slice(0, 5);
  const weekLows = daily.map((d) => d.low).filter((v): v is number => v != null);
  const weekHighs = daily.map((d) => d.high).filter((v): v is number => v != null);
  const weekMin = weekLows.length ? Math.min(...weekLows) : 0;
  const weekMax = weekHighs.length ? Math.max(...weekHighs) : 100;
  const weekSpan = Math.max(1, weekMax - weekMin);

  const uvVal = current.uv ?? today?.uv_max ?? null;
  const uvInfo = uvLevel(uvVal);
  const windDir = windCardinal(current.wind_dir);

  return (
    <div className="mx-auto w-full max-w-4xl space-y-4 overflow-x-hidden p-3 sm:p-5" data-testid="weather-page">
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
                  className="w-full rounded-lg px-2 py-1.5 text-left text-xs text-amber-100 hover:bg-white/5"
                >
                  <span className="font-semibold">{a.title || a.event}</span>
                  {a.severity ? <span className="text-amber-200/80"> ({a.severity})</span> : null}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Stale data banner */}
      {data.stale && (
        <div
          className="flex items-center justify-between gap-3 rounded-2xl border border-amber-400/25 bg-amber-500/10 px-4 py-2.5 text-xs text-amber-100"
          role="status"
          data-testid="weather-stale-banner"
        >
          <span>Showing cached forecast from {formatAge(data.fetched_at)}.</span>
          <button
            type="button"
            onClick={() => refetch()}
            className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg px-2.5 font-medium text-amber-200 hover:bg-white/5"
          >
            <RefreshCw size={13} className={isFetching ? 'animate-spin' : ''} aria-hidden="true" />
            Refresh
          </button>
        </div>
      )}

      {/* Active weather alerts / heads-up */}
      {heads.length > 0 && (
        <div
          className="space-y-2 rounded-2xl border border-amber-400/30 bg-amber-500/10 p-3.5"
          data-testid="weather-alerts-banner"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-amber-200">
              <AlertTriangle size={14} aria-hidden="true" /> Weather alerts
            </span>
            <Link
              to={isAdmin ? '/admin' : '/settings'}
              className="inline-flex min-h-[44px] items-center gap-1 text-xs font-medium text-amber-200 underline-offset-2 hover:underline"
            >
              Weather reminders
            </Link>
          </div>
          <ul className="space-y-1.5">
            {heads.map((h) => (
              <li key={h.id} className="text-xs text-amber-100">
                <span className="font-semibold">{h.title}:</span> {h.body}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Hero */}
      <section
        className="glass-panel relative overflow-hidden rounded-3xl p-5 sm:p-6"
        data-testid="weather-hero"
      >
        <WeatherScene forecast={data} now={nowTs} />
        <div className="relative z-10 flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0 space-y-1">
            <div className="flex items-center gap-1.5 text-sm font-medium text-slate-200">
              <MapPin size={15} className="shrink-0 text-sky-300" aria-hidden="true" />
              <h1 className="truncate text-lg font-bold text-white">{data.location?.name || 'Home'}</h1>
            </div>
            <div className="flex items-baseline gap-3">
              <span className="text-5xl font-black tracking-tight text-white sm:text-6xl">
                {round(current.temp)}
                <span className="text-2xl font-semibold text-slate-300">{units.temp}</span>
              </span>
              <span className="text-base font-medium text-slate-200">{current.label}</span>
            </div>
            <p className="text-xs text-slate-300">
              Feels like {round(current.feels_like)}{units.temp}
              {today && ` | High ${round(today.high)}° | Low ${round(today.low)}°`}
            </p>
          </div>

          <div className="flex flex-col items-end gap-2">
            <WeatherGlyph
              icon={current.icon}
              isDay={isDay}
              size={56}
              label={current.label}
              moonPhase={todayMoon}
            />
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => refetch()}
                aria-label="Refresh forecast"
                className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl border border-white/10 bg-white/5 text-slate-200 hover:bg-white/10"
              >
                <RefreshCw size={16} className={isFetching ? 'animate-spin' : ''} aria-hidden="true" />
              </button>
              <Link
                to="/settings"
                aria-label="Weather settings"
                className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl border border-white/10 bg-white/5 text-slate-200 hover:bg-white/10"
              >
                <Settings size={16} aria-hidden="true" />
              </Link>
            </div>
          </div>
        </div>
      </section>

      {/* Today planner: hints + 24-hour strip */}
      <section className="glass-panel space-y-3 rounded-2xl p-4" data-testid="weather-today-planner">
        <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
          <div className="flex items-center gap-2">
            <h2 className="text-xs font-black uppercase tracking-widest text-slate-400">Today&apos;s plan</h2>
            <span className="inline-flex items-center gap-1 text-[11px] text-slate-400">
              <Umbrella size={11} className="text-sky-300" aria-hidden="true" /> Precip chance
            </span>
          </div>
          {heads.length === 0 && (
            <Link
              to={isAdmin ? '/admin' : '/settings'}
              className="inline-flex min-h-[44px] items-center text-xs font-medium text-sky-300 hover:underline"
            >
              Weather reminders
            </Link>
          )}
        </div>

        {todayHints.length > 0 && (
          <ul className="flex flex-wrap gap-2" data-testid="weather-planning-hints">
            {todayHints.map((hint) => (
              <li
                key={hint}
                className="rounded-xl border border-white/10 bg-white/5 px-3 py-1.5 text-xs text-slate-200"
              >
                {hint}
              </li>
            ))}
          </ul>
        )}

        <div
          className="flex gap-2 overflow-x-auto pb-1"
          data-testid="weather-hourly-strip"
          aria-label="Next 24 hours"
        >
          {stripItems.map((item) => {
            if (item.kind === 'sun') {
              const isRise = item.event === 'sunrise';
              return (
                <div
                  key={`sun-${item.event}-${item.ts}`}
                  data-testid={isRise ? 'hourly-sunrise-marker' : 'hourly-sunset-marker'}
                  className="flex min-w-[64px] shrink-0 flex-col items-center justify-between rounded-xl border border-amber-400/20 bg-amber-500/10 px-2 py-2.5 text-center"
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
            const h = item.hour;
            const hourIsDay = h.is_day == null ? true : Boolean(h.is_day);
            return (
              <div
                key={h.ts}
                className="flex min-w-[60px] shrink-0 flex-col items-center justify-between gap-1.5 rounded-xl border border-white/5 bg-white/[0.03] px-2 py-2.5 text-center"
              >
                <span className="text-[11px] text-slate-400">{formatClock(h.ts, offset, use24h)}</span>
                <WeatherGlyph icon={h.icon} isDay={hourIsDay} size={18} moonPhase={todayMoon} />
                <span className="text-sm font-semibold text-white">{round(h.temp)}°</span>
                {(h.precip_prob ?? 0) > 0 ? (
                  <span
                    className="inline-flex items-center justify-center gap-0.5 text-[10px] text-sky-300"
                    title="Chance of precipitation"
                  >
                    <Umbrella size={10} className="shrink-0" aria-hidden="true" />
                    {Math.round(h.precip_prob!)}%
                    <span className="sr-only"> chance of precipitation</span>
                  </span>
                ) : (
                  <span className="text-[10px]">{'\u00A0'}</span>
                )}
              </div>
            );
          })}
        </div>
      </section>

      {/* 5-day list (expand to 7) */}
      <section className="glass-panel space-y-2 rounded-2xl p-4" data-testid="weather-daily-list">
        <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
          <div className="flex items-center gap-2">
            <h2 className="text-xs font-black uppercase tracking-widest text-slate-400">
              {showAllDays ? '7-day forecast' : '5-day forecast'}
            </h2>
            <span className="inline-flex items-center gap-1 text-[11px] text-slate-400">
              <Umbrella size={11} className="text-sky-300" aria-hidden="true" /> Precip chance
            </span>
          </div>
          {daily.length > 5 && (
            <button
              type="button"
              data-testid="toggle-7-days"
              onClick={() => setShowAllDays((v) => !v)}
              className="inline-flex min-h-[44px] items-center rounded-xl px-3 text-xs font-semibold text-sky-300 hover:bg-white/5"
            >
              {showAllDays ? 'Show 5 days' : 'Show 7 days'}
            </button>
          )}
        </div>

        <div className="divide-y divide-white/5">
          {visibleDays.map((d: WeatherDay, idx: number) => {
            const isOpen = selectedDate === d.date;
            const dayLow = d.low ?? weekMin;
            const dayHigh = d.high ?? weekMax;
            const leftPct = ((dayLow - weekMin) / weekSpan) * 100;
            const widthPct = Math.max(8, ((dayHigh - dayLow) / weekSpan) * 100);
            const dayHours = hourly.filter((h) => h.ts >= d.ts && h.ts < d.ts + 86400);
            const dayHints = planningHints(data, idx);
            const dayMoon: MoonPhase | undefined = d.moon_phase
              ? {
                  phase: d.moon_phase,
                  illumination: d.moon_illumination ?? 50,
                  age_days: d.moon_age_days ?? 0,
                }
              : undefined;

            return (
              <div key={d.date} className="py-1">
                <button
                  type="button"
                  onClick={() => setSelectedDate(isOpen ? null : d.date)}
                  aria-expanded={isOpen}
                  data-testid={`day-row-${d.date}`}
                  className="flex min-h-[44px] w-full items-center gap-2 rounded-xl px-2 py-1.5 text-left hover:bg-white/5"
                >
                  <span className="w-12 shrink-0 text-sm font-semibold text-white">
                    {dayLabel(d.date, idx)}
                  </span>
                  <WeatherGlyph icon={d.icon} size={18} moonPhase={dayMoon} />
                  <span
                    className="inline-flex w-12 shrink-0 items-center justify-end gap-0.5 text-xs text-sky-300"
                    title="Chance of precipitation"
                  >
                    {(d.precip_prob ?? 0) > 0 ? (
                      <>
                        <Umbrella size={11} className="shrink-0" aria-hidden="true" />
                        {Math.round(d.precip_prob!)}%
                        <span className="sr-only"> chance of precipitation</span>
                      </>
                    ) : null}
                  </span>
                  <span className="w-8 shrink-0 text-right text-xs text-slate-400">{round(d.low)}°</span>
                  <div className="relative h-1.5 flex-1 overflow-hidden rounded-full bg-white/10">
                    <div
                      className="absolute inset-y-0 rounded-full bg-gradient-to-r from-sky-400 to-amber-300"
                      style={{ left: `${leftPct}%`, width: `${Math.min(100 - leftPct, widthPct)}%` }}
                    />
                  </div>
                  <span className="w-8 shrink-0 text-right text-sm font-semibold text-white">
                    {round(d.high)}°
                  </span>
                </button>

                {isOpen && (
                  <div
                    className="mt-1 space-y-2 rounded-xl border border-white/10 bg-white/[0.03] p-3"
                    data-testid={`day-detail-${d.date}`}
                  >
                    <p className="text-xs text-slate-300">
                      {d.label} | High {round(d.high)}{units.temp}, Low {round(d.low)}{units.temp}
                      {d.moon_phase ? ` | ${d.moon_phase} (${Math.round(d.moon_illumination ?? 0)}% lit)` : ''}
                      {(d.precip_prob ?? 0) > 0 ? ` | ${Math.round(d.precip_prob!)}% precip` : ''}
                    </p>
                    {dayHints.length > 0 && (
                      <ul className="flex flex-wrap gap-1.5">
                        {dayHints.map((hint) => (
                          <li key={hint} className="rounded-lg bg-white/5 px-2.5 py-1 text-[11px] text-slate-200">
                            {hint}
                          </li>
                        ))}
                      </ul>
                    )}
                    {dayHours.length > 0 && (
                      <div className="flex gap-2 overflow-x-auto pb-1">
                        {dayHours.map((h) => (
                          <div
                            key={h.ts}
                            className="flex min-w-[54px] shrink-0 flex-col items-center gap-1 rounded-lg bg-white/5 px-2 py-1.5 text-center"
                          >
                            <span className="text-[10px] text-slate-400">{formatClock(h.ts, offset, use24h)}</span>
                            <WeatherGlyph icon={h.icon} isDay={h.is_day !== 0} size={15} />
                            <span className="text-xs font-semibold text-white">{round(h.temp)}°</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </section>

      {/* Detail tiles */}
      <section className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4" data-testid="weather-detail-tiles">
        <div className="glass-panel space-y-1 rounded-2xl p-4" data-testid="tile-uv">
          <p className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-slate-400">
            <Sun size={13} aria-hidden="true" /> UV Index
          </p>
          <p className="text-2xl font-bold text-white">{uvVal != null ? round(uvVal) : '-'}</p>
          <p className={`text-xs font-medium ${uvInfo.tone}`}>{uvInfo.label}</p>
        </div>

        <div className="glass-panel space-y-1 rounded-2xl p-4" data-testid="tile-wind">
          <p className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-slate-400">
            <Wind size={13} aria-hidden="true" /> Wind
          </p>
          <div className="flex items-center gap-2">
            <p className="text-2xl font-bold text-white">
              {round(current.wind)} <span className="text-sm font-normal text-slate-300">{units.wind}</span>
            </p>
            {current.wind_dir != null && (
              <Compass
                size={18}
                className="text-sky-300"
                style={{ transform: `rotate(${current.wind_dir}deg)` }}
                aria-hidden="true"
              />
            )}
          </div>
          <p className="text-xs text-slate-400">
            {windDir ? `${windDir} | ` : ''}Gusts {round(current.gust)} {units.wind}
          </p>
        </div>

        <div className="glass-panel space-y-1 rounded-2xl p-4" data-testid="tile-humidity">
          <p className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-slate-400">
            <Droplets size={13} aria-hidden="true" /> Humidity
          </p>
          <p className="text-2xl font-bold text-white">{round(current.humidity)}%</p>
          <p className="text-xs text-slate-400">
            Dew point {current.dew_point != null ? `${round(current.dew_point)}${units.temp}` : '-'}
          </p>
        </div>

        <div className="glass-panel space-y-1 rounded-2xl p-4" data-testid="tile-pressure">
          <p className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-slate-400">
            <Gauge size={13} aria-hidden="true" /> Pressure
          </p>
          <p className="text-2xl font-bold text-white">
            {current.pressure != null ? `${Math.round(current.pressure)}` : '-'}
            <span className="ml-1 text-xs font-normal text-slate-400">hPa</span>
          </p>
          <p className="text-xs text-slate-400">Surface</p>
        </div>

        <div className="glass-panel space-y-1 rounded-2xl p-4" data-testid="tile-visibility">
          <p className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-slate-400">
            <Eye size={13} aria-hidden="true" /> Visibility
          </p>
          <p className="text-2xl font-bold text-white">{formatVisibility(current.visibility, units.system)}</p>
          <p className="text-xs text-slate-400">Clearance</p>
        </div>

        <div className="glass-panel space-y-1 rounded-2xl p-4" data-testid="tile-precip">
          <p className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-slate-400">
            <Umbrella size={13} aria-hidden="true" /> Precipitation
          </p>
          <p className="text-2xl font-bold text-white">
            {today?.precip != null ? today.precip.toFixed(2).replace(/\.00$/, '') : '0'}{' '}
            <span className="text-sm font-normal text-slate-300">{units.precip}</span>
          </p>
          <p className="text-xs text-slate-400">
            {today?.precip_hours != null ? `${round(today.precip_hours)}h expected` : 'Today total'}
          </p>
        </div>

        {data.aqi?.us_aqi != null && (
          <div className="glass-panel space-y-1 rounded-2xl p-4" data-testid="tile-aqi">
            <p className="text-[11px] font-bold uppercase tracking-wider text-slate-400">Air Quality</p>
            <p className="text-2xl font-bold text-white">{Math.round(data.aqi.us_aqi)} AQI</p>
            <p className="text-xs text-slate-400">
              {data.aqi.pm2_5 != null ? `PM2.5 ${data.aqi.pm2_5.toFixed(1)} µg/m³` : 'US AQI'}
            </p>
          </div>
        )}

        <div className="glass-panel space-y-2 rounded-2xl p-4" data-testid="tile-sun">
          <p className="text-[11px] font-bold uppercase tracking-wider text-slate-400">Sunrise &amp; Sunset</p>
          <SunArc
            sunriseIso={today?.sunrise ?? null}
            sunsetIso={today?.sunset ?? null}
            nowTs={nowTs}
            offsetSeconds={offset}
            use24h={use24h}
          />
        </div>

        <div className="glass-panel space-y-2 rounded-2xl p-4" data-testid="tile-moon">
          <p className="text-[11px] font-bold uppercase tracking-wider text-slate-400">Moon Phase</p>
          <div className="flex items-center gap-3">
            <MoonPhaseGlyph size={32} moonPhase={todayMoon} />
            <div className="min-w-0">
              <p className="truncate text-sm font-bold text-white">{today?.moon_phase || 'Moon'}</p>
              <p className="text-xs text-slate-400">
                {today?.moon_illumination != null ? `${Math.round(today.moon_illumination)}% lit` : '-'}
              </p>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
