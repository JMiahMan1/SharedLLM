import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useMutation, useQuery } from '@tanstack/react-query';
import { useAuth } from '../../context/AuthContext';
import { api } from '../../services/api';
import DetailPage from './DetailPage';
import EventTimeline from './EventTimeline';
import { formatCount } from '../../lib/healthMetrics';
import { formatDayLabel, localDay } from '../../lib/healthHub';
import type { HealthChallengeKind } from '../../types/api';

/**
 * Family challenge detail page: this week's family challenges, whether the
 * viewer can create one, and join / leave / create actions.
 */
export default function FamilyChallengeDetail() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const currentUsername = (user?.username || '').toLowerCase() || undefined;

  const [createKind, setCreateKind] = useState<HealthChallengeKind | null>(null);
  const [createTarget, setCreateTarget] = useState('');

  const weekQuery = useQuery({
    queryKey: ['health-challenges'],
    queryFn: () => api.getHealthChallenges(),
    staleTime: 5 * 60_000,
  });

  const createMutation = useMutation({
    mutationFn: (body: { kind: HealthChallengeKind; day: string; target_days: number }) =>
      api.createHealthChallenge(body),
    onSuccess: async () => {
      await weekQuery.refetch();
      setCreateKind(null);
      setCreateTarget('');
    },
  });
  const joinMutation = useMutation({
    mutationFn: (id: number) => api.joinHealthChallenge(id),
    onSuccess: async () => {
      await weekQuery.refetch();
    },
  });
  const leaveMutation = useMutation({
    mutationFn: (id: number) => api.leaveHealthChallenge(id),
    onSuccess: async () => {
      await weekQuery.refetch();
    },
  });

  const week = weekQuery.data ?? null;
  const challenges = week?.challenges ?? [];
  const canCreate = week?.can_create ?? false;
  const kinds = week?.kinds ?? [];

  return (
    <DetailPage
      title="Family challenge"
      rangeLabel="This week"
      onBack={() => navigate(-1)}
      testId="family-challenge-detail"
      aside={<EventTimeline userId={currentUsername} days={30} />}
    >
      <div className="space-y-4 sm:space-y-5">
        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="family-challenge-detail-week">
          <div className="flex items-start justify-between gap-3 sm:gap-4">
            <div className="min-w-0 flex-1">
              <p className="text-xs text-slate-400 uppercase tracking-wider font-semibold">Challenge week</p>
              <p className="text-xl font-bold text-white mt-0.5">
                {week?.week_start ? formatDayLabel(week.week_start) : '-'} -{' '}
                {week?.week_end ? formatDayLabel(week.week_end) : '-'}
              </p>
            </div>
            <div className="shrink-0 text-right hidden sm:block">
              <p className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Can create</p>
              <p className="text-sm font-medium text-white">{canCreate ? 'Yes' : 'No'}</p>
            </div>
          </div>
        </section>

        {/* Create a new challenge. */}
        {canCreate && (
          <section className="space-y-3" data-testid="family-challenge-detail-create">
            <div className="flex items-center justify-between gap-3">
              <h2 className="text-xs text-slate-400 uppercase tracking-wider font-semibold">Start a challenge</h2>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <select
                value={createKind ?? ''}
                onChange={(e) => setCreateKind((e.target.value || null) as HealthChallengeKind | null)}
                aria-label="Challenge"
                disabled={createMutation.isPending}
                data-testid="family-challenge-create-kind"
                className="glass-input px-3 py-2 text-base min-h-11 pointer-coarse:min-h-11 disabled:opacity-50"
              >
                <option value="">Choose a challenge</option>
                {kinds.map((kind) => (
                  <option key={kind.kind} value={kind.kind}>
                    {kind.title}
                  </option>
                ))}
              </select>
              <input
                type="number"
                min={1}
                value={createTarget}
                onChange={(e) => setCreateTarget(e.target.value)}
                aria-label="Target days"
                placeholder="Target days"
                disabled={createMutation.isPending}
                className="glass-input px-3 py-2 text-base min-h-11 pointer-coarse:min-h-11 disabled:opacity-50"
              />
            </div>
            <button
              type="button"
              onClick={() => {
                if (!createKind || !createTarget) return;
                createMutation.mutate({
                  kind: createKind,
                  day: localDay(),
                  target_days: Number(createTarget),
                });
              }}
              disabled={createMutation.isPending || !createKind || !createTarget}
              data-testid="family-challenge-create"
              className="glass-button px-4 py-3 text-xs font-semibold min-h-11 pointer-coarse:min-h-11 disabled:opacity-50"
            >
              {createMutation.isPending ? 'Creating...' : 'Create challenge'}
            </button>
          </section>
        )}

        {/* Challenges list. */}
        <section className="space-y-3" data-testid="family-challenge-detail-list">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-xs text-slate-400 uppercase tracking-wider font-semibold">Challenges</h2>
          </div>
          {challenges.length === 0 ? (
            <p data-testid="family-challenge-detail-none" className="text-xs text-slate-500">
              No challenges this week.
            </p>
          ) : (
            <div className="space-y-2" role="list" aria-label="Family challenges">
              {challenges.map((challenge) => (
                <article
                  key={challenge.id}
                  data-testid="family-challenge-detail-challenge"
                  className="flex items-start justify-between gap-3 px-3 py-2 rounded-xl border border-white/5 bg-white/[0.02]"
                >
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium text-white break-words [overflow-wrap:anywhere]" title={challenge.title}>
                      {challenge.title}
                    </p>
                    <p className="text-xs text-slate-500 break-words [overflow-wrap:anywhere]" title={challenge.detail}>
                      {challenge.detail}
                    </p>
                    <p className="mt-0.5 text-xs text-slate-400">
                      {formatCount(challenge.target_days)} {challenge.unit}{challenge.target_days === 1 ? '' : 's'} - {challenge.leaderboard.length} member{challenge.leaderboard.length === 1 ? '' : 's'}
                    </p>
                  </div>
                  <div className="flex items-end gap-2">
                    {challenge.joined ? (
                      <button
                        type="button"
                        onClick={() => leaveMutation.mutate(challenge.id)}
                        disabled={leaveMutation.isPending}
                        data-testid={`family-challenge-leave-${challenge.id}`}
                        className="glass-button px-3 py-2 text-xs font-semibold min-h-11 pointer-coarse:min-h-11 disabled:opacity-50"
                      >
                        Leave
                      </button>
                    ) : (
                      <button
                        type="button"
                        onClick={() => joinMutation.mutate(challenge.id)}
                        disabled={joinMutation.isPending}
                        data-testid={`family-challenge-join-${challenge.id}`}
                        className="glass-button px-3 py-2 text-xs font-semibold min-h-11 pointer-coarse:min-h-11 disabled:opacity-50"
                      >
                        Join
                      </button>
                    )}
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>

        {/* Leaderboard of the first challenge if any. */}
        {challenges.length > 0 && (
          <section className="space-y-3" data-testid="family-challenge-detail-leaderboard">
            <div className="flex items-center justify-between gap-3">
              <h2 className="text-xs text-slate-400 uppercase tracking-wider font-semibold">Standings</h2>
            </div>
            <div className="glass-panel rounded-2xl border border-white/5 p-3 sm:p-4">
              <ul className="space-y-1">
                {challenges[0].leaderboard.slice().sort((a, b) => b.count - a.count).map((standing) => (
                  <li
                    key={standing.user_id}
                    data-testid="family-challenge-detail-standing"
                    className="flex items-center justify-between px-2 py-1.5 text-xs"
                  >
                    <span className="break-words [overflow-wrap:anywhere]" title={standing.user_id}>{standing.user_id}</span>
                    <div className="flex items-center gap-1">
                      <span className="font-bold text-white">{formatCount(standing.count)}</span>
                      {standing.reached && <span className="text-emerald-300">reached</span>}
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          </section>
        )}
      </div>
    </DetailPage>
  );
}
