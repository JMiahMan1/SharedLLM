import { useQuery } from '@tanstack/react-query';
import { Bar, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { Gauge, Lightbulb, Sparkles } from 'lucide-react';
import { api } from '../../services/api';
import { errorText } from '../../lib/errorText';
import { appName } from '../../lib/phoneUsageFormat';
import MemberCard from '../member/MemberCard';
import { metricRows } from './timeMetrics';
import type { GuardianInsights, GuardianInsight } from '../../types/api';

const MUTED = '#94a3b8';
const USED = '#f59e0b';
const EXTRA = '#38bdf8';
const LIMIT = '#e2e8f0';

function hm(minutes: number | null | undefined): string {
  const value = Math.max(0, Math.round(Number(minutes) || 0));
  const hours = Math.floor(value / 60);
  const mins = value % 60;
  return hours ? `${hours}h ${mins ? `${mins}m` : ''}`.trim() : `${mins}m`;
}

function Chips({ history }: { history: GuardianInsights }) {
  const { summary, days } = history;
  const chips = [
    `Used ${hm(summary.avg_used_min)} a day on average`,
    `Extra ${hm(summary.avg_extra_min)} a day (${hm(summary.extra_min)} over ${days} days)`,
  ];
  if (summary.approval_rate !== null) chips.push(`${Math.round(summary.approval_rate * 100)}% of asks approved`);
  if (summary.requests_expired) chips.push(`${summary.requests_expired} left unanswered`);
  if (summary.extra_used_min) chips.push(`${hm(summary.extra_used_min)} of extra time actually used`);
  return (
    <div className="flex min-w-0 flex-wrap gap-1.5" data-testid="time-metrics-chips">
      {chips.map((chip) => (
        <span key={chip} className="max-w-full break-words rounded-full border border-white/10 bg-white/[0.04] px-2.5 py-1 text-[11px] text-slate-300">
          {chip}
        </span>
      ))}
    </div>
  );
}

function MetricChart({ history }: { history: GuardianInsights }) {
  const rows = metricRows(history.daily);
  const title = `Screen time used, extra time granted and the daily limit, the last ${history.days} days`;
  return (
    <figure className="space-y-2" data-testid="time-metrics-chart">
      <div style={{ height: 170 }} role="img" aria-label={title}>
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={rows} margin={{ top: 8, right: 4, bottom: 0, left: 0 }} barCategoryGap="24%">
            <CartesianGrid vertical={false} stroke="rgba(148,163,184,0.10)" />
            <XAxis dataKey="label" tick={{ fill: MUTED, fontSize: 10 }} axisLine={false} tickLine={false} interval="equidistantPreserveStart" minTickGap={6} />
            <YAxis tick={{ fill: MUTED, fontSize: 10 }} axisLine={false} tickLine={false} width={34} tickFormatter={(v) => `${v}m`} />
            <Tooltip
              cursor={{ fill: 'rgba(148,163,184,0.08)' }}
              content={({ active, payload, label }) => {
                if (!active || !payload?.length) return null;
                return (
                  <div className="rounded-lg border border-white/10 bg-slate-900/95 px-2 py-1 text-[11px] text-slate-100">
                    <p className="font-semibold">{label}</p>
                    {payload.filter((p) => p.value !== null).map((p) => (
                      <p key={String(p.dataKey)}>{p.name}: {hm(Number(p.value))}</p>
                    ))}
                  </div>
                );
              }}
            />
            <Bar dataKey="used" name="Used" stackId="time" fill={USED} isAnimationActive={false} />
            <Bar dataKey="extra" name="Extra given" stackId="time" fill={EXTRA} isAnimationActive={false} />
            <Line type="stepAfter" dataKey="limit" name="Daily limit" stroke={LIMIT} strokeWidth={2} strokeDasharray="4 3" dot={false} isAnimationActive={false} />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <figcaption className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-slate-400">
        <span className="inline-flex items-center gap-1.5"><span className="h-2 w-2 rounded-sm" style={{ background: USED }} aria-hidden />Used</span>
        <span className="inline-flex items-center gap-1.5"><span className="h-2 w-2 rounded-sm" style={{ background: EXTRA }} aria-hidden />Extra given</span>
        <span className="inline-flex items-center gap-1.5"><span className="h-0.5 w-3" style={{ background: LIMIT }} aria-hidden />Daily limit</span>
      </figcaption>
    </figure>
  );
}

function InsightRow({ insight, onApply }: { insight: GuardianInsight; onApply?: (minutes: number) => void }) {
  const packageName = typeof insight.numbers.package === 'string' ? insight.numbers.package : '';
  const label = (text: string) => packageName ? text.split(packageName).join(appName(packageName)) : text;
  const tone = insight.tone === 'rose'
    ? 'border-rose-400/25 bg-rose-400/[0.06]'
    : insight.tone === 'amber'
      ? 'border-amber-400/25 bg-amber-400/[0.06]'
      : 'border-white/10 bg-white/[0.03]';
  return (
    <li className={`min-w-0 rounded-xl border px-3 py-2 ${tone}`} data-testid={`insight-${insight.id}`}>
      <p className="flex items-start gap-1.5 text-xs font-semibold text-slate-100">
        <Lightbulb size={13} className="mt-0.5 shrink-0 text-amber-300" aria-hidden />
        <span className="min-w-0 break-words">{label(insight.title)}</span>
      </p>
      <p className="mt-1 break-words text-[11px] leading-relaxed text-slate-400">{label(insight.detail)}</p>
      {insight.action?.type === 'limit' && onApply && (
        <button
          type="button"
          onClick={() => onApply(insight.action!.minutes)}
          className="mt-2 min-h-8 rounded-lg border border-amber-300/30 bg-amber-300/10 px-2.5 text-[11px] font-semibold text-amber-100 hover:bg-amber-300/20 pointer-coarse:min-h-10"
          data-testid={`apply-${insight.id}`}
        >
          Use {hm(insight.action.minutes)} (review & save)
        </button>
      )}
    </li>
  );
}

export default function TimeLimitsCard({
  username,
  name,
  onApplyLimit,
}: {
  username: string;
  name: string;
  onApplyLimit?: (minutes: number) => void;
}) {
  const { data, isLoading, isError, error } = useQuery({
    queryKey: ['guardian-insights', username, 14],
    queryFn: () => api.getGuardianInsights(username, 14),
    staleTime: 60_000,
  });
  return (
    <MemberCard
      title="Time & limits"
      icon={Gauge}
      tone="amber"
      testId="time-metrics-card"
      wide
      aside={data ? `${hm(data.summary.avg_used_min)} a day` : undefined}
      isLoading={isLoading}
      error={isError ? errorText(error, 'Could not load screen-time metrics') : null}
      empty={!isLoading && !isError && !data?.daily.length ? 'No screen time has been measured yet.' : null}
    >
      {data && (
        <div className="space-y-3">
          <Chips history={data} />
          <MetricChart history={data} />
          <div>
            <p className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-400">
              <Sparkles size={12} aria-hidden /> Suggestions
            </p>
            {data.insights.length ? (
              <ul className="mt-1.5 space-y-1.5" data-testid="time-insights">
                {data.insights.map((insight) => (
                  <InsightRow key={insight.id} insight={insight} onApply={onApplyLimit} />
                ))}
              </ul>
            ) : (
              <p className="mt-1 text-[11px] text-slate-400" data-testid="time-insights-empty">
                Nothing stands out in {name}&rsquo;s screen time. The settings look like a good fit.
              </p>
            )}
          </div>
        </div>
      )}
    </MemberCard>
  );
}
