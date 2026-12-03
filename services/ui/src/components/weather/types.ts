import type { WeatherDay, WeatherHour } from '../../lib/weather';

/** The nine detail metrics the page can open. */
export type MetricKey =
  | 'uv'
  | 'wind'
  | 'humidity'
  | 'pressure'
  | 'visibility'
  | 'precip'
  | 'aqi'
  | 'sun'
  | 'moon';

/** One card in the 24-hour strip: an hour, or a sunrise/sunset marker. */
export type StripItem =
  | { kind: 'hour'; ts: number; hour: WeatherHour }
  | { kind: 'sun'; ts: number; event: 'sunrise' | 'sunset' };

/** What a detail sheet is showing. */
export type DetailTarget =
  | { kind: 'metric'; metric: MetricKey }
  | { kind: 'day'; day: WeatherDay; index: number }
  | { kind: 'hour'; hour: WeatherHour };
