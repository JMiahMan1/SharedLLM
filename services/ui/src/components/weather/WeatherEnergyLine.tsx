import { useQuery } from '@tanstack/react-query';
import { Zap } from 'lucide-react';
import { api } from '../../services/api';
import { dayLabel, round } from '../../lib/weather';

/**
 * Admins only: how the weather is driving the household's energy use, from
 * the same endpoint as the tall dashboard widget. Absent when the household
 * has no meter data yet, so the page simply ends at the detail grid.
 */
export default function WeatherEnergyLine() {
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
      <section className="glass-panel rounded-2xl p-4" aria-label="Weather and energy" data-testid="weather-energy">
        <h2 className="flex items-center gap-1.5 text-[11px] font-black uppercase tracking-widest text-slate-400">
          <Zap size={12} aria-hidden="true" /> Weather and energy
        </h2>
        <p className="mt-1 text-xs text-slate-400">
          Weather and energy are being recorded; a summary appears after the first full day.
        </p>
      </section>
    );
  }
  return (
    <section className="glass-panel space-y-1.5 rounded-2xl p-4" aria-label="Weather and energy" data-testid="weather-energy">
      <h2 className="flex items-center gap-1.5 text-[11px] font-black uppercase tracking-widest text-slate-400">
        <Zap size={12} aria-hidden="true" /> Weather and energy
      </h2>
      {data.insights.map((line) => (
        <p key={line} className="text-xs text-slate-300">{line}</p>
      ))}
      {next.length > 0 && (
        <p className="text-xs text-slate-400">
          Expected:{' '}
          {next.map((day, index) => `${dayLabel(day.date, index + 1)} ~${round(day.kwh)} kWh`).join(' | ')}
        </p>
      )}
    </section>
  );
}
