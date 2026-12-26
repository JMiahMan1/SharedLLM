import { useQuery } from '@tanstack/react-query';
import { Activity, AlertTriangle, Megaphone, RefreshCw, ServerCog, Timer, Zap } from 'lucide-react';
import { api } from '../../services/api';
import type { BreakerSnapshot, FailedAnnouncement, ParkedTimer } from '../../services/api';

/** One line of the readiness board: a service and its status. */
function ServiceRow({ name, status }: { name: string; status: string }) {
  return (
    <div className="glass-card flex items-center justify-between gap-4 p-3 overflow-hidden" data-testid="readiness-service">
      <span className="font-semibold text-white text-sm min-w-0 break-words [overflow-wrap:anywhere]">{name}</span>
      <span
        className={`text-xs font-black uppercase tracking-widest shrink-0 ${
          status === 'OK' ? 'text-emerald-300' : status === 'STARTING' ? 'text-yellow-300' : 'text-red-300'
        }`}
      >
        {status}
      </span>
    </div>
  );
}

function SectionError({ message }: { message?: string }) {
  if (!message) return null;
  return (
    <p className="flex items-start gap-2 text-xs text-amber-200" data-testid="section-error">
      <AlertTriangle size={14} className="mt-0.5 shrink-0" />
      <span className="break-words">{message}</span>
    </p>
  );
}

function AnnouncementRow({ item }: { item: FailedAnnouncement }) {
  return (
    <div className="glass-card p-4 overflow-hidden" data-testid="failed-announcement">
      <div className="flex items-start justify-between gap-4">
        <p className="font-semibold text-white text-sm break-words min-w-0">{item.message || '(no message recorded)'}</p>
        {item.emergency_bypass && (
          <span className="text-xs font-black uppercase tracking-widest text-red-300 shrink-0">Emergency</span>
        )}
      </div>
      <p className="mt-1.5 text-xs text-slate-400 break-words">
        {item.missed.length > 0 ? `Missed: ${item.missed.join(', ')}` : `Targets: ${item.targets.join(', ') || 'unknown'}`}
        {item.user ? ` - asked by ${item.user}` : ''}
        {item.room ? ` - ${item.room}` : ''}
      </p>
      <p className="mt-1.5 text-xs text-slate-500">
        Attempt {item.attempts + 1} scheduled
        {item.next_attempt ? ` for ${new Date(item.next_attempt).toLocaleString()}` : ''}
        {item.digest_sent ? ' - missed-rooms digest sent' : ''}
      </p>
    </div>
  );
}

function ParkedTimerRow({ item }: { item: ParkedTimer }) {
  return (
    <div className="glass-card p-4 overflow-hidden" data-testid="parked-timer">
      <div className="flex items-start justify-between gap-4">
        <p className="font-semibold text-white text-sm break-words min-w-0">{item.title || item.id}</p>
        <span className="text-xs font-black uppercase tracking-widest text-red-300 shrink-0">Parked</span>
      </div>
      <p className="mt-1.5 text-xs text-slate-400 break-words">
        {item.user_id ? `${item.user_id} - ` : ''}
        {item.attempts}/{item.max_attempts ?? '?'} attempts used
        {item.recurrence ? ` - ${item.recurrence}` : ''}
      </p>
      {item.last_error && <p className="mt-1.5 text-xs text-red-300 break-words">{item.last_error}</p>}
      {item.failed_at && (
        <p className="mt-1.5 text-xs text-slate-500">Failed {new Date(item.failed_at).toLocaleString()}</p>
      )}
    </div>
  );
}

function BreakerRow({ item }: { item: BreakerSnapshot }) {
  const stateClass =
    item.state === 'closed' ? 'text-emerald-300' : item.state === 'half_open' ? 'text-yellow-300' : 'text-red-300';
  return (
    <div className="glass-card flex items-center justify-between gap-4 p-3 overflow-hidden" data-testid="breaker">
      <span className="font-semibold text-white text-sm font-mono min-w-0 break-words [overflow-wrap:anywhere]">{item.name}</span>
      <span className={`text-xs font-black uppercase tracking-widest shrink-0 ${stateClass}`}>
        {item.state} - {item.failures}/{item.fail_max}
      </span>
    </div>
  );
}

