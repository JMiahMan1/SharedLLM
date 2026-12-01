import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Copy, Loader2, Merge, X } from 'lucide-react';
import toast from 'react-hot-toast';
import Modal from '../ui/Modal';
import SetupSection from './SetupSection';
import { BTN, DANGER } from './setupStyles';
import { failureText } from '../../lib/discoveredDevices';
import { relativeTime } from '../../lib/wanderTrips';
import { deviceKindLabel } from '../../lib/deviceKind';
import { api } from '../../services/api';
import type { DeviceDuplicatePair, DeviceIdentityRecord } from '../../types/api';

const DUPLICATES_KEY = ['device-duplicates'];

function recordName(device: DeviceIdentityRecord): string {
  return device.label || device.model || device.device_key;
}

function recordLine(device: DeviceIdentityRecord): string {
  const model = [device.manufacturer, device.model].filter(Boolean).join(' ');
  return [model, device.os_version, deviceKindLabel(device.kind)].filter(Boolean).join(' | ');
}

function fillLabels(keep: DeviceIdentityRecord, merge: DeviceIdentityRecord): string[] {
  const fields: Array<[string, unknown, unknown]> = [
    ['name', keep.label, merge.label],
    ['owner', keep.owner_username, merge.owner_username],
    ['hardware id', keep.hardware_id, merge.hardware_id],
  ];
  return fields.filter(([, mine, theirs]) => !mine && theirs).map(([label]) => label);
}

function RecordOption({ device, checked, onSelect, testId }: {
  device: DeviceIdentityRecord;
  checked: boolean;
  onSelect: () => void;
  testId: string;
}) {
  return (
    <label className={`flex min-h-11 cursor-pointer items-start gap-3 rounded-xl border p-3 text-sm transition ${
      checked ? 'border-sky-400/60 bg-sky-500/10' : 'border-white/10 bg-black/20 hover:bg-white/5'
    }`}>
      <input
        type="radio"
        name="merge-keep"
        checked={checked}
        onChange={onSelect}
        className="mt-0.5 h-4 w-4 accent-sky-500"
        data-testid={testId}
      />
      <span className="min-w-0">
        <span className="block break-words font-medium text-white">{recordName(device)}</span>
        <span className="block break-words text-xs text-slate-400">{recordLine(device) || 'unknown device'}</span>
        <span className="block break-words text-[11px] text-slate-500">
          {device.device_key} | last seen {device.last_seen_at ? relativeTime(device.last_seen_at) : 'never'}
        </span>
      </span>
    </label>
  );
}

/**
 * Devices > Family > Possible duplicates (admins).
 *
 * The server suggests pairs it thinks are one physical device, usually after a
 * reflash or a lost app key. Nothing is merged here without an admin choosing
 * it, and the dialog makes clear which record keeps its identity and what moves
 * off the one being removed. A shared hardware id is strong evidence; matching
 * model, owner and check-in timing is only a hint.
 */
