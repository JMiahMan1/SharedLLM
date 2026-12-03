import { useEffect } from 'react';
import { Droplets, Snowflake, Umbrella, X } from 'lucide-react';
import BottomSheet from '../ui/BottomSheet';
import { useDialogFocus } from '../../lib/focusTrap';
import {
  formatClock,
  parseLocalIsoTs,
  planningHints,
  round,
  uvLevel,
  windCardinal,
  type MoonPhase,
  type WeatherHour,
  type WeatherResponse,
} from '../../lib/weather';
import { WeatherGlyph } from '../widgets/WeatherGlyph';
import SunArc from './SunArc';
import { dayFullLabel, formatDaylight, formatVisibility, moonForDay } from './format';
import { aqiCategory, metricInfo } from './metrics';
import type { DetailTarget, MetricKey } from './types';

const METRIC_TITLES: Record<MetricKey, string> = {
  uv: 'UV index',
  wind: 'Wind',
  humidity: 'Humidity',
  pressure: 'Pressure',
  visibility: 'Visibility',
  precip: 'Precipitation',
  aqi: 'Air quality',
  sun: 'Sunrise and sunset',
  moon: 'Moon phase',
};

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div
      className="flex items-baseline justify-between gap-3 border-b border-white/10 py-2.5 text-sm last:border-b-0"
    >
      <span className="shrink-0 text-slate-300">{label}</span>
      <span className="min-w-0 break-words text-right font-semibold text-white">{value}</span>
    </div>
  );
}

function Rows({ rows }: { rows: { label: string; value: string }[] }) {
  return (
    <div className="rounded-xl px-3 border border-white/10 bg-white/5">
      {rows.map((row) => (
        <Row key={row.label} label={row.label} value={row.value} />
      ))}
    </div>
  );
}

function HourStrip({
  hours,
  offset,
  use24h,
  moonPhase,
  label,
}: {
  hours: WeatherHour[];
  offset: number;
  use24h: boolean;
  moonPhase?: MoonPhase;
  label: string;
}) {
  if (hours.length === 0) {
    return <p className="text-xs text-slate-300">No hour-by-hour detail for this day yet.</p>;
  }
  return (
    <div className="flex gap-2 overflow-x-auto pb-1" role="group" aria-label={label}>
      {hours.map((hour) => (
        <div
          key={hour.ts}
          className="flex min-w-[56px] shrink-0 flex-col items-center gap-1 rounded-xl px-2 py-2 text-center border border-white/10 bg-white/5"
        >
          <span className="text-[10px] text-slate-400">{formatClock(hour.ts, offset, use24h)}</span>
          <WeatherGlyph
            icon={hour.icon}
            isDay={hour.is_day == null ? true : Boolean(hour.is_day)}
            size={16}
            moonPhase={moonPhase}
          />
          <span className="text-xs font-semibold text-white">{round(hour.temp)}°</span>
          <span className="text-[10px] text-sky-300">{Math.round(hour.precip_prob ?? 0)}%</span>
        </div>
      ))}
    </div>
  );
}

function MoonRow({ moon }: { moon: MoonPhase | undefined }) {
  return (
    <div className="flex items-center gap-3 rounded-xl p-3 border border-white/10 bg-white/5">
      <WeatherGlyph icon="clear" isDay={false} size={44} moonPhase={moon} label={moon?.phase ?? 'Moon phase'} />
      <div className="min-w-0">
        <p className="truncate text-sm font-semibold text-white">{moon?.phase ?? 'Moon'}</p>
        <p className="text-xs text-slate-300">
          {moon ? `${Math.round(moon.illumination)}% lit, age ${moon.age_days.toFixed(1)} days` : 'Phase not reported'}
        </p>
      </div>
    </div>
  );
}

