import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, ShieldCheck } from 'lucide-react';
import { api } from '../../services/api';

function hm(minutes: number | null | undefined): string {
  const value = Math.max(0, Math.round(Number(minutes) || 0));
  const hours = Math.floor(value / 60);
  const mins = value % 60;
  return hours ? `${hours}h ${mins ? `${mins}m` : ''}`.trim() : `${mins}m`;
}

/**
 * Admin > People: every child's screen time in one compact table, for tuning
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
          <p className="text-[11px] text-slate-400">Averages per child. Open a person above for the full picture.</p>
        </div>
      </div>
      {isLoading && <p className="text-xs text-slate-400">Loading...</p>}
      {isError && <p className="text-xs text-rose-300">The screen-time overview could not be loaded.</p>}
      {children.length > 0 && (
        <div className="-mx-1 overflow-x-auto px-1">
          <table className="w-full min-w-[38rem] border-collapse text-left text-xs">
            <thead>
              <tr className="text-[10px] uppercase tracking-wide text-slate-400">
                <th className="py-1.5 pr-3 font-medium">Child</th>
                <th className="py-1.5 pr-3 font-medium">Average use</th>
                <th className="py-1.5 pr-3 font-medium">Limit</th>
                <th className="py-1.5 pr-3 font-medium">Extra / day</th>
                <th className="py-1.5 pr-3 font-medium">Locks / day</th>
                <th className="py-1.5 pr-3 font-medium">Unlocks / week</th>
                <th className="py-1.5 font-medium">Data</th>
              </tr>
            </thead>
            <tbody>
              {children.map((child) => (
                <tr key={child.username} className="border-t border-white/5 text-slate-200" data-testid={`admin-guardian-${child.username}`}>
                  <td className="py-1.5 pr-3 font-semibold text-white">{child.name}</td>
                  <td className="py-1.5 pr-3">{hm(child.avg_used_min)}</td>
                  <td className="py-1.5 pr-3">{child.limit_min === null ? '-' : hm(child.limit_min)}</td>
                  <td className="py-1.5 pr-3">{hm(child.avg_extra_min)}</td>
                  <td className="py-1.5 pr-3">{child.locks_per_day}</td>
                  <td className="py-1.5 pr-3">{child.unlocks_per_week}</td>
                  <td className="py-1.5">
                    {child.data_issue ? (
                      <span className="inline-flex items-center gap-1 text-rose-300" title={child.data_issue_days.join(', ')}>
                        <AlertTriangle size={12} aria-hidden /> missing
                      </span>
                    ) : (
                      <span className="text-emerald-300">ok</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
