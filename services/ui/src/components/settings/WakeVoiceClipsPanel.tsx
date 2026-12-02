import { useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Lock, Mic, Trash2 } from 'lucide-react';
import toast from 'react-hot-toast';
import { useAuth } from '../../context/AuthContext';
import { api } from '../../services/api';
import { errorText } from '../../lib/errorText';
import type { WakeVoiceSettingState } from '../../lib/wakeVoice';

/**
 * Settings > Voice > Help Jarvis hear me.
 *
 * Off by default. A grown member switches their own; a child sees it read-only
 * because a parent sets it. A parent or admin can pick a child here and switch
 * it for them. Only metadata (the switch) lives in identity; the clips stay on
 * the household's gateway volume and the person can delete all of them here.
 */
export default function WakeVoiceClipsPanel() {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const manager = Boolean(user?.is_admin || user?.family_role === 'father' || user?.family_role === 'mother');
  const family = useQuery({
    queryKey: ['family'],
    queryFn: () => api.getFamily(),
    enabled: manager,
    staleTime: 60_000,
    retry: false,
  });
  const [target, setTarget] = useState('me');
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  // A target that is no longer in the roster (loaded again on another device) reads as me.
  const activeTarget = target !== 'me' && family.data && !family.data.some((m) => m.username === target)
    ? 'me' : target;
  const settingQuery = useQuery({
    queryKey: ['wake-voice-setting', activeTarget],
    queryFn: () => api.getWakeVoiceSetting(activeTarget),
    staleTime: 30_000,
    retry: false,
  });
  const setting: WakeVoiceSettingState | null = settingQuery.data ?? null;

  const choices = useMemo(() => {
    const self = { username: 'me', display_name: user?.display_name || 'Me' };
    if (!manager) return [self];
    return [self, ...(family.data ?? []).filter((m) => m.username !== user?.username)];
  }, [family.data, manager, user?.display_name, user?.username]);

  const change = async (enabled: boolean) => {
    setSaving(true);
    try {
      const next = await api.setWakeVoiceSetting(enabled, activeTarget);
      queryClient.setQueryData(['wake-voice-setting', activeTarget], next);
      toast.success(enabled ? 'Kept voice turns are on' : 'Kept voice turns are off');
    } catch (err) {
      toast.error(`That setting was not saved: ${errorText(err, 'no reason given')}`);
    } finally {
      setSaving(false);
    }
  };

  const removeAll = async () => {
    const who = setting?.username || (activeTarget === 'me' ? user?.username : activeTarget);
    if (!who) return;
    if (!window.confirm(`Delete every kept voice clip for ${who}? This cannot be undone.`)) return;
    setDeleting(true);
    try {
      const removed = await api.deleteWakeVoicePerson(who);
      toast.success(`${removed} clip${removed === 1 ? '' : 's'} deleted`);
    } catch (err) {
      toast.error(`Nothing was deleted: ${errorText(err, 'no reason given')}`);
    } finally {
      setDeleting(false);
    }
  };

  const locked = setting ? !setting.can_change : false;
  const managed = setting?.managed_by_parent === true;

  return (
    <section className="glass-panel space-y-3 rounded-2xl p-4" aria-labelledby="wake-voice-clips-heading" data-testid="wake-voice-clips-panel">
      <div className="px-1">
        <h2 id="wake-voice-clips-heading" className="flex items-center gap-2 text-sm font-semibold uppercase tracking-wider text-slate-400">
          <Mic size={16} className="text-purple-400" />
          Help Jarvis hear me
        </h2>
        <p className="mt-1 text-xs text-slate-500">
          Keep recordings of my voice commands so Jarvis can learn this household&apos;s voices. Off unless you
          choose it. The clips stay on this server, are never sent to an online model or logged, and are deleted
          after {setting?.retention_days ?? 30} days (at most {setting?.max_clips_per_person ?? 500} per person).
        </p>
      </div>

      {manager && (
        <label className="block text-xs text-slate-400">
          Person
          <select
            className="glass-input mt-1 min-h-11 w-full px-3 text-base sm:text-sm"
            value={activeTarget}
            onChange={(event) => setTarget(event.target.value)}
            data-testid="wake-voice-setting-person"
          >
            {choices.map((choice) => (
              <option key={choice.username} value={choice.username}>{choice.display_name}</option>
            ))}
          </select>
        </label>
      )}

      {settingQuery.isError && (
        <p className="text-xs text-amber-300" role="alert">Could not load this setting.</p>
      )}

      <div className="flex items-center justify-between gap-3 rounded-xl bg-white/5 p-3" data-testid="wake-voice-setting-row">
        <div className="min-w-0">
          <p className="text-sm font-medium text-white">Keep recordings of my voice commands</p>
          {managed && (
            <p className="mt-1 flex items-start gap-1 text-xs text-slate-400" data-testid="wake-voice-managed">
              <Lock size={12} className="mt-0.5 shrink-0" aria-hidden /> A parent manages this for a child.
            </p>
          )}
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={setting?.enabled === true}
          aria-label="Keep recordings of my voice commands"
          disabled={!setting || locked || saving}
          onClick={() => void change(!(setting?.enabled === true))}
          className="flex min-h-11 min-w-14 shrink-0 items-center justify-center disabled:opacity-50"
          data-testid="wake-voice-setting-toggle"
        >
          <span className={`relative inline-flex h-7 w-12 items-center rounded-full transition-colors ${setting?.enabled ? 'bg-emerald-500' : 'bg-white/10'}`}>
            <span className={`inline-block h-5 w-5 rounded-full bg-white transition-transform ${setting?.enabled ? 'translate-x-6' : 'translate-x-1'}`} />
          </span>
        </button>
      </div>

      <button
        type="button"
        onClick={() => void removeAll()}
        disabled={deleting || !setting}
        className="flex min-h-11 w-full items-center justify-center gap-2 rounded-xl border border-rose-500/30 text-sm text-rose-300 disabled:opacity-50"
        data-testid="wake-voice-delete-all"
      >
        <Trash2 size={16} /> {deleting ? 'Deleting...' : 'Delete all my voice clips'}
      </button>
    </section>
  );
}