function MetricSheet({
  metric,
  data,
  use24h,
}: {
  metric: MetricKey;
  data: WeatherResponse;
  use24h: boolean;
}) {
  const info = metricInfo(metric, data, use24h);
  const { current, units, daily, hourly } = data;
  const offset = data.utc_offset_seconds || 0;
  const today = daily[0];
  const next24 = hourly.slice(0, 24);
  const temp = (value: number | null | undefined) => (value != null ? `${round(value)}${units.temp}` : '-');
  const amount = (value: number | null | undefined) =>
    value != null ? `${value.toFixed(2).replace(/\.00$/, '')} ${units.precip}` : '-';
  const numberRange = (values: (number | null | undefined)[], suffix: string) => {
    const numbers = values.filter((v): v is number => v != null && Number.isFinite(v));
    if (numbers.length === 0) return 'Not reported';
    return `${round(Math.min(...numbers))} to ${round(Math.max(...numbers))} ${suffix}`;
  };

  let rows: { label: string; value: string }[] = [];
  switch (metric) {
    case 'uv': {
      const uv = current.uv ?? today?.uv_max ?? null;
      rows = [
        { label: 'Now', value: uv != null ? round(uv) : '-' },
        { label: 'Today max', value: today?.uv_max != null ? round(today.uv_max) : '-' },
        { label: 'Level', value: uvLevel(uv).label },
        { label: 'Next 24 hours', value: numberRange(next24.map((h) => h.uv), 'UV') },
      ];
      break;
    }
    case 'wind':
      rows = [
        { label: 'Speed', value: `${round(current.wind)} ${units.wind}` },
        { label: 'Gusts', value: `${round(current.gust)} ${units.wind}` },
        {
          label: 'Direction',
          value:
            current.wind_dir != null
              ? `${windCardinal(current.wind_dir)} (${Math.round(current.wind_dir)} deg)`
              : 'Not reported',
        },
        { label: 'Next 24 hours', value: numberRange(next24.map((h) => h.wind), units.wind) },
        { label: 'Highest gust', value: numberRange(next24.map((h) => h.gust), units.wind) },
      ];
      break;
    case 'humidity':
      rows = [
        { label: 'Humidity', value: `${round(current.humidity)}%` },
        { label: 'Dew point', value: temp(current.dew_point) },
        { label: 'Next 24 hours', value: numberRange(next24.map((h) => h.humidity), '%') },
      ];
      break;
    case 'pressure':
      rows = [
        { label: 'Surface pressure', value: current.pressure != null ? `${Math.round(current.pressure)} hPa` : '-' },
        { label: 'Sea-level average', value: '1013 hPa' },
      ];
      break;
    case 'visibility':
      rows = [
        { label: 'Visibility', value: formatVisibility(current.visibility, units.system) },
        { label: 'Measured as', value: units.system === 'metric' ? 'Kilometres' : 'Miles' },
      ];
      break;
    case 'precip': {
      const nextTotal = next24.reduce((sum, h) => sum + (h.precip ?? 0), 0);
      rows = [
        { label: 'Today total', value: amount(today?.precip) },
        { label: 'Chance today', value: today?.precip_prob != null ? `${Math.round(today.precip_prob)}%` : '-' },
        { label: 'Hours expected', value: today?.precip_hours != null ? `${round(today.precip_hours)}h` : '-' },
        { label: 'Next 24 hours', value: amount(nextTotal) },
      ];
      break;
    }
    case 'aqi':
      rows = [
        { label: 'US AQI', value: data.aqi?.us_aqi != null ? String(Math.round(data.aqi.us_aqi)) : '-' },
        { label: 'Category', value: aqiCategory(data.aqi?.us_aqi) },
        { label: 'PM2.5', value: data.aqi?.pm2_5 != null ? `${data.aqi.pm2_5.toFixed(1)} ug/m3` : '-' },
      ];
      break;
    case 'sun': {
      const sunriseTs = parseLocalIsoTs(today?.sunrise, offset);
      const sunsetTs = parseLocalIsoTs(today?.sunset, offset);
      rows = [
        { label: 'Sunrise', value: sunriseTs != null ? formatClock(sunriseTs, offset, use24h) : '-' },
        { label: 'Sunset', value: sunsetTs != null ? formatClock(sunsetTs, offset, use24h) : '-' },
        { label: 'Daylight', value: formatDaylight(today?.daylight) },
      ];
      break;
    }
    case 'moon': {
      const moon = moonForDay(today) ?? moonForDay(daily[1]);
      rows = [
        { label: 'Phase', value: moon?.phase ?? 'Not reported' },
        { label: 'Illumination', value: moon ? `${Math.round(moon.illumination)}%` : '-' },
        { label: 'Age', value: moon ? `${moon.age_days.toFixed(1)} days` : '-' },
        { label: 'Tomorrow', value: daily[1]?.moon_phase ?? '-' },
      ];
      break;
    }
  }

  const moon = moonForDay(today) ?? moonForDay(daily[1]);

  return (
    <div className="space-y-4 px-2" data-testid={`detail-${metric}`}>
      {metric === 'sun' && (
        <div className="rounded-xl p-2 border border-white/10 bg-white/5">
          <SunArc
            sunriseIso={today?.sunrise ?? null}
            sunsetIso={today?.sunset ?? null}
            nowTs={current.ts ?? data.fetched_at}
            offsetSeconds={offset}
            use24h={use24h}
            labelClassName="text-xs text-slate-300"
          />
        </div>
      )}
      {metric === 'moon' && <MoonRow moon={moon} />}
      {metric !== 'sun' && metric !== 'moon' && (
        <div className="rounded-xl p-4 border border-white/10 bg-white/5">
          <p className="text-3xl font-black text-white">{info.value}</p>
          <p className="mt-1 text-sm text-slate-300">{info.hint}</p>
        </div>
      )}
      <Rows rows={rows} />
      <p className="text-[11px] text-slate-400">
        Hourly and weekly trend charts for this reading are coming in a later update.
      </p>
    </div>
  );
}

