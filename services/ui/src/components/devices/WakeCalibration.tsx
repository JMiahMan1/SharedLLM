import { useEffect, useState } from 'react';
import { apiClient } from '../../services/api';
import { errorText } from '../../lib/errorText';
import type { CalibrationModel, CalibrationSession, WakeCalibrationData } from '../../lib/wakeWord';
import { detectionTime, parseDetection, probabilityText } from '../../lib/wakeWord';

const BTN = 'inline-flex min-h-11 items-center justify-center gap-1.5 rounded-xl border border-white/10 bg-white/[0.04] px-3 text-sm text-slate-200 hover:bg-white/10 disabled:opacity-50';
/** The guided test window the UI asks for; HomeHub bounds every test to 5-120 seconds. */
const TEST_SECONDS = 30;
/** How often the running test is asked about. The session itself is bounded on HomeHub; this never polls faster. */
const POLL_MS = 2000;

function detectionRows(raw: unknown[]) {
  return raw.map(parseDetection).filter((d): d is NonNullable<typeof d> => d !== null);
}

function pairText(p: { cutoff: number; window: number } | null): string | null {
  return p ? `cutoff ${p.cutoff.toFixed(2)}, window ${p.window}` : null;
}

/**
 * The pair the Echo reports for a model right now, or null when either half is missing. A half the Echo does
 * not report is unknown, never 0 -- rendering "cutoff 0.00, window 0" would invent tuning the model never had.
 */
function currentPairText(p: CalibrationModel['current']): string | null {
  const cutoff = p?.cutoff;
  const window = p?.window;
  if (typeof cutoff !== 'number' || typeof window !== 'number') return null;
  if (!Number.isFinite(cutoff) || !Number.isFinite(window)) return null;
  return pairText({ cutoff, window });
}

/**
 * A hassmic Echo's wake word calibration: the sensitivity it runs at, what each level would set every model's
 * cutoff and window to (computed by HomeHub, nothing here mutates the Echo), and a guided calibration test --
 * say the wake word, watch the bounded window hear it (or not), then apply what HomeHub recommends through the
 * same settings paths the device page uses. Renders nothing without an entry id or without calibration data.
 */
