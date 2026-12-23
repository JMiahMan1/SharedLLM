import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Check, X } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../services/api';
import type { UserProfile, FamilyRecord } from '../types/api';
import { AVATAR_PRESETS } from '../lib/avatarPresets';
import UserAvatar from './UserAvatar';
import { errorText } from '../lib/errorText';
import Modal from '../components/ui/Modal';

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
  user: UserProfile | FamilyRecord;
  onClose: () => void;
  isParentView?: boolean;
  targetUser?: UserProfile | FamilyRecord;
}) {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  // When targetUser is given (parent viewing the child), use ONLY the target's data.
  const current = targetUser ? targetUser.persona ?? null : user.persona ?? null;
  const source = targetUser ?? user;
  const displayName = source.display_name ?? (source as UserProfile).full_name ?? source.username;
  const targetUsername = source.username;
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
      queryClient.invalidateQueries({ queryKey: ['family-roster'] });
      queryClient.invalidateQueries({ queryKey: ['family-directory'] });
      queryClient.invalidateQueries({ queryKey: ['users'] });
      queryClient.invalidateQueries({ queryKey: ['family-member', targetUsername] });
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
      queryClient.invalidateQueries({ queryKey: ['family-roster'] });
      queryClient.invalidateQueries({ queryKey: ['family-directory'] });
      queryClient.invalidateQueries({ queryKey: ['users'] });
      queryClient.invalidateQueries({ queryKey: ['family-member', targetUsername] });
      toast.success('Persona cleared to household default');
    },
    onError: (e) => toast.error(errorText(e, 'That did not work')),
    onSettled: () => setBusy(false),
  });

  return (
    <Modal isOpen={true} onClose={onClose} title="Assistant Persona" size="lg">
      <div className="space-y-5">
        <div className="flex items-center gap-4">
          <UserAvatar username={targetUsername} avatar={source.avatar} name={displayName} size={72} />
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
        </div>

        <div className="mt-4 flex flex-wrap gap-2">
          <button
            type="button"
            disabled={busy || !canChange || !current}
            onClick={() => clear.mutate()}
            className="min-h-11 rounded-xl border border-white/10 px-4 text-sm text-slate-300 flex items-center gap-2 disabled:opacity-60"
          >
            <X size={14} /> Use household default
          </button>
        </div>

        <div className="mt-5 grid grid-cols-3 sm:grid-cols-5 gap-3" data-testid="persona-presets">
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
                className={`relative flex flex-col items-center gap-1.5 rounded-2xl p-2 text-center transition ${
                  selected ? 'bg-purple-500/20 ring-2 ring-purple-400' : 'hover:bg-white/5 disabled:opacity-50'
                }`}
              >
                <UserAvatar username={targetUsername} avatar={`preset:${preset.id}`} size={64} />
                <span className="text-[11px] leading-tight text-slate-300">{preset.name}</span>
                {selected && <Check size={14} className="absolute right-2 top-2 text-purple-200" />}
                {isMinor && !isParentView && (
                  <span className="absolute bottom-1 left-1/2 -translate-x-1/2 text-[9px] text-amber-400">
                    Parent sets this
                  </span>
                )}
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
    </Modal>
  );
}
