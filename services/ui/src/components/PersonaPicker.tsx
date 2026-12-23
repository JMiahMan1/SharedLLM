import { useRef } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Check } from 'lucide-react';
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
  });

  const isBusy = choose.isPending || clear.isPending;

  // Build the full list of choices: Household default first, then all presets.
  // No emoji badges: the avatar circle (or initials disc) is the picture.
  const options = [
    { id: '', label: 'Household default', description: 'Use the family\'s shared assistant persona' },
    ...AVATAR_PRESETS.map(p => ({ id: p.id, label: p.name, description: '' })),
  ];

  // Arrow keys move through the radio choices, wrapping at the ends.
  const groupRef = useRef<HTMLDivElement | null>(null);
  const onGroupKeyDown = (e: React.KeyboardEvent) => {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' && e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
    e.preventDefault();
    const radios = Array.from(groupRef.current?.querySelectorAll<HTMLButtonElement>('[role="radio"]:not(:disabled)') ?? []);
    if (!radios.length) return;
    const i = radios.indexOf(document.activeElement as HTMLButtonElement);
    const next = e.key === 'ArrowDown' || e.key === 'ArrowRight'
      ? radios[(i + 1 + radios.length) % radios.length]
      : radios[(i - 1 + radios.length) % radios.length];
    next.focus();
  };

  return (
    <Modal isOpen={true} onClose={onClose} title="Assistant Persona" size="lg">
      <div className="flex flex-col h-full max-h-[90dvh]">
        {/* Who the choice is for. The window title above already says
            "Assistant Persona"; this line only adds what the choice does. */}
        <div className="flex items-center gap-4 pb-4">
          <UserAvatar username={targetUsername} avatar={source.avatar} name={displayName} size={56} />
          <div className="min-w-0 flex-1">
            <p className="text-xs text-slate-400">
              {isMinor && !isParentView
                ? 'Your parents choose your assistant character.'
                : isParentView
                ? `Choose ${displayName}'s assistant character.`
                : 'Pick a Bible character to shape how Jarvis talks to you.'}
            </p>
          </div>
        </div>

        {/* Scrollable radio choices: one column, rows with a visible edge. */}
        <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
          <div
            ref={groupRef}
            className="space-y-3"
            data-testid="persona-presets"
            role="radiogroup"
            aria-label="Assistant persona"
            onKeyDown={onGroupKeyDown}
          >
            {options.map((option) => {
              const selected = current === option.id || (option.id === '' && current === null);
              const isDefault = option.id === '';
              return (
                <button
                  key={option.id}
                  type="button"
                  role="radio"
                  aria-checked={selected}
                  aria-label={`${option.label}${option.description ? `: ${option.description}` : ''}${selected ? ', selected' : ''}`}
                  disabled={isBusy || !canChange}
                  onClick={() => {
                    if (isDefault) {
                      clear.mutate();
                    } else {
                      choose.mutate(option.id);
                    }
                  }}
                  data-testid={`persona-preset-${option.id || 'default'}`}
                  className={`relative w-full flex items-center gap-4 rounded-2xl p-3 sm:p-4 text-left transition-all min-h-[72px] border ${
                    selected
                      ? 'border-purple-400/60 bg-purple-500/15 ring-2 ring-purple-400'
                      : 'border-white/10 bg-white/[0.02] hover:bg-white/5 hover:border-white/20'
                  } disabled:opacity-50 disabled:cursor-not-allowed`}
                >
                  <UserAvatar username={targetUsername} avatar={isDefault ? undefined : `preset:${option.id}`} name={option.label} size={56} className="shrink-0" />
                  <div className="min-w-0 flex-1">
                    <span className="text-base font-semibold text-white truncate block">{option.label}</span>
                    {option.description && (
                      <p className="text-xs text-slate-400 mt-0.5 truncate">{option.description}</p>
                    )}
                  </div>
                  {selected && (
                    <Check size={20} className="text-purple-300 shrink-0" aria-hidden="true" />
                  )}
                </button>
              );
            })}
          </div>
        </div>
      </div>
    </Modal>
  );
}