function DaySheet({ day, index, data, use24h }: { day: WeatherDataDay; index: number; data: WeatherResponse; use24h: boolean }) {
  const offset = data.utc_offset_seconds || 0;
  const moon = moonForDay(day);
  const hours = data.hourly.filter((h) => day.ts > 0 && h.ts >= day.ts && h.ts < day.ts + 86400);
  const hints = planningHints(data, index);
  const sunriseTs = parseLocalIsoTs(day.sunrise, offset);
  const sunsetTs = parseLocalIsoTs(day.sunset, offset);
  const rows = [
    { label: 'Condition', value: day.label },
    { label: 'High', value: `${round(day.high)}${data.units.temp}` },
    { label: 'Low', value: `${round(day.low)}${data.units.temp}` },
    { label: 'Precip chance', value: day.precip_prob != null ? `${Math.round(day.precip_prob)}%` : '-' },
    {
      label: 'Precip total',
      value: day.precip != null ? `${day.precip.toFixed(2).replace(/\.00$/, '')} ${data.units.precip}` : '-',
    },
    { label: 'UV max', value: day.uv_max != null ? round(day.uv_max) : '-' },
    { label: 'Sunrise', value: sunriseTs != null ? formatClock(sunriseTs, offset, use24h) : '-' },
    { label: 'Sunset', value: sunsetTs != null ? formatClock(sunsetTs, offset, use24h) : '-' },
    { label: 'Daylight', value: formatDaylight(day.daylight) },
  ];

  return (
    <div className="space-y-4 px-2" data-testid={`day-detail-${day.date}`}>
      <div className="rounded-xl p-4 border border-white/10 bg-white/5">
        <p className="text-sm text-slate-300">{dayFullLabel(day.date)}</p>
        <p className="mt-1 text-2xl font-bold text-white">{day.label}</p>
        <p className="mt-1 text-sm text-slate-300">
          High {round(day.high)}° | Low {round(day.low)}°
        </p>
      </div>
      {hints.length > 0 && (
        <ul className="flex flex-wrap gap-1.5">
          {hints.map((hint) => (
            <li key={hint} className="rounded-lg px-2.5 py-1 text-[11px] border border-white/10 bg-white/5">
              {hint}
            </li>
          ))}
        </ul>
      )}
      <Rows rows={rows} />
      <div className="space-y-2">
        <p className="text-[11px] font-bold uppercase tracking-wider text-slate-300">Hour by hour</p>
        <HourStrip hours={hours} offset={offset} use24h={use24h} moonPhase={moon} label="Hour by hour" />
      </div>
      <div className="space-y-2">
        <p className="text-[11px] font-bold uppercase tracking-wider text-slate-300">Sun and moon</p>
        <div className="rounded-xl p-2 border border-white/10 bg-white/5">
          <SunArc
            sunriseIso={day.sunrise}
            sunsetIso={day.sunset}
            nowTs={data.current.ts ?? data.fetched_at}
            offsetSeconds={offset}
            use24h={use24h}
            labelClassName="text-xs text-slate-300"
          />
        </div>
        <MoonRow moon={moon} />
      </div>
    </div>
  );
}

/** Local alias so the day sheet does not repeat the long library name. */
type WeatherDataDay = WeatherResponse['daily'][number];

