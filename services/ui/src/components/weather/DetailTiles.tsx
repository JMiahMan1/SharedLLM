import {
  ChevronRight,
  Droplets,
  Eye,
  Gauge,
  Leaf,
  Moon as MoonIcon,
  Sun,
  Sunrise,
  Umbrella,
  Wind,
} from 'lucide-react';
import type { WeatherResponse } from '../../lib/weather';
import { WeatherGlyph } from '../widgets/WeatherGlyph';
import SunArc from './SunArc';
import { moonForForecast } from './format';
import { metricInfo } from './metrics';
import type { MetricKey } from './types';

const TILE_ICON = {
  uv: Sun,
  wind: Wind,
  humidity: Droplets,
  pressure: Gauge,
  visibility: Eye,
  precip: Umbrella,
  aqi: Leaf,
  sun: Sunrise,
  moon: MoonIcon,
} satisfies Record<MetricKey, typeof Sun>;

/**
 * Short names for the narrow tile header. The full name stays in the tile's
 * accessible label, so nothing is lost to a device reader.
 */
const TILE_LABEL: Partial<Record<MetricKey, string>> = {
  precip: 'Precip',
  sun: 'Sun',
  aqi: 'Air quality',
};

/**
 * The detail grid: every reading that is not already in the hero, in two
 * columns on a phone and three once its own container is wide enough. Each
 * tile opens a plain-language detail sheet.
 */
export default function DetailTiles({
  data,
  nowTs,
  use24h,
  onOpen,
}: {
  data: WeatherResponse;
  nowTs: number;
  use24h: boolean;
  onOpen: (metric: MetricKey) => void;
}) {
  const hasAqi = data.aqi?.us_aqi != null;
  const metrics: MetricKey[] = ['uv', 'wind', 'humidity', 'pressure', 'visibility', 'precip'];
  if (hasAqi) metrics.push('aqi');
  metrics.push('sun', 'moon');

  const offset = data.utc_offset_seconds || 0;
  const today = data.daily[0];
  const moonPhase = moonForForecast(data);

  return (
    <section className="@container space-y-2" aria-label="Weather details" data-testid="weather-detail-tiles">
      <h2 className="px-1 text-xs font-black uppercase tracking-widest text-slate-400">Weather details</h2>
      <div className="grid grid-cols-2 gap-2.5 @[480px]:grid-cols-3">
        {metrics.map((key) => {
          const info = metricInfo(key, data, use24h);
          const Icon = TILE_ICON[key];
          const label = TILE_LABEL[key] ?? info.label;
          const missing = info.value === '-';
          return (
            <button
              key={key}
              type="button"
              onClick={() => onOpen(key)}
              aria-haspopup="dialog"
              aria-label={`${info.label} details`}
              data-testid={`tile-${key}`}
              className="glass-panel group flex min-h-[118px] w-full flex-col gap-1.5 rounded-2xl p-3 text-left transition-colors hover:border-sky-400/30 hover:bg-white/[0.06] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-400"
            >
              <span className="flex items-center justify-between gap-2">
                <span className="flex min-w-0 items-center gap-1.5 text-[10px] font-bold uppercase tracking-[0.12em] text-slate-400">
                  <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-md bg-sky-400/10 ring-1 ring-inset ring-sky-400/15">
                    <Icon size={12} className="text-sky-300" aria-hidden="true" />
                  </span>
                  <span className="truncate">{label}</span>
                </span>
                <ChevronRight
                  size={14}
                  className="shrink-0 text-slate-500 transition-transform group-hover:translate-x-0.5"
                  aria-hidden="true"
                />
              </span>

              {key === 'sun' ? (
                <span className="block flex-1 pt-0.5 text-white">
                  <SunArc
                    sunriseIso={today?.sunrise ?? null}
                    sunsetIso={today?.sunset ?? null}
                    nowTs={nowTs}
                    offsetSeconds={offset}
                    use24h={use24h}
                    labelClassName="text-[11px] text-slate-300"
                  />
                </span>
              ) : key === 'moon' ? (
                <span className="flex flex-1 items-center gap-2.5">
                  <WeatherGlyph
                    icon="clear"
                    isDay={false}
                    size={34}
                    moonPhase={moonPhase}
                    label={moonPhase?.phase ?? 'Moon phase'}
                  />
                  <span className="min-w-0">
                    <span className="block text-sm font-bold leading-tight text-white">{info.value}</span>
                    <span className="mt-0.5 block text-[11px] leading-snug text-slate-400">{info.sub}</span>
                  </span>
                </span>
              ) : missing ? (
                <span className="flex flex-1 items-center">
                  <span className="block text-sm font-semibold text-slate-300">Not reported</span>
                </span>
              ) : (
                <span className="block">
                  <span className="block break-words text-[22px] font-bold leading-none tracking-tight text-white tabular-nums">
                    {info.value}
                  </span>
                  <span className="mt-1 block text-[11px] leading-snug text-slate-400">{info.sub}</span>
                </span>
              )}

              <span className="mt-auto line-clamp-2 text-[11px] leading-snug text-slate-400">
                {key === 'sun' ? (missing ? info.sub : `${info.value} of daylight.`) : info.hint}
              </span>
            </button>
          );
        })}
      </div>
    </section>
  );
}
