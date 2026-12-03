import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Moon } from 'lucide-react';
import { api } from '../../services/api';
import {
  formatMinutes,
  localDay,
  scoreTone,
  sleepWindowLabel,
} from '../../lib/healthHub';
import { healthSourceName } from '../../lib/healthSource';
import MetricCard from './MetricCard';

interface Props {
  onOpen?: () => void;
}

/** The dashboard Sleep card: last night's duration, score and how it felt. */
export default function SleepCard({ onOpen }: Props) {
  const day = useMemo(() => localDay(), []);
  const { data: summary, isLoading, isError } = useQuery({
    queryKey: ['health-summary', day],
    queryFn: () => api.getHealthSummary(day),
    staleTime: 60_000,
  });

  if (isLoading) return <div className="h-40 skeleton rounded-2xl" data-testid="sleep-card" aria-hidden />;

  const sleep = summary?.sleep;
  const last = sleep?.last_night ?? null;
  const score = sleep?.score ?? null;
  const tone = scoreTone(score?.score);
  const windowLabel = last ? sleepWindowLabel(last.bedtime, last.wake_time) : null;

  return (
    <MetricCard
      testId="sleep-card"
      title="Sleep"
      icon={Moon}
      value={last ? formatMinutes(last.duration_minutes) : 'Nothing logged'}
      caption={
        isError
          ? 'Sleep could not be loaded.'
          : last
            ? [score ? `${score.score}/100 ${score.label.toLowerCase()}` : null, windowLabel ?? (last.quality ? `Felt ${last.quality}/5` : 'Times not recorded')]
                .filter(Boolean)
                .join(', ')
            : sleep?.need_minutes
              ? `Your need is ${formatMinutes(sleep.need_minutes)}.`
              : 'Log last night to see the score.'
      }
      onOpen={onOpen}
      openLabel="Open sleep"
    >
      {last && (
        <div className="flex flex-wrap items-center gap-2 text-[11px]">
          {score && <span className={`font-semibold ${tone.text}`}>{score.label}</span>}
          <span className="text-slate-500">{healthSourceName(last.source)}</span>
          {last.quality ? <span className="text-slate-500">Felt {last.quality}/5</span> : null}
        </div>
      )}
    </MetricCard>
  );
}
