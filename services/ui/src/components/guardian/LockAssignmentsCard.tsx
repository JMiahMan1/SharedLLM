import { useQuery } from '@tanstack/react-query';
import { isAxiosError } from 'axios';
import { Lock } from 'lucide-react';
import { api, serverMessage } from '../../services/api';
import type { EntityProtection } from '../../types/api';

/** One active entity lock: the entity, who still holds it (the permit list),
 * the area it lives in, and its status. Rows stack on phones and sit side by
 * side on wider screens; every control is a 44 px touch target. */
function LockRow({ lock }: { lock: EntityProtection }) {
  const holders = lock.permitted_usernames.length
    ? lock.permitted_usernames.map((u) => `@${u}`).join(', ')
    : 'Admins and the default user only';
  return (
    <div className="glass-card flex flex-wrap items-center justify-between gap-3 p-3 sm:p-4 pointer-coarse:min-h-11">
      <div className="min-w-0 flex-1">
        <p className="font-mono text-sm text-white break-words [overflow-wrap:anywhere]" title={lock.entity_id}>
          {lock.entity_id}
        </p>
        <div className="mt-1 flex flex-wrap gap-1.5 text-xs text-slate-400">
          <span>{holders}</span>
          <span aria-hidden>|</span>
          <span>{lock.area_id || 'no area'}</span>
        </div>
      </div>
      <span className="shrink-0 rounded-xl border border-emerald-400/30 bg-emerald-400/10 px-2.5 py-0.5 text-xs font-semibold text-emerald-200">
        Locked
      </span>
    </div>
  );
}

export default function LockAssignmentsCard({ name }: { username: string; name: string }) {
  const { data: locks = [], isPending, error, refetch } = useQuery<EntityProtection[]>({
    queryKey: ['entity-lock-assignments'],
    queryFn: () => api.getEntityProtections(),
    retry: false,
    staleTime: 10 * 60 * 1000,
  });

  if (isPending) {
    return (
      <section className="glass-panel rounded-2xl border border-white/10 p-3.5 sm:p-4" aria-label={`Entity locks for ${name}`} data-testid="guardian-entity-locks">
        <h3 className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-white mb-3">
          <Lock size={14} className="text-emerald-300" aria-hidden />
          Entity locks
        </h3>
        <div className="space-y-2.5" aria-hidden>
          <div className="h-10 w-1/2 animate-pulse rounded-lg bg-white/5" />
          <div className="h-10 w-3/4 animate-pulse rounded-lg bg-white/5" />
          <div className="h-10 w-2/3 animate-pulse rounded-lg bg-white/5" />
        </div>
      </section>
    );
  }

  if (error) {
    // The server's own words when it gave any (identity's "detail"), the
    // browser's otherwise ("Network Error" when identity is down entirely).
    const detail = (isAxiosError(error) ? serverMessage(error.response?.data) : null)
      ?? (error instanceof Error ? error.message : 'unknown error');
    return (
      <section className="glass-panel rounded-2xl border border-white/10 p-3.5 sm:p-4" aria-label={`Entity locks for ${name}`} data-testid="guardian-entity-locks">
        <h3 className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-white mb-3">
          <Lock size={14} className="text-emerald-300" aria-hidden />
          Entity locks
        </h3>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-sm text-amber-300" role="alert">
            The entity locks could not be loaded. {detail}
          </p>
          <button
            type="button"
            onClick={() => void refetch()}
            disabled={false}
            className="glass-button min-h-11 rounded-xl px-4 text-xs font-semibold text-white pointer-coarse:min-h-11"
          >
            Try again
          </button>
        </div>
      </section>
    );
  }

  return (
    <section className="glass-panel rounded-2xl border border-white/10 p-3.5 sm:p-4" aria-label={`Entity locks for ${name}`} data-testid="guardian-entity-locks">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-white">
            <Lock size={14} className="text-emerald-300" aria-hidden />
            Entity locks
          </h3>
          <p className="mt-0.5 text-xs text-slate-400">
            Home Assistant entities locked to admins and the users named on their permit list.
          </p>
        </div>
      </div>
      <div className="space-y-2">
        {locks.length > 0 ? (
          locks.map((lock) => <LockRow key={lock.entity_id} lock={lock} />)
        ) : (
          <p className="text-xs text-slate-500">No active entity locks.</p>
        )}
      </div>
    </section>
  );
}
