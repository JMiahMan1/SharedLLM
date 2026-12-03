import {
  formatClock,
  parseLocalIsoTs,
  round,
  uvLevel,
  windCardinal,
  type WeatherResponse,
} from '../../lib/weather';
import { formatDaylight, formatVisibility } from './format';
import type { MetricKey } from './types';

export interface MetricInfo {
  label: string;
  value: string;
  sub: string;
  hint: string;
}

export function aqiCategory(aqi: number | null | undefined): string {
  if (aqi == null || !Number.isFinite(aqi)) return 'No reading';
  if (aqi <= 50) return 'Good';
  if (aqi <= 100) return 'Moderate';
  if (aqi <= 150) return 'Unhealthy for sensitive groups';
  if (aqi <= 200) return 'Unhealthy';
  if (aqi <= 300) return 'Very unhealthy';
  return 'Hazardous';
}

function uvAdvice(uv: number | null | undefined): string {
  if (uv == null || !Number.isFinite(uv)) return 'No UV reading yet.';
  if (uv < 3) return 'No protection needed.';
  if (uv < 6) return 'Cover up around midday.';
  if (uv < 8) return 'Hat and sunscreen.';
  if (uv < 11) return 'Extra care outside; seek shade.';
  return 'Avoid the sun at midday.';
}

function windAdvice(speed: number | null | undefined, system: string): string {
  if (speed == null || !Number.isFinite(speed)) return 'No wind reading yet.';
  const metric = system === 'metric';
  if (speed < (metric ? 12 : 8)) return 'Calm and still.';
  if (speed < (metric ? 25 : 16)) return 'A light breeze.';
  if (speed < (metric ? 40 : 25)) return 'Breezy; secure loose things.';
  return 'Strong wind; stay clear of trees.';
}

function humidityAdvice(dewPoint: number | null | undefined, system: string): string {
  if (dewPoint == null || !Number.isFinite(dewPoint)) return 'No dew point reading yet.';
  const metric = system === 'metric';
  if (dewPoint < (metric ? 10 : 50)) return 'Dry and comfortable.';
  if (dewPoint < (metric ? 16 : 60)) return 'Pleasant air.';
  if (dewPoint < (metric ? 18 : 65)) return 'A little sticky.';
  return 'Humid; the air feels heavy.';
}

function pressureAdvice(pressure: number | null | undefined): string {
  if (pressure == null || !Number.isFinite(pressure)) return 'No pressure reading yet.';
  if (pressure < 1000) return 'Low pressure; changeable weather.';
  if (pressure > 1025) return 'High pressure; settled weather.';
  return 'Around average.';
}

function visibilityAdvice(meters: number | null | undefined, system: string): string {
  if (meters == null || !Number.isFinite(meters)) return 'No visibility reading yet.';
  const metric = system === 'metric';
  if (meters >= (metric ? 10000 : 16093)) return 'Clear view.';
  if (meters >= (metric ? 4000 : 6437)) return 'A little hazy.';
  if (meters >= (metric ? 1000 : 1609)) return 'Poor visibility.';
  return 'Very poor visibility; take care driving.';
}

function daylightFor(data: WeatherResponse, index = 0): { sunrise: number | null; sunset: number | null; seconds: number | null } {
  const day = data.daily[index];
  if (!day) return { sunrise: null, sunset: null, seconds: null };
  const offset = data.utc_offset_seconds || 0;
  const sunrise = parseLocalIsoTs(day.sunrise, offset);
  const sunset = parseLocalIsoTs(day.sunset, offset);
  const seconds = day.daylight ?? (sunrise != null && sunset != null && sunset > sunrise ? sunset - sunrise : null);
  return { sunrise, sunset, seconds };
}

/** A tile's one-line picture of one metric. */
export function metricInfo(key: MetricKey, data: WeatherResponse, use24h: boolean): MetricInfo {
  const { current, units, daily } = data;
  const offset = data.utc_offset_seconds || 0;
  const today = daily[0];
  switch (key) {
    case 'uv': {
      const uv = current.uv ?? today?.uv_max ?? null;
      const level = uvLevel(uv);
      return {
        label: 'UV index',
        value: uv != null ? round(uv) : '-',
        sub: uv != null ? level.label : 'Not reported',
        hint: uvAdvice(uv),
      };
    }
    case 'wind': {
      const direction = windCardinal(current.wind_dir);
      return {
        label: 'Wind',
        value: `${round(current.wind)} ${units.wind}`,
        sub: `${direction ? `${direction} | ` : ''}Gusts ${round(current.gust)} ${units.wind}`,
        hint: windAdvice(current.wind, units.system),
      };
    }
    case 'humidity':
      return {
        label: 'Humidity',
        value: `${round(current.humidity)}%`,
        sub: `Dew point ${current.dew_point != null ? `${round(current.dew_point)}${units.temp}` : '-'}`,
        hint: humidityAdvice(current.dew_point, units.system),
      };
    case 'pressure':
      return {
        label: 'Pressure',
        value: current.pressure != null ? `${Math.round(current.pressure)} hPa` : '-',
        sub: current.pressure != null ? 'Surface pressure' : 'Not reported',
        hint: pressureAdvice(current.pressure),
      };
    case 'visibility':
      return {
        label: 'Visibility',
        value: formatVisibility(current.visibility, units.system),
        sub: current.visibility != null ? 'Clearance' : 'Not reported',
        hint: visibilityAdvice(current.visibility, units.system),
      };
    case 'precip':
      return {
        label: 'Precipitation',
        value: `${today?.precip != null ? today.precip.toFixed(2).replace(/\.00$/, '') : '0'} ${units.precip}`,
        sub: today?.precip_hours != null ? `${round(today.precip_hours)}h expected` : 'Today total',
        hint:
          today?.precip_prob != null
            ? `${Math.round(today.precip_prob)}% chance today.`
            : 'Chance and total for today.',
      };
    case 'aqi':
      return {
        label: 'Air quality',
        value: data.aqi?.us_aqi != null ? `${Math.round(data.aqi.us_aqi)} AQI` : '-',
        sub: data.aqi?.pm2_5 != null ? `PM2.5 ${data.aqi.pm2_5.toFixed(1)} ug/m3` : 'US AQI',
        hint: aqiCategory(data.aqi?.us_aqi),
      };
    case 'sun': {
      const { sunrise, sunset, seconds } = daylightFor(data);
      return {
        label: 'Sunrise and sunset',
        value: formatDaylight(seconds),
        sub:
          sunrise != null && sunset != null
            ? `${formatClock(sunrise, offset, use24h)} to ${formatClock(sunset, offset, use24h)}`
            : 'No sunrise or sunset for this day',
        hint: seconds != null ? `${formatDaylight(seconds)} of daylight` : 'Daylight',
      };
    }
    case 'moon': {
      const phase = today?.moon_phase || current.moon_phase || 'Moon';
      const illum = today?.moon_illumination ?? current.moon_illumination;
      const age = today?.moon_age_days ?? current.moon_age_days;
      return {
        label: 'Moon phase',
        value: phase,
        sub: illum != null ? `${Math.round(illum)}% lit` : 'Not reported',
        hint: age != null ? `Age ${age.toFixed(1)} days` : 'Tonight',
      };
    }
  }
}
