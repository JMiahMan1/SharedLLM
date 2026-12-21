import { AlertTriangle } from 'lucide-react';
import { useEffect, useState } from 'react';
import { SelectControl } from '../dashboards/EntityControls';
import { apiClient } from '../../services/api';
import type { HardwareEntity } from '../../lib/hardware';
import { errorText } from '../../lib/errorText';
import type { WakeModelOption } from '../../lib/wakeWord';
import { detectionTime, probabilityText, wakeWordInfo } from '../../lib/wakeWord';
import WakeCalibration from './WakeCalibration';

const CARD = 'rounded-2xl border border-white/10 bg-white/[0.03]';
/** The newest wake-ups shown; HomeHub keeps 20. */
const SHOWN = 10;

/**
 * A hassmic Echo's wake word sensitivity (HomeHub's per-Echo setting, applied to the Echo's microWakeWord models
 * without a reflash) with its warning, and the recent wake-ups with the probability each passed at, so the setting
 * can be tuned from what the Echo actually heard. Renders nothing for a device without these entities.
 */
export default function WakeWordSection({
  entities, onChanged, entryId,
}: { entities: HardwareEntity[]; onChanged?: () => void; entryId?: string | null }) {
  const info = wakeWordInfo(entities);
  // Only whether this is an Echo matters to the fetch below; `info` is a fresh object every render.
  const hasInfo = Boolean(info);
  const [available, setAvailable] = useState<WakeModelOption[] | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  // What the hub read back after the last change: shown until the device page refreshes with the same value,
  // so a toggle keeps the state the Echo really has instead of flipping back to the old one.
  const [confirmed, setConfirmed] = useState<string[] | null>(null);
  const wanted = Array.isArray(info?.models?.attributes?.wanted)
    ? (info!.models!.attributes!.wanted as unknown[]).filter((v): v is string => typeof v === 'string')
    : [];
  const chosen = confirmed ?? wanted;

  useEffect(() => { setConfirmed(null); setSaveError(null); }, [entryId]);
  // Once the device page reports the value the hub read back, that is the live source again. Keyed on the
  // ids themselves because `wanted` is a fresh array every render.
  const wantedKey = wanted.join(',');
  useEffect(() => {
    if (!confirmed) return;
    setConfirmed((now) => (now && now.length === wanted.length && now.every((m) => wanted.includes(m)) ? null : now));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- wantedKey is the identity that matters
  }, [wantedKey]);

  useEffect(() => {
    if (!entryId || !hasInfo) return;
    let cancelled = false;
    apiClient.get('/api/homehub/wake-models').then((resp) => {
      if (cancelled) return;
      const models = Array.isArray(resp.data?.models) ? resp.data.models : [];
      setAvailable(models as WakeModelOption[]);
    }).catch(() => { if (!cancelled) setAvailable([]); });
    return () => { cancelled = true; };
  }, [entryId, hasInfo]);

  if (!info) return null;
  const level = info.sensitivity?.state ?? '';
  const raised = level !== '' && level.toLowerCase() !== 'standard' && level !== 'unavailable' && level !== 'unknown';
  const shown = info.detections.slice(0, SHOWN);

  const toggleModel = async (modelId: string) => {
    if (!entryId) return;
    const next = chosen.includes(modelId) ? chosen.filter((m) => m !== modelId) : [...chosen, modelId];
    setSaving(true);
    setSaveError(null);
    try {
      const resp = await apiClient.post(`/api/homehub/wake-models/${encodeURIComponent(entryId)}/select`, { echo_wake_models: next });
      // The hub reads the entry back after restarting it: show what it really holds, not what was asked for.
      const kept = resp.data?.options?.echo_wake_models;
      setConfirmed(Array.isArray(kept) ? kept.filter((m: unknown): m is string => typeof m === 'string') : next);
      if (Array.isArray(resp.data?.not_kept) && resp.data.not_kept.length) {
        setSaveError('The Echo did not keep the new wake word models.');
      }
      onChanged?.();
    } catch (e: unknown) {
      setConfirmed(null);  // nothing was kept: back to what the device reports
      setSaveError(errorText(e, 'Could not change the wake word models'));
      onChanged?.();
    } finally {
      setSaving(false);
    }
  };

  return (
    <section aria-label="Wake word" data-testid="section-wake-word" className="space-y-2">
      <h3 className="px-1 text-sm font-semibold text-slate-300">Wake word</h3>
      <div className={`${CARD} space-y-3 p-3`}>
        {info.sensitivity && (
          <div data-testid="wake-sensitivity">
            <SelectControl entity={{ ...info.sensitivity, name: 'Sensitivity' }} onChanged={onChanged} />
          </div>
        )}
        <p role="note" data-testid="wake-sensitivity-warning"
          className={`flex gap-2 text-xs leading-relaxed ${raised ? 'text-amber-200' : 'text-slate-400'}`}>
          <AlertTriangle size={14} className="mt-0.5 shrink-0" aria-hidden />
          <span>{info.warning}</span>
        </p>
        {info.reason && (
          <p role="alert" data-testid="wake-sensitivity-reason" className="break-words text-xs text-rose-200">{info.reason}</p>
        )}
        {info.note && <p className="text-xs text-slate-500" data-testid="wake-sensitivity-note">{info.note}</p>}

        {entryId && available && available.length > 0 && (
          <div className="border-t border-white/5 pt-3" data-testid="wake-models">
            <p className="text-xs font-medium text-slate-400">Wake word models</p>
            <ul className="mt-1 space-y-1">
              {available.map((m) => {
                const checked = chosen.includes(m.id);
                return (
                  <li key={m.id}>
                    <label className="flex min-h-11 items-center gap-2 text-xs text-slate-200">
                      <input type="checkbox" checked={checked} disabled={saving}
                        className="h-11 w-5 shrink-0"
                        onChange={() => void toggleModel(m.id)} />
                      <span className="min-w-0 break-words">{m.wake_word}</span>
                      {m.source === 'household' && (
                        <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] text-emerald-300">Household</span>
                      )}
                    </label>
                  </li>
                );
              })}
            </ul>
            {saveError && <p role="alert" className="mt-1 text-xs text-rose-200">{saveError}</p>}
          </div>
        )}

        {info.detectionsEntityId && (
          <div className="border-t border-white/5 pt-3" data-testid="wake-detections">
            <p className="text-xs font-medium text-slate-400">Recent wake-ups</p>
            {shown.length === 0 ? (
              <p className="mt-1 text-xs text-slate-500">None heard since HomeHub started reading this Echo&apos;s log.</p>
            ) : (
              <ul className="mt-1 divide-y divide-white/5">
                {shown.map((d) => (
                  <li key={`${d.at}-${d.wakeWord}`} data-testid="wake-detection"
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
            <p className="mt-2 text-[11px] leading-relaxed text-slate-500">
              The Echo logs each wake-up with the probability it passed at; near misses are not logged. Many
              wake-ups nobody asked for mean it is set too sensitive.
            </p>
          </div>
        )}

        <WakeCalibration entryId={entryId} />
      </div>
    </section>
  );
}