export default function PossibleDuplicatesPanel() {
  const qc = useQueryClient();
  const [pair, setPair] = useState<DeviceDuplicatePair | null>(null);
  const [keepKey, setKeepKey] = useState('');
  const duplicates = useQuery({ queryKey: DUPLICATES_KEY, queryFn: () => api.getDeviceDuplicates(), retry: false });

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: DUPLICATES_KEY });
    void qc.invalidateQueries({ queryKey: ['mdm-devices'] });
  };
  const merge = useMutation({
    mutationFn: () => {
      if (!pair) throw new Error('No pair selected');
      return api.mergeDevices({ keep_key: keepKey, merge_key: keepKey === pair.keep.device_key ? pair.merge.device_key : pair.keep.device_key });
    },
    onSuccess: () => {
      toast.success('Devices merged');
      setPair(null);
      refresh();
    },
    onError: (error: Error) => toast.error(error.message || 'Could not merge these devices'),
  });

  const open = (next: DeviceDuplicatePair) => {
    setPair(next);
    setKeepKey(next.keep.device_key);
  };

  const pairs = duplicates.data?.pairs ?? [];
  const mergeRecord = pair && keepKey === pair.keep.device_key ? pair.merge : pair?.keep;
  const moves = pair
    ? (keepKey === pair.keep.device_key
        ? pair.moves
        : [
            `the record ${pair.keep.device_key} is removed after its history and capabilities move across`,
            ...fillLabels(pair.merge, pair.keep).map((label) => `fills in: ${label}`),
          ])
    : [];

  return (
    <SetupSection
      title="Possible duplicates"
      icon={Copy}
      testId="possible-duplicates"
      aside={pairs.length ? <span className="text-xs text-slate-400">{pairs.length} suggestion(s)</span> : undefined}
    >
      <p className="px-4 pt-3 text-xs text-slate-400">
        Records that may describe the same physical device, for example after a reflash or a new app install. Suggestions
        only: nothing changes until you merge a pair, and the record you keep keeps its name and identity.
      </p>
      {duplicates.isLoading && (
        <p className="px-4 py-3 text-sm text-slate-400" role="status">Looking for duplicate devices...</p>
      )}
      {duplicates.isError && (
        <p className="px-4 py-2 text-xs text-rose-300" role="alert">{failureText(duplicates.error)}</p>
      )}
      {!duplicates.isLoading && !duplicates.isError && pairs.length === 0 && (
        <p className="px-4 py-3 text-sm text-slate-400" data-testid="possible-duplicates-empty">
          No possible duplicates right now.
        </p>
      )}
      {pairs.length > 0 && (
        <ul className="divide-y divide-white/5">
          {pairs.map((item) => (
            <li key={`${item.keep.device_key}:${item.merge.device_key}`} className="space-y-2 px-4 py-3" data-testid="duplicate-pair">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <p className="min-w-0 break-words text-sm text-slate-200">{item.reason}</p>
                <span className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${
                  item.confidence === 'high' ? 'bg-emerald-500/15 text-emerald-200' : 'bg-amber-500/15 text-amber-200'
                }`} data-testid={`duplicate-confidence-${item.confidence}`}>
                  {item.confidence}
                </span>
              </div>
              <dl className="grid grid-cols-1 gap-x-4 gap-y-1 text-xs sm:grid-cols-2">
                <div className="min-w-0">
                  <dt className="text-slate-500">Suggested keep</dt>
                  <dd className="break-words text-slate-200">{recordName(item.keep)} | {item.keep.device_key}</dd>
                </div>
                <div className="min-w-0">
                  <dt className="text-slate-500">Merged and removed</dt>
                  <dd className="break-words text-slate-200">{recordName(item.merge)} | {item.merge.device_key}</dd>
                </div>
              </dl>
              <button
                type="button"
                className={BTN}
                onClick={() => open(item)}
                data-testid={`duplicate-merge-${item.keep.device_key}-${item.merge.device_key}`}
              >
                <Merge size={14} aria-hidden /> Merge...
              </button>
            </li>
          ))}
        </ul>
      )}

      <Modal isOpen={Boolean(pair)} onClose={() => setPair(null)} title="Merge duplicate devices" size="lg">
        {pair && (
          <div className="space-y-3" data-testid="device-merge-dialog">
            <p className="text-sm text-slate-300">
              Choose which record to keep. Its device key, agent key and reported model/OS stay; the other record&apos;s
              history and any details this one is missing move across, then the other record is removed.
            </p>
            <div role="radiogroup" aria-label="Record to keep" className="space-y-2">
              <RecordOption device={pair.keep} checked={keepKey === pair.keep.device_key}
                onSelect={() => setKeepKey(pair.keep.device_key)} testId={`merge-keep-${pair.keep.device_key}`} />
              <RecordOption device={pair.merge} checked={keepKey === pair.merge.device_key}
                onSelect={() => setKeepKey(pair.merge.device_key)} testId={`merge-keep-${pair.merge.device_key}`} />
            </div>
            <div className="rounded-xl border border-white/10 bg-black/20 p-3 text-xs">
              <p className="text-[10px] uppercase tracking-wider text-slate-500">What moves</p>
              <ul className="mt-1 space-y-1 text-slate-300" data-testid="device-merge-moves">
                {moves.map((line) => <li key={line}>| {line}</li>)}
              </ul>
              {mergeRecord && (
                <p className="mt-2 text-slate-500">
                  Removing {mergeRecord.device_key}. Its phone/tablet re-registers with a new key if it is still in use.
                </p>
              )}
            </div>
            {merge.isError && <p className="text-xs text-rose-300" role="alert">{failureText(merge.error)}</p>}
            <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
              <button type="button" className={BTN} onClick={() => setPair(null)} disabled={merge.isPending}>
                <X size={14} aria-hidden /> Cancel
              </button>
              <button type="button" className={DANGER} onClick={() => merge.mutate()} disabled={merge.isPending}
                data-testid="device-merge-confirm">
                {merge.isPending ? <Loader2 size={14} className="animate-spin" aria-hidden /> : <Merge size={14} aria-hidden />}
                Merge devices
              </button>
            </div>
          </div>
        )}
      </Modal>
    </SetupSection>
  );
}
