import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, CheckCircle2, CircleHelp, RefreshCw, WifiOff } from 'lucide-react';
import { errorText } from '../../lib/errorText';
import { ago } from '../../lib/hardware';
import {
  SEVERITY_TEXT, SEVERITY_TONE, getHassmicHealth, hassmicHealthKey, refreshHassmicHealth, restartCountsText,
  type HassmicHealth,
} from '../../lib/hassmicHealth';

const CARD = 'rounded-2xl border border-white/10 bg-white/[0.03]';
const BTN = 'inline-flex min-h-9 items-center justify-center gap-1.5 rounded-xl border border-white/10 bg-white/[0.04] px-2.5 text-xs text-slate-200 hover:bg-white/10 disabled:opacity-50';

const ICON = { ok: CheckCircle2, degraded: AlertTriangle, offline: WifiOff, unknown: CircleHelp } as const;

function Line({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex min-w-0 gap-2 text-xs">
      <dt className="w-32 shrink-0 text-slate-500">{label}</dt>
      <dd className="min-w-0 break-words text-slate-200">{children}</dd>
    </div>
  );
}

/** "Yes" / "No" / "not known yet" for a three-state fact. */
function yesNo(value: boolean | null | undefined): string {
  return value === true ? 'Yes' : value === false ? 'No' : 'Not known yet';
}

function modelsText(wake: HassmicHealth['wake']): string {
  const installed = wake?.installed_models ?? [];
  const missing = wake?.missing_models ?? [];
  const parts: string[] = [];
  if (installed.length) parts.push(installed.join(', '));
  else parts.push('none installed');
  if (missing.length) parts.push(`wanted but missing: ${missing.join(', ')}`);
  return parts.join(' | ');
}

/**
 * A hassmic Echo's health, as HomeHub's own snapshot (services/homehub/hassmic_health.py): the status, why it
 * is not ok, reachability, wake engine, models and sensitivity, arbitration and the settings login, the
 * microphone, restarts and OTA state, and a bounded list of recent errors. The snapshot costs no network work,
 * so it is read once per device and again only when somebody presses refresh or the device page reloads.
 */