export default function WakeCalibration({ entryId }: { entryId?: string | null }) {
  const [cal, setCal] = useState<WakeCalibrationData | null>(null);
  const [loading, setLoading] = useState(Boolean(entryId));
  const [loadError, setLoadError] = useState<string | null>(null);
  const [session, setSession] = useState<CalibrationSession | null>(null);
  const [testError, setTestError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [applyError, setApplyError] = useState<string | null>(null);
  const [applied, setApplied] = useState<string | null>(null);
  // Bumped to re-read the calibration (after a test ends or an apply lands); never on its own schedule.
  const [reload, setReload] = useState(0);

  // One read per entry id (and after an explicit reload); the active flag keeps a late answer from landing.
  useEffect(() => {
    let active = true;
    void (async () => {
      if (!entryId) return;
      setLoading(true);
      setLoadError(null);
      try {
        const resp = await apiClient.get(`/api/homehub/wake-calibration/${encodeURIComponent(entryId)}`);
        if (!active) return;
        const data = (resp.data?.calibration ?? null) as WakeCalibrationData | null;
        setCal(data);
        if (data?.test) setSession(data.test);
      } catch (e: unknown) {
        if (active) setLoadError(errorText(e, 'Could not read this Echo\u2019s wake word calibration'));
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => { active = false; };
  }, [entryId, reload]);

  // Poll only while a test is running; the effect re-runs when the status changes, never on every answer,
  // so there is no fetch loop. When the test ends, the calibration is read once more (it carries the result).
  const running = session?.status === 'running';
  useEffect(() => {
    if (!entryId || !running) return;
    let active = true;
    const id = window.setInterval(() => {
      void (async () => {
        try {
          const resp = await apiClient.get(`/api/homehub/wake-calibration/${encodeURIComponent(entryId)}/test`);
          if (!active) return;
          const next = (resp.data?.session ?? null) as CalibrationSession | null;
          setSession(next);
          if (next && next.status !== 'running') setReload((n) => n + 1);
        } catch {
          // The session is bounded on HomeHub; the next poll tries again, and a stopped page stops polling.
        }
      })();
    }, POLL_MS);
    return () => { active = false; window.clearInterval(id); };
  }, [entryId, running]);

  if (!entryId) return null;

  const startTest = async () => {
    setTestError(null);
    setBusy(true);
    try {
      const resp = await apiClient.post(`/api/homehub/wake-calibration/${encodeURIComponent(entryId)}/test`,
        { seconds: TEST_SECONDS });
      setSession((resp.data?.session ?? null) as CalibrationSession | null);
    } catch (e: unknown) {
      setTestError(errorText(e, 'The calibration test could not start'));
    } finally {
      setBusy(false);
    }
  };

  const stopTest = async () => {
    setBusy(true);
    try {
      const resp = await apiClient.post(`/api/homehub/wake-calibration/${encodeURIComponent(entryId)}/test/stop`);
      setSession((resp.data?.session ?? null) as CalibrationSession | null);
    } catch (e: unknown) {
      setTestError(errorText(e, 'The calibration test could not be stopped'));
    } finally {
      setBusy(false);
    }
  };

  const installMissing = async (models: string[]) => {
    setApplyError(null);
    setBusy(true);
    try {
      const resp = await apiClient.post(`/api/homehub/wake-calibration/${encodeURIComponent(entryId)}/apply`,
        { models });
      const readback = resp.data?.readback as WakeCalibrationData | undefined;
      if (readback) {
        setCal(readback);
        if (readback.test) setSession(readback.test);
      }
      const added = Array.isArray(resp.data?.applied?.added) ? (resp.data.applied.added as string[]) : [];
      setApplied(added.length > 0
        ? `Installed ${added.join(', ')}.`
        : 'Every wanted model was already installed.');
    } catch (e: unknown) {
      setApplyError(errorText(e, 'The wake word models could not be installed'));
    } finally {
      setBusy(false);
    }
  };

  const applyRecommendation = async (level: string) => {
    setApplyError(null);
    setBusy(true);
    try {
      const resp = await apiClient.post(`/api/homehub/wake-calibration/${encodeURIComponent(entryId)}/apply`,
        { sensitivity: level });
      const readback = resp.data?.readback as WakeCalibrationData | undefined;
      if (readback) {
        setCal(readback);
        if (readback.test) setSession(readback.test);
      }
      const label = readback?.sensitivity?.options?.find((o) => o.level === level)?.label ?? level;
      setApplied(`Sensitivity set to ${label}.`);
      // The readback is the fresh snapshot; no re-read is needed (and one would race this state).
    } catch (e: unknown) {
      setApplyError(errorText(e, 'The sensitivity could not be applied'));
    } finally {
      setBusy(false);
    }
  };

  if (loading && !cal) {
    return (
      <div role="group" aria-label="Wake word calibration" data-testid="wake-calibration" className="border-t border-white/5 pt-3">
        <p className="text-xs text-slate-400" data-testid="wake-calibration-loading">
          Reading this Echo&apos;s wake word calibration&hellip;
        </p>
      </div>
    );
  }
  if (loadError && !cal) {
    return (
      <div role="group" aria-label="Wake word calibration" data-testid="wake-calibration" className="border-t border-white/5 pt-3">
        <p role="alert" data-testid="wake-calibration-error" className="break-words text-xs text-rose-200">{loadError}</p>
        <button type="button" className={`${BTN} mt-2`} onClick={() => setReload((n) => n + 1)}>Try again</button>
      </div>
    );
  }
  if (!cal) return null;

  const sensitivity = cal.sensitivity;
  const recommendation = session?.status === 'done' ? session.recommendation : cal.recommendation;
  const showApply = Boolean(recommendation?.changed) && !running;
  // While running these are the wake-ups heard so far; once over, the test's whole result.
  const liveRows = detectionRows(session?.detections ?? []);
  const remaining = session?.remaining_s;

  return (
    <div role="group" aria-label="Wake word calibration" data-testid="wake-calibration"
      className="space-y-3 border-t border-white/5 pt-3">
      <p className="text-xs font-medium text-slate-400">Calibration</p>

      <p className="text-xs text-slate-300" data-testid="wake-calibration-sensitivity">
        Sensitivity:{' '}
        <span className="font-medium text-slate-100">
          {sensitivity?.label ?? 'not set'}
        </span>{' '}
        <span className="text-slate-500">
          {sensitivity?.managed
            ? '(set by HomeHub)'
            : "(not set by HomeHub \u2014 the Echo's own values stand)"}
        </span>
      </p>

      {cal.models.length > 0 && (
        <ul className="space-y-1" data-testid="wake-calibration-models">
          {cal.models.map((m) => {
            const current = currentPairText(m.current);
            const previews = m.previews
              ? Object.entries(m.previews)
                .filter(([level]) => sensitivity?.level == null || level !== sensitivity.level)
                .map(([level, p]) => {
                  const label = sensitivity?.options?.find((o) => o.level === level)?.label ?? level;
                  return `${label}: cutoff ${p.cutoff.toFixed(2)}, window ${p.window}`;
                })
              : [];
            return (
              <li key={m.id} data-testid={`wake-calibration-model-${m.id}`}
                className="flex min-h-9 flex-wrap items-center gap-x-2 gap-y-0.5 text-xs">
                <span className="min-w-0 break-words font-medium text-slate-200">{m.name}</span>
                {m.installed ? (
                  <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] text-emerald-300">installed</span>
                ) : (
                  <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-300">not installed</span>
                )}
                {!m.wanted && <span className="text-[10px] text-slate-500">not wanted</span>}
                <span className="w-full text-slate-400 sm:w-auto">
                  {m.installed && current ? `runs at ${current}` : 'no values reported'}
                  {m.installed && pairText(m.published) ? ` (published ${pairText(m.published)})` : ''}
                </span>
                {previews.length > 0 && (
                  <span className="w-full text-[11px] text-slate-500">
                    {previews.join(' \u00b7 ')}
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {cal.missing.length > 0 && (
        <div className="text-xs text-amber-200" data-testid="wake-calibration-missing">
          <p>Wanted but not installed: {cal.missing.join(', ')}.</p>
          <button type="button" className={`${BTN} mt-2`} disabled={busy}
            data-testid="wake-calibration-install-missing"
            onClick={() => void installMissing(cal.wanted)}>
            Install missing models
          </button>
        </div>
      )}

      {recommendation && (
        <div className="text-xs" data-testid="wake-calibration-recommendation">
          <p className="leading-relaxed text-slate-400">{recommendation.reason}</p>
          {showApply && (
            <button type="button" className={`${BTN} mt-2`} disabled={busy}
              data-testid="wake-calibration-apply"
              onClick={() => void applyRecommendation(recommendation.level)}>
              Apply {sensitivity?.options?.find((o) => o.level === recommendation.level)?.label
                ?? recommendation.level}
            </button>
          )}
        </div>
      )}
      {applied && <p role="status" className="text-xs text-emerald-300" data-testid="wake-calibration-applied">{applied}</p>}
      {applyError && <p role="alert" className="text-xs text-rose-200">{applyError}</p>}

      <div className="border-t border-white/5 pt-3" data-testid="wake-calibration-test">
        <p className="text-xs font-medium text-slate-400">Calibration test</p>
        {running ? (
          <>
            <p className="mt-1 text-xs leading-relaxed text-slate-300">
              Say the wake word now. HomeHub listens to this Echo for{' '}
              <span className="tabular-nums">{remaining != null ? `${Math.ceil(remaining)}s` : `${session?.seconds}s`}</span>,
              then reports what it heard.
            </p>
            <div aria-live="polite" className="mt-1">
              {liveRows.length === 0 ? (
                <p className="text-xs text-slate-500" data-testid="wake-calibration-listening">
                  Listening&hellip; nothing heard yet.
                </p>
              ) : (
                <ul className="divide-y divide-white/5">
                  {liveRows.map((d) => (
                    <li key={`${d.at}-${d.wakeWord}`} data-testid="wake-calibration-live-detection"
                      className="flex min-h-9 flex-wrap items-center justify-between gap-x-3 gap-y-0.5 py-1 text-xs">
                      <span className="min-w-0 break-words text-slate-200">
                        {d.wakeWord}{d.second ? <span className="text-slate-500"> (second)</span> : null}
                      </span>
                      <span className="tabular-nums text-slate-300">{probabilityText(d)}</span>
                      <span className="w-full text-[11px] text-slate-500 sm:w-auto">{detectionTime(d.at)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            <button type="button" className={`${BTN} mt-2`} disabled={busy} data-testid="wake-calibration-stop"
              onClick={() => void stopTest()}>
              Stop test
            </button>
          </>
        ) : (
          <>
            <p className="mt-1 text-xs leading-relaxed text-slate-500">
              Start the test, then say the wake word a few times. HomeHub watches this Echo&apos;s log for up to{' '}
              {TEST_SECONDS} seconds and shows each wake-up it hears, with the probability it passed at. The test
              always ends; it never keeps listening on its own.
            </p>
            {session && session.status !== 'running' && (
              <div className="mt-2" data-testid="wake-calibration-result">
                <p className="text-xs text-slate-300">
                  {session.status === 'done'
                    ? `The test heard ${session.count} wake-up${session.count === 1 ? '' : 's'} in ${session.seconds} seconds.`
                    : session.status === 'stopped'
                      ? `The test was stopped after hearing ${session.count} wake-up${session.count === 1 ? '' : 's'}.`
                      : `The test could not finish: ${session.error ?? 'the Echo stopped answering'}.`}
                </p>
                {liveRows.length > 0 && (
                  <ul className="mt-1 divide-y divide-white/5">
                    {liveRows.map((d) => (
                      <li key={`${d.at}-${d.wakeWord}`} data-testid="wake-calibration-result-detection"
                        className="flex min-h-9 flex-wrap items-center justify-between gap-x-3 gap-y-0.5 py-1 text-xs">
                        <span className="min-w-0 break-words text-slate-200">{d.wakeWord}</span>
                        <span className="tabular-nums text-slate-300">{probabilityText(d)}</span>
                        <span className="w-full text-[11px] text-slate-500 sm:w-auto">{detectionTime(d.at)}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
            {testError && <p role="alert" className="mt-1 text-xs text-rose-200">{testError}</p>}
            <button type="button" className={`${BTN} mt-2`} disabled={busy} data-testid="wake-calibration-start"
              onClick={() => void startTest()}>
              Start calibration test
            </button>
          </>
        )}
      </div>
    </div>
  );
}