/**
 * The combined audit/health view (Admin > Audit & Health): the readiness
 * board, announcements stuck in the outbox, timers automation parked, the
 * gateway's circuit breakers and the newest audit events, from one endpoint
 * (GET /api/admin/health-overview). Read-only: every section says what it
 * could not read instead of hiding the rest of the view.
 */
export default function HealthOverviewPanel() {
  const { data: overview, isError, isLoading, refetch, isFetching } = useQuery({
    queryKey: ['admin-health-overview'],
    queryFn: () => api.getHealthOverview(),
    refetchInterval: 15000,
  });

  const errors = overview?.errors ?? {};
  const readinessServices = Object.entries(overview?.readiness?.services ?? {});
  const readinessStatus = overview?.readiness?.status;

  return (
    <section className="space-y-6" data-testid="health-overview-panel">
      <div className="glass-panel p-4 sm:p-6">
        <div className="mb-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
          <div>
            <h3 className="flex items-center gap-3 text-xl font-bold text-white">
              <ServerCog size={20} className="text-emerald-400" />
              Audit &amp; Health Overview
            </h3>
            <p className="mt-1 text-sm text-slate-400">
              What is up, what did not get delivered, and what is broken, in one view.
            </p>
          </div>
          <div className="flex items-center gap-3">
            {readinessStatus && (
              <span
                className={`text-xs font-black uppercase tracking-widest ${
                  readinessStatus === 'READY' ? 'text-emerald-300' : 'text-red-300'
                }`}
                data-testid="overview-status"
              >
                {readinessStatus}
              </span>
            )}
            <button
              type="button"
              onClick={() => refetch()}
              className="glass-button min-h-11 rounded-xl px-4 text-xs font-black uppercase tracking-widest inline-flex items-center gap-2"
              data-testid="overview-refresh"
            >
              <RefreshCw size={14} className={isFetching ? 'animate-spin' : ''} />
              Refresh
            </button>
          </div>
        </div>
        {isError ? (
          <p className="text-sm text-amber-200">Could not read the health overview just now.</p>
        ) : isLoading ? (
          <p className="text-sm text-slate-400">Checking...</p>
        ) : overview?.generated_at ? (
          <p className="text-xs text-slate-500">As of {new Date(overview.generated_at).toLocaleString()}</p>
        ) : null}
      </div>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
        <div className="glass-panel p-4 sm:p-6">
          <h4 className="mb-4 flex items-center gap-2 text-sm font-black uppercase tracking-widest text-slate-300">
            <ServerCog size={16} className="text-emerald-300" />
            Readiness board
          </h4>
          <SectionError message={errors.readiness} />
          {readinessServices.length === 0 && !errors.readiness ? (
            <p className="text-sm text-slate-400">No service has reported yet.</p>
          ) : (
            <div className="space-y-2 max-h-80 overflow-y-auto pr-1" data-testid="readiness-board">
              {readinessServices.map(([name, status]) => (
                <ServiceRow key={name} name={name} status={status} />
              ))}
            </div>
          )}
          {overview?.readiness?.inventory?.source && overview.readiness.inventory.source !== 'control_plane' && (
            <p className="mt-3 text-xs text-amber-200">
              Service list is {overview.readiness.inventory.source}
              {overview.readiness.inventory.error ? `: ${overview.readiness.inventory.error}` : '.'}
            </p>
          )}
          {overview?.readiness?.config && (
            <p className="mt-3 text-xs text-slate-400" data-testid="config-summary">
              Config: {overview.readiness.config.summary || (overview.readiness.config.degraded ? 'degraded' : 'checked')}
            </p>
          )}
        </div>

        <div className="glass-panel p-4 sm:p-6">
          <h4 className="mb-4 flex items-center gap-2 text-sm font-black uppercase tracking-widest text-slate-300">
            <Zap size={16} className="text-yellow-300" />
            Circuit breakers
          </h4>
          {overview?.breakers?.length ? (
            <div className="space-y-2 max-h-80 overflow-y-auto pr-1" data-testid="breakers">
              {overview.breakers.map((breaker) => (
                <BreakerRow key={breaker.name} item={breaker} />
              ))}
            </div>
          ) : (
            <p className="text-sm text-slate-400">No outbound breakers in this gateway process yet.</p>
          )}
        </div>

        <div className="glass-panel p-4 sm:p-6">
          <h4 className="mb-4 flex items-center gap-2 text-sm font-black uppercase tracking-widest text-slate-300">
            <Megaphone size={16} className="text-orange-300" />
            Failed announcements
          </h4>
          <SectionError message={errors.announcements} />
          {overview?.failed_announcements?.length ? (
            <div className="space-y-2 max-h-80 overflow-y-auto pr-1" data-testid="failed-announcements">
              {overview.failed_announcements.map((item) => (
                <AnnouncementRow key={item.announce_id} item={item} />
              ))}
            </div>
          ) : (
            !errors.announcements && (
              <p className="text-sm text-slate-400">No announcements are waiting for a retry.</p>
            )
          )}
        </div>

        <div className="glass-panel p-4 sm:p-6">
          <h4 className="mb-4 flex items-center gap-2 text-sm font-black uppercase tracking-widest text-slate-300">
            <Timer size={16} className="text-cyan-300" />
            Parked timers
          </h4>
          <SectionError message={errors.parked_timers} />
          {overview?.parked_timers?.length ? (
            <div className="space-y-2 max-h-80 overflow-y-auto pr-1" data-testid="parked-timers">
              {overview.parked_timers.map((item) => (
                <ParkedTimerRow key={item.id} item={item} />
              ))}
            </div>
          ) : (
            !errors.parked_timers && (
              <p className="text-sm text-slate-400">No timer has been parked.</p>
            )
          )}
        </div>
      </div>

      <div className="glass-panel p-4 sm:p-6">
        <h4 className="mb-4 flex items-center gap-2 text-sm font-black uppercase tracking-widest text-slate-300">
          <Activity size={16} className="text-emerald-300" />
          Recent audit events
        </h4>
        <SectionError message={errors.audit} />
        {overview?.audit_events?.length ? (
          <div className="space-y-2 max-h-96 overflow-y-auto pr-1" data-testid="audit-events">
            {overview.audit_events.map((event, index) => {
              const context = (event.context ?? {}) as Record<string, unknown>;
              const who = typeof context.user === 'string' ? context.user : event.service;
              const what = typeof context.event === 'string' ? context.event : event.message;
              return (
                <div key={`${event.timestamp}-${index}`} className="glass-card p-3 overflow-hidden" data-testid="audit-event">
                  <div className="flex items-center justify-between gap-4">
                    <p className="font-semibold text-white text-sm min-w-0 break-words [overflow-wrap:anywhere]">{what}</p>
                    <span className="text-xs font-black uppercase tracking-widest text-slate-400 shrink-0">
                      {who}
                    </span>
                  </div>
                  {typeof context.event === 'string' && (
                    <p className="mt-1 text-xs text-slate-400 break-words">{event.message}</p>
                  )}
                  <p className="mt-1.5 text-xs text-slate-500">
                    {event.timestamp ? new Date(event.timestamp).toLocaleString() : ''} - {event.service}
                  </p>
                </div>
              );
            })}
          </div>
        ) : (
          !errors.audit && (
            <p className="text-sm text-slate-400">No audit events yet.</p>
          )
        )}
      </div>
    </section>
  );
}
