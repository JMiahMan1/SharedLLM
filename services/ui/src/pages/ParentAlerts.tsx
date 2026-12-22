import { type ReactNode, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, Clock, HelpCircle, Loader2, MoreHorizontal, Shield } from 'lucide-react';
import toast from 'react-hot-toast';
import { useAuth } from '../context/AuthContext';
import { api } from '../services/api';
import type { NoticeAction, TelemetryNotification } from '../types/api';
import { noticeHref } from '../lib/noticeLink';
import { relativeTime } from '../lib/wanderTrips';

export interface ParentAlert extends TelemetryNotification {
  category?: string;
}

const KIND_LABELS: Record<string, { label: string; icon: ReactNode; color: string }> = {
  sos: { label: 'SOS', icon: <AlertTriangle className="h-4 w-4" />, color: 'text-red-400' },
  screen_time_request: { label: 'Screen Time', icon: <Clock className="h-4 w-4" />, color: 'text-amber-400' },
  unlock_request: { label: 'Unlock', icon: <Shield className="h-4 w-4" />, color: 'text-blue-400' },
  chore_check: { label: 'Chore', icon: <HelpCircle className="h-4 w-4" />, color: 'text-green-400' },
  tamper: { label: 'Tamper', icon: <AlertTriangle className="h-4 w-4" />, color: 'text-orange-400' },
  crash: { label: 'Crash', icon: <AlertTriangle className="h-4 w-4" />, color: 'text-red-400' },
  talk: { label: 'Talk', icon: <HelpCircle className="h-4 w-4" />, color: 'text-purple-400' },
  screen_time_decision: { label: 'Time Decision', icon: <Clock className="h-4 w-4" />, color: 'text-amber-400' },
  unlock_decision: { label: 'Unlock Decision', icon: <Shield className="h-4 w-4" />, color: 'text-blue-400' },
  screen_time_bonus: { label: 'Bonus Time', icon: <Clock className="h-4 w-4" />, color: 'text-emerald-400' },
  family_safety: { label: 'Safety', icon: <Shield className="h-4 w-4" />, color: 'text-indigo-400' },
};

function kindInfo(kind: string) {
  return KIND_LABELS[kind] || { label: kind, icon: <MoreHorizontal className="h-4 w-4" />, color: 'text-slate-400' };
}

function formatAlertTime(iso: string) {
  try {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return iso;
    return date.toLocaleString(undefined, {
      month: 'short',
      day: 'numeric',
      hour: 'numeric',
      minute: '2-digit',
    });
  } catch {
    return iso;
  }
}

function alertChildName(alert: ParentAlert): string {
  const raw = alert.data?.person ?? alert.data?.username ?? alert.data?.child;
  return typeof raw === 'string' && raw.trim() ? raw.trim() : 'Family';
}

