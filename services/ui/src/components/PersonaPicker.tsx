import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Check, X } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../services/api';
import type { UserProfile } from '../types/api';
import { AVATAR_PRESETS } from '../lib/avatarPresets';
import UserAvatar from './UserAvatar';
import { errorText } from '../lib/errorText';

/**
 * Choose an assistant persona/character mode: a Bible-story character that
 * shapes how Jarvis talks to you. A grown member sets their own; a minor's
 * parents set theirs.
 */
export default function PersonaPicker({
  user,
  onClose,
  isParentView = false,
  targetUser,
}: {
  user: UserProfile;
  onClose: () => void;
  isParentView?: boolean;
  targetUser?: UserProfile;
}) {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const current = targetUser?.persona ?? user.persona ?? null;
  const displayName = targetUser?.full_name || targetUser?.username || user.full_name || user.username;
  const targetUsername = targetUser?.username || user.username;
  const isMinor = targetUser?.is_minor ?? user.is_minor;
  const canChange = !isMinor || isParentView;

  const choose = useMutation({
    mutationFn: async (personaId: string) => {
      // Always use the dedicated persona endpoint; updateProfile must not be used for persona
      // (the endpoint handles both self (grown) and parent-managed (minor) with correct auth).
      return api.putPersona(targetUsername, personaId);
    },
    onSuccess: (data) => {
      // data is {username, persona, managed_by_parent, can_change} - minimal response.
      // Do NOT write to ['me'] cache (would replace with minimal data). Just invalidate.
      queryClient.invalidateQueries({ queryKey: ['me'] });
      queryClient.invalidateQueries({ queryKey: ['family-directory'] });
      queryClient.invalidateQueries({ queryKey: ['users'] });
      toast.success(`Persona set to ${AVATAR_PRESETS.find(p => p.id === data.persona)?.name || data.persona}`);
    },
    onError: (e) => toast.error(errorText(e, 'That did not work')),
    onSettled: () => setBusy(false),
  });

  const clear = useMutation({
    mutationFn: async () => {
      return api.putPersona(targetUsername, '');
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['me'] });
      queryClient.invalidateQueries({ queryKey: ['family-directory'] });
      queryClient.invalidateQueries({ queryKey: ['users'] });
      toast.success('Persona cleared to household default');
    },
    onError: (e) => toast.error(errorText(e, 'That did not work')),
    onSettled: () => setBusy(false),
  });

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);

  return createPortal(
    <div className="fixed inset-0 z-50 flex items-end sm:items-center sm:justify-center" role="dialog" aria-modal="true" aria-label="Choose assistant persona">
      <button type="button" aria-label="Close" onClick={onClose} className="absolute inset-0 bg-black/60 backdrop-blur-sm" />
      <div className="relative w-full sm:max-w-2xl max-h-[88vh] overflow-y-auto rounded-t-2xl sm:rounded-2xl border border-white/10 bg-slate-950 p-5 pb-[max(1.25rem,var(--safe-bottom))]">
        <div className="flex items-center gap-4">
          <UserAvatar username={targetUsername} avatar={targetUser?.avatar ?? user.avatar} name={displayName} size={72} />
          <div className="min-w-0 flex-1">
            <h2 className="text-lg font-bold text-white">Assistant Persona</h2>
            <p className="text-xs text-slate-400">
              {isMinor && !isParentView
                ? 'Your parents choose your assistant character.'
                : isParentView
                ? `Choose ${displayName}'s assistant character.`
                : 'Pick a Bible character to shape how Jarvis talks to you.'}
            </p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close" className="min-h-11 min-w-11 flex items-center justify-center rounded-xl text-slate-400">
            <X size={18} />
          </button>
        </div>

        <div className="mt-4 flex flex-wrap gap-2">
          <button
            type="button"
            disabled={busy || !canChange || !current}
            onClick={() => { setBusy(true); clear.mutate(); }}
            className="min-h-11 rounded-xl border border-white/10 px-4 text-sm text-slate-300 flex items-center gap-2 disabled:opacity-60"
          >
            <X size={14} /> Use household default
          </button>
        </div>

        <div className="mt-5 grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-3" data-testid="persona-presets">
          {AVATAR_PRESETS.map((preset) => {
            const selected = current === preset.id;
            return (
              <button
                key={preset.id}
                type="button"
                disabled={busy || !canChange}
                onClick={() => { setBusy(true); choose.mutate(preset.id); }}
                aria-pressed={selected}
                aria-label={preset.name}
                data-testid={`persona-preset-${preset.id}`}
                className={`relative flex flex-col items-center gap-1.5 rounded-2xl p-2 text-center transition min-h-[100px] min-w-[72px] ${
                  selected ? 'bg-purple-500/20 ring-2 ring-purple-400' : 'hover:bg-white/5 disabled:opacity-50'
                }`}
              >
                <UserAvatar username={targetUsername} avatar={`preset:${preset.id}`} size={64} />
                <span className="text-[11px] leading-tight text-slate-300">{preset.name}</span>
                {selected && <Check size={14} className="absolute right-2 top-2 text-purple-200" />}
              </button>
            );
          })}
        </div>

        {isMinor && !isParentView && (
          <div className="mt-4 p-3 rounded-xl bg-amber-500/10 border border-amber-500/20 text-amber-300 text-xs">
            Your parents choose your assistant persona from their account.
          </div>
        )}
      </div>
    </div>,
    document.body
  );
}