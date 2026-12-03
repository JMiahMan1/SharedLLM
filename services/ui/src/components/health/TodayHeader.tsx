import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ChevronRight, Share2, Sparkles } from 'lucide-react';
import { api } from '../../services/api';
import { formatDayLabel, localDay } from '../../lib/healthHub';
import { stepsSummary } from '../../lib/healthMetrics';
import { pedometerQueryOptions, stepsQueryKey } from '../../lib/healthQueries';
import { healthDayLines, healthDayShareText } from '../../lib/healthShare';
import ShareToChatSheet from '../bible/ShareToChatSheet';
import type { HealthTab } from './HealthTabs';

interface Props {
  onNavigate: (tab: HealthTab) => void;
}

/**
 * The small strip above the dashboard: the day, sharing it to chat, and the
 * profile prompt when the person has not set one up. These are actions about
 * the whole day, not a single metric, so they sit outside the cards.
 */
export default function TodayHeader({ onNavigate }: Props) {
  const day = useMemo(() => localDay(), []);
  const [sharing, setSharing] = useState(false);
  const { data: summary } = useQuery({
    queryKey: ['health-summary', day],
    queryFn: () => api.getHealthSummary(day),
    staleTime: 60_000,
  });
  const { data: stepsData } = useQuery({
    queryKey: stepsQueryKey(),
    queryFn: () => api.getDailySteps(undefined, 7),
    ...pedometerQueryOptions,
  });
  const steps = stepsSummary(stepsData);

  return (
    <div className="space-y-3 sm:space-y-4">
      <div className="flex items-center justify-between gap-2 px-1">
        <p className="text-[11px] text-slate-500">{formatDayLabel(day)}</p>
        {summary && (
          <button
            type="button"
            onClick={() => setSharing(true)}
            data-testid="share-my-day"
            className="flex min-h-11 items-center gap-1.5 rounded-xl px-2 text-[11px] font-semibold text-purple-300 hover:text-white"
          >
            <Share2 size={13} /> Share my day
          </button>
        )}
      </div>

      {summary && !summary.profile.exists && (
        <button
          type="button"
          onClick={() => onNavigate('health')}
          data-testid="health-profile-prompt"
          className="glass-panel flex w-full items-center gap-3 rounded-2xl border border-purple-500/20 bg-purple-500/[0.06] p-4 text-left"
        >
          <Sparkles className="shrink-0 text-purple-300" size={20} />
          <span className="min-w-0 flex-1">
            <span className="block text-sm font-semibold text-white">Set up your health profile</span>
            <span className="mt-0.5 block text-xs text-slate-400">
              Age, height and sex turn sleep and food logs into a range that fits you. Nothing is guessed until you do.
            </span>
          </span>
          <ChevronRight className="shrink-0 text-slate-500" size={18} />
        </button>
      )}

      {sharing && summary && (
        <ShareToChatSheet
          reference="My day"
          text={healthDayLines({ summary, steps: steps.hasData ? steps.today : null }).join(' | ') || 'Just getting started today.'}
          heading="Share your day to chat"
          previewIcon="💚"
          buildMessage={(note) => healthDayShareText({ summary, steps: steps.hasData ? steps.today : null }, note)}
          onClose={() => setSharing(false)}
        />
      )}
    </div>
  );
}
