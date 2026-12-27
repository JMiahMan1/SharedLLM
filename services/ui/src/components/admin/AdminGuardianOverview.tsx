import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, ShieldCheck } from 'lucide-react';
import { api } from '../../services/api';
import type { AdminGuardianMetric } from '../../types/api';

function hm(minutes: number | null | undefined): string {
  const value = Math.max(0, Math.round(Number(minutes) || 0));
  const hours = Math.floor(value / 60);
  const mins = value % 60;
  return hours ? `${hours}h ${mins ? `${mins}m` : ''}`.trim() : `${mins}m`;
}

function facts(child: AdminGuardianMetric): [string, string][] {
  return [
    ['Average use', hm(child.avg_used_min)],
    ['Limit', child.limit_min === null ? '-' : hm(child.limit_min)],
    ['Extra / day', hm(child.avg_extra_min)],
    ['Locks / day', String(child.locks_per_day)],
    ['Unlocks / week', String(child.unlocks_per_week)],
  ];
}

/**
 * Admin > People: every child's screen time in one compact list, for tuning
 * defaults across the household. Aggregate numbers only; the per-child
 * detail lives behind the same Guardian permissions.
 */
export default function AdminGuardianOverview() {
  const { data, isLoading, isError } = useQuery({
    queryKey: ['admin-guardian-metrics', 30],
    queryFn: () => api.getAdminGuardianMetrics(30),
    staleTime: 5 * 60_000,
    retry: false,
  });
  const children = data?.children ?? [];
  if (!isLoading && !isError && !children.length) return null;
  return (
    <div className="glass-panel min-w-0 space-y-2 rounded-2xl border border-white/10 p-4" data-testid="admin-guardian-overview">
      <div className="flex items-center gap-2.5">
        <ShieldCheck size={18} className="text-amber-300" aria-hidden />
        <div>
          <h2 className="text-sm font-semibold text-white">Screen time, last 30 days</h2>
          <p className="text-xs text-slate-400">Averages per child. Open a person above for the full picture.</p>
        </div>
      </div>
      {isLoading && <p className="text-xs text-slate-400">Loading...</p>}
      {isError && <p className="text-xs text-rose-300">The screen-time overview could not be loaded.</p>}
      {children.length > 0 && (
        <ul className="space-y-2">
          {children.map((child) => (
            <li key={child.username} className="border-t border-white/5 pt-2" data-testid={`admin-guardian-${child.username}`}>
              <p className="break-words text-sm font-semibold text-white">{child.name}</p>
              <dl className="mt-1 grid grid-cols-[repeat(auto-fit,minmax(8em,1fr))] gap-x-3 gap-y-1.5 text-xs">
                {facts(child).map(([label, value]) => (
                  <div key={label}>
                    <dt className="text-slate-400">{label}</dt>
                    <dd className="text-sm text-slate-200">{value}</dd>
                  </div>
                ))}
                <div>
                  <dt className="text-slate-400">Data</dt>
                  <dd className="text-sm">
                    {child.data_issue ? (
                      <span className="inline-flex items-center gap-1 text-rose-300" title={child.data_issue_days.join(', ')}>
                        <AlertTriangle size={12} aria-hidden /> missing
                      </span>
                    ) : (
                      <span className="text-emerald-300">ok</span>
                    )}
                  </dd>
                </div>
              </dl>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