export default function HassmicHealthSection({ deviceId }: { deviceId: string }) {
  const qc = useQueryClient();
  const key = hassmicHealthKey(deviceId);
  const health = useQuery({
    queryKey: key,
    queryFn: () => getHassmicHealth(deviceId),
    retry: false,
    staleTime: 30_000,
  });
  const [refreshing, setRefreshing] = useState(false);
  const [refreshError, setRefreshError] = useState<string | null>(null);

  const snap = health.data;
  if (snap && !snap.supported) return null;

  // Asks the hub to reconcile with the Echo in the background, then reads the snapshot it answered with.
  const refresh = async () => {
    setRefreshing(true);
    setRefreshError(null);
    try {
      await refreshHassmicHealth(deviceId);
      await qc.fetchQuery({ queryKey: key, queryFn: () => getHassmicHealth(deviceId), staleTime: 0 });
    } catch (e: unknown) {
      setRefreshError(errorText(e, 'Could not read its health'));
    } finally {
      setRefreshing(false);
    }
  };

  const severity = snap?.severity ?? 'unknown';
  const Icon = ICON[severity];
  const reasons = snap?.reasons ?? [];
  const errors = snap?.errors ?? [];
  const restartCounts = restartCountsText(snap?.restarts?.counts_24h);
  const lastRestart = snap?.restarts?.last ?? null;
  const ota = snap?.online_updates ?? {};
  const wake = snap?.wake ?? {};
  const mic = snap?.microphone ?? {};

  return (
    <section aria-label="Health" data-testid="section-hassmic-health" className="space-y-2">
      <div className="flex items-center justify-between gap-2 px-1">
        <h3 className="text-sm font-semibold text-slate-300">Health</h3>
        <button type="button" className={BTN} onClick={() => void refresh()} disabled={health.isFetching || refreshing}
          data-testid="hassmic-health-refresh">
          <RefreshCw size={13} className={health.isFetching || refreshing ? 'animate-spin' : undefined} aria-hidden />
          {health.isFetching || refreshing ? 'Checking' : 'Check again'}
        </button>
      </div>
      <div className={`${CARD} space-y-3 p-3`}>
        {health.isError && (
          <p role="alert" className="break-words text-xs text-rose-200" data-testid="hassmic-health-failed">
            {errorText(health.error, 'Could not read its health')}
          </p>
        )}
        {refreshError && <p role="alert" className="break-words text-xs text-rose-200">{refreshError}</p>}

        {!snap && !health.isError && <p className="text-xs text-slate-500">Reading its health...</p>}

        {snap && (
          <>
            <div className="flex flex-wrap items-center gap-2" data-testid="hassmic-health-status">
              <span className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-semibold ${SEVERITY_TONE[severity]}`}>
                <Icon size={12} aria-hidden />
                {SEVERITY_TEXT[severity]}
              </span>
              <span className="text-xs text-slate-400" data-testid="hassmic-health-reachable">
                {snap.reachable ? 'Reachable' : 'Not reachable'}
              </span>
              {snap.checked_at && (
                <span className="text-[11px] text-slate-500">checked {ago(snap.checked_at)}</span>
              )}
            </div>

            {reasons.length > 0 && (
              <ul className="space-y-1" data-testid="hassmic-health-reasons">
                {reasons.map((r) => (
                  <li key={r} className="flex gap-2 text-xs leading-relaxed text-amber-100">
                    <AlertTriangle size={13} className="mt-0.5 shrink-0" aria-hidden />
                    <span className="min-w-0 break-words">{r}</span>
                  </li>
                ))}
              </ul>
            )}

            <dl className="space-y-1 border-t border-white/5 pt-3" data-testid="hassmic-health-facts">
              <Line label="Wake engine">
                {wake.engine_label || wake.engine || 'Not known yet'}
                {wake.online_updates ? ` (updates: ${wake.online_updates})` : ''}
              </Line>
              <Line label="Wake models">{modelsText(wake)}</Line>
              <Line label="Sensitivity">
                {wake.sensitivity_label || wake.sensitivity || 'Not set'}
                {wake.sensitivity_reason ? <span className="text-amber-200"> | {wake.sensitivity_reason}</span> : null}
                {wake.models_reason ? <span className="text-amber-200"> | models: {wake.models_reason}</span> : null}
              </Line>
              <Line label="Arbitration">{yesNo(snap.arbitration?.in_network)}</Line>
              <Line label="Settings login">{yesNo(snap.arbitration?.logged_in)}</Line>
              <Line label="Microphone">
                {mic.state === 'on'
                  ? <span className="text-rose-200">Not delivering audio</span>
                  : mic.state === null || mic.state === undefined ? 'Not known yet' : 'Working'}
                {mic.reason ? <span className="text-rose-200"> | {mic.reason}</span> : null}
                {mic.last_automatic_reboot ? (
                  <span className="text-slate-400"> | rebooted {ago(mic.last_automatic_reboot)}</span>
                ) : null}
              </Line>
              <Line label="Restarts">
                {snap.restarts?.supported === false
                  ? 'Its firmware does not report restarts'
                  : lastRestart?.at
                    ? `${lastRestart.summary || lastRestart.kind || 'Restarted'} ${ago(lastRestart.at)}`
                    : 'None since HomeHub started watching'}
                {restartCounts ? <span className="text-slate-400"> | {restartCounts}</span> : null}
                {snap.restarts?.reset_reason ? (
                  <span className="text-slate-400"> | last reset: {snap.restarts.reset_reason}</span>
                ) : null}
              </Line>
              <Line label="Firmware">
                {snap.firmware?.version || 'Not known'}
                {ota.latest_version && ota.installed_version !== ota.latest_version
                  ? <span className="text-amber-200"> | {ota.latest_version} is offered</span>
                  : ota.available === false ? <span className="text-slate-400"> | up to date</span> : null}
              </Line>
              {snap.network?.host && (
                <Line label="Address">
                  {snap.network.host}{snap.network.port ? `:${snap.network.port}` : ''}
                </Line>
              )}
            </dl>

            <div className="border-t border-white/5 pt-3" data-testid="hassmic-health-errors">
              <p className="text-xs font-medium text-slate-400">Recent errors and warnings</p>
              {errors.length === 0 ? (
                <p className="mt-1 text-xs text-slate-500">None reported.</p>
              ) : (
                <ul className="mt-1 space-y-1">
                  {errors.map((e, i) => (
                    <li key={`${e.source}-${i}`} data-testid="hassmic-health-error" className="text-xs">
                      <span className="mr-1.5 rounded bg-white/5 px-1 py-0.5 text-[10px] text-slate-400">{e.source}</span>
                      <span className="break-words text-slate-300">{e.text}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </>
        )}
      </div>
    </section>
  );
}