export default function ParentAlerts() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const parentUsername = user?.username || '';
  const [busyAction, setBusyAction] = useState<string | null>(null);

  const { data, isLoading, error, refetch } = useQuery<ParentAlert[]>({
    queryKey: ['parent-alerts', parentUsername],
    queryFn: async () => {
      const resp = await api.getParentAlerts(50);
      return resp.alerts || [];
    },
    enabled: Boolean(parentUsername),
    refetchInterval: 30_000,
    staleTime: 10_000,
  });

  const handleAction = async (alertId: string, idx: number, action: NoticeAction) => {
    if (action.type === 'view' && action.url) {
      if (action.url.startsWith('http://') || action.url.startsWith('https://')) {
        window.open(action.url, '_blank', 'noopener,noreferrer');
      } else {
        navigate(action.url);
      }
      return;
    }
    if (action.type === 'callback' && action.callback) {
      const key = `${alertId}:${idx}`;
      setBusyAction(key);
      try {
        const res = await api.pushAction(action.callback, action.params || {});
        toast.success(res.message || 'Done');
        void refetch();
      } catch {
        toast.error('Action failed');
      } finally {
        setBusyAction(null);
      }
    }
  };

  if (isLoading) {
    return (
      <div className="flex h-full items-center justify-center p-6">
        <Loader2 className="animate-spin text-indigo-500" size={28} aria-hidden />
        <span className="sr-only">Loading alerts...</span>
      </div>
    );
  }

  if (error) {
    return (
      <div className="mx-auto max-w-2xl p-4">
        <div className="rounded-2xl border border-rose-500/30 bg-rose-500/10 p-6 text-center">
          <p className="text-rose-300">Could not load alerts.</p>
          <button
            type="button"
            onClick={() => void refetch()}
            className="mt-4 min-h-11 rounded-xl bg-white/10 px-4 text-sm font-semibold text-white hover:bg-white/15"
          >
            Retry
          </button>
        </div>
      </div>
    );
  }

  const alerts = data || [];

  if (alerts.length === 0) {
    return (
      <div className="mx-auto max-w-2xl p-4">
        <div className="rounded-2xl border border-white/10 bg-white/[0.02] p-8 text-center">
          <Shield className="mx-auto mb-3 text-slate-500" size={32} aria-hidden />
          <h1 className="text-lg font-semibold text-white">No alerts</h1>
          <p className="mt-1 text-sm text-slate-400">
            When your children send SOS alerts, ask for screen time, or need approval, they will appear here.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-2xl space-y-3 p-4" data-testid="parent-alerts-page">
      <div className="flex items-center justify-between gap-2">
        <h1 className="text-xl font-bold text-white">Parent Alerts</h1>
        <span className="text-sm text-slate-400">
          {alerts.length} alert{alerts.length !== 1 ? 's' : ''}
        </span>
      </div>
      <div className="space-y-2">
        {alerts.map((alert) => {
          const info = kindInfo(alert.kind);
          const target = noticeHref(alert.data);
          const childName = alertChildName(alert);

          return (
            <div
              key={alert.id}
              data-testid="parent-alert-item"
              className="relative rounded-xl border border-white/10 bg-white/[0.03] p-4 transition-colors hover:bg-white/[0.05]"
            >
              <div className="flex items-start gap-3">
                <div
                  className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-white/5 ${info.color}`}
                >
                  {info.icon}
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-semibold text-white">{info.label}</span>
                      {alert.category && (
                        <span className="text-xs font-medium uppercase tracking-wider text-slate-400">
                          {alert.category}
                        </span>
                      )}
                    </div>
                    <span className="whitespace-nowrap text-xs text-slate-400">
                      {formatAlertTime(alert.created_at)}
                    </span>
                  </div>
                  <p className="mt-1 break-words text-sm font-medium text-white">{alert.title}</p>
                  {alert.body && (
                    <p className="mt-1 whitespace-pre-line break-words text-xs text-slate-300">
                      {alert.body}
                    </p>
                  )}
                  <p className="mt-1.5 text-xs text-slate-400">
                    <span className="font-medium">{childName}</span> | {relativeTime(alert.created_at)}
                  </p>
                  {alert.actions && alert.actions.length > 0 && (
                    <div className="mt-3 flex flex-wrap gap-2">
                      {alert.actions.map((action, idx) => {
                        const key = `${alert.id}:${idx}`;
                        return (
                          <button
                            key={key}
                            type="button"
                            disabled={busyAction === key}
                            onClick={() => void handleAction(alert.id, idx, action)}
                            className="min-h-10 rounded-lg border border-white/10 bg-white/5 px-3 py-1.5 text-xs font-medium text-white hover:bg-white/10 disabled:opacity-50"
                          >
                            {action.label}
                          </button>
                        );
                      })}
                    </div>
                  )}
                  {target && (!alert.actions || alert.actions.length === 0) && (
                    <button
                      type="button"
                      onClick={() => navigate(target)}
                      className="mt-3 inline-flex min-h-9 items-center gap-1.5 text-xs font-medium text-indigo-300 hover:text-indigo-200"
                    >
                      View details
                    </button>
                  )}
                </div>
              </div>
              {!alert.read && (
                <div className="absolute right-3 top-3 h-2 w-2 rounded-full bg-emerald-500" aria-label="Unread" />
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