function HourSheet({ hour, data, use24h }: { hour: WeatherHour; data: WeatherResponse; use24h: boolean }) {
  const offset = data.utc_offset_seconds || 0;
  const moon = moonForDay(data.daily[0]);
  const temp = (value: number | null | undefined) => (value != null ? `${round(value)}${data.units.temp}` : '-');
  const rows = [
    { label: 'Condition', value: hour.label },
    { label: 'Temperature', value: temp(hour.temp) },
    { label: 'Feels like', value: temp(hour.feels_like) },
    { label: 'Precip chance', value: hour.precip_prob != null ? `${Math.round(hour.precip_prob)}%` : '-' },
    {
      label: 'Precip amount',
      value: hour.precip != null ? `${hour.precip.toFixed(2).replace(/\.00$/, '')} ${data.units.precip}` : '-',
    },
    { label: 'Snow', value: hour.snow != null && hour.snow > 0 ? `${hour.snow.toFixed(1)} ${data.units.snow ?? 'cm'}` : 'None' },
    { label: 'Wind', value: hour.wind != null ? `${round(hour.wind)} ${data.units.wind}` : '-' },
    { label: 'Gusts', value: hour.gust != null ? `${round(hour.gust)} ${data.units.wind}` : '-' },
    { label: 'Humidity', value: hour.humidity != null ? `${round(hour.humidity)}%` : '-' },
    { label: 'UV index', value: hour.uv != null ? round(hour.uv) : '-' },
    { label: 'Visibility', value: formatVisibility(hour.visibility, data.units.system) },
    { label: 'Dew point', value: temp(hour.dew_point) },
  ];
  return (
    <div className="space-y-4 px-2" data-testid={`hour-detail-${hour.ts}`}>
      <div className="flex items-center gap-3 rounded-xl p-4 border border-white/10 bg-white/5">
        <WeatherGlyph
          icon={hour.icon}
          isDay={hour.is_day == null ? true : Boolean(hour.is_day)}
          size={44}
          label={hour.label}
          moonPhase={moon}
        />
        <div className="min-w-0">
          <p className="text-sm text-slate-300">{formatClock(hour.ts, offset, use24h)}</p>
          <p className="text-2xl font-bold text-white">{round(hour.temp)}°</p>
          <p className="text-xs text-slate-300">{hour.label}</p>
        </div>
      </div>
      <Rows rows={rows} />
      <p className="flex flex-wrap items-center gap-x-1.5 gap-y-1 text-[11px] text-slate-400">
        <Umbrella size={11} aria-hidden="true" /> {Math.round(hour.precip_prob ?? 0)}% chance of precipitation
        <Droplets size={11} className="ml-2" aria-hidden="true" />{' '}
        {hour.humidity != null ? `${round(hour.humidity)}% humidity` : 'Humidity not reported'}
        {hour.snow != null && hour.snow > 0 && (
          <>
            <Snowflake size={11} className="ml-2" aria-hidden="true" /> Snow expected
          </>
        )}
      </p>
    </div>
  );
}

function sheetTitle(target: DetailTarget | null, data: WeatherResponse, use24h: boolean): string {
  if (!target) return '';
  if (target.kind === 'metric') return METRIC_TITLES[target.metric];
  if (target.kind === 'day') return dayFullLabel(target.day.date);
  return formatClock(target.hour.ts, data.utc_offset_seconds || 0, use24h);
}

export default function WeatherDetailSheet({
  target,
  onClose,
  data,
  use24h,
  sidePanel = false,
}: {
  target: DetailTarget | null;
  onClose: () => void;
  data: WeatherResponse;
  use24h: boolean;
  /** On tablet landscape and desktop the sheet opens as a side panel instead of a bottom sheet. */
  sidePanel?: boolean;
}) {
  const isOpen = target != null;
  const panelRef = useDialogFocus<HTMLDivElement>(isOpen && sidePanel, onClose);

  useEffect(() => {
    if (!isOpen || !sidePanel) return;
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = previous;
    };
  }, [isOpen, sidePanel]);

  if (!target) return null;

  const content = (
    <div className="space-y-4 px-2">
      {target.kind === 'metric' && <MetricSheet metric={target.metric} data={data} use24h={use24h} />}
      {target.kind === 'day' && (
        <DaySheet day={target.day} index={target.index} data={data} use24h={use24h} />
      )}
      {target.kind === 'hour' && <HourSheet hour={target.hour} data={data} use24h={use24h} />}
    </div>
  );

  if (sidePanel) {
    return (
      <>
        <div
          className="fixed inset-0 z-[60] bg-black/60 backdrop-blur-sm"
          onClick={onClose}
          aria-hidden="true"
        />
        <div
          ref={panelRef}
          className="fixed inset-y-0 right-0 z-[70] flex h-full w-full max-w-[440px] flex-col border-l border-white/10 bg-[var(--site-menu-a)] text-slate-200 shadow-2xl outline-none motion-safe:animate-[slide-in-right_220ms_ease-out]"
          role="dialog"
          aria-modal="true"
          aria-label={sheetTitle(target, data, use24h)}
          tabIndex={-1}
          data-testid="weather-detail-sheet"
        >
          <div className="flex shrink-0 items-center justify-between gap-3 px-4 pb-1 pt-3">
            <h2 className="truncate text-sm font-semibold text-white">{sheetTitle(target, data, use24h)}</h2>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close sheet"
              className="flex min-h-11 min-w-11 items-center justify-center rounded-lg text-slate-400 hover:bg-white/10 hover:text-white"
            >
              <X size={18} />
            </button>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto custom-scrollbar px-4 pb-6">{content}</div>
        </div>
      </>
    );
  }

  return (
    <BottomSheet
      open={true}
      onClose={onClose}
      title={sheetTitle(target, data, use24h)}
      testId="weather-detail-sheet"
    >
      {content}
    </BottomSheet>
  );
}
