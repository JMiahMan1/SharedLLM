import { useRef } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Check } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../services/api';
import type { UserProfile, FamilyRecord } from '../types/api';
import { READING_LEVEL_OPTIONS } from './ReadingLevelConstants';
import UserAvatar from './UserAvatar';
import { errorText } from '../lib/errorText';
import Modal from '../components/ui/Modal';

/**
 * Choose a reading level vocabulary preset: how grown-up the words in Jarvis
 * replies are. A grown member sets their own; a minor's parents set theirs.
 */
export default function ReadingLevelPicker({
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
  const current = targetUser ? targetUser.reading_level ?? null : user.reading_level ?? null;
  const source = targetUser ?? user;
  const displayName = source.display_name ?? (source as UserProfile).full_name ?? source.username;
  const targetUsername = source.username;
  const isMinor = targetUser?.is_minor ?? user.is_minor;
  const canChange = !isMinor || isParentView;

  const choose = useMutation({
    mutationFn: async (levelId: string | null) => {
      // Always use the dedicated reading-level endpoint; updateProfile must not accept reading_level
      // (a child could then set their own). PUT /api/users/{username}/reading-level handles
      // both self (grown) and parent-managed (minor) with correct auth.
      return api.putReadingLevel(targetUsername, levelId);
    },
    onSuccess: (data) => {
      // data is {username, reading_level} - minimal response. Do NOT write to ['me'] cache
      // (would replace parent's profile with child's minimal data). Just invalidate.
      queryClient.invalidateQueries({ queryKey: ['me'] });
      queryClient.invalidateQueries({ queryKey: ['family-roster'] });
      queryClient.invalidateQueries({ queryKey: ['family-directory'] });
      queryClient.invalidateQueries({ queryKey: ['users'] });
      queryClient.invalidateQueries({ queryKey: ['family-member', targetUsername] });
      const levelName = READING_LEVEL_OPTIONS.find(l => l.id === data.reading_level)?.label || data.reading_level || 'unset';
      toast.success(`Reading level set to ${levelName}`);
    },
    onError: (e) => toast.error(errorText(e, 'That did not work')),
  });

  const clear = useMutation({
    mutationFn: async () => {
      return api.putReadingLevel(targetUsername, null);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['me'] });
      queryClient.invalidateQueries({ queryKey: ['family-roster'] });
      queryClient.invalidateQueries({ queryKey: ['family-directory'] });
      queryClient.invalidateQueries({ queryKey: ['users'] });
      queryClient.invalidateQueries({ queryKey: ['family-member', targetUsername] });
      toast.success('Reading level cleared to no instruction');
    },
    onError: (e) => toast.error(errorText(e, 'That did not work')),
  });

  const isBusy = choose.isPending || clear.isPending;

  // "Household default" (no instruction) is the first choice of the same group,
  // shown selected when nothing is set - not a separate clear button.
  const options: Array<{ id: string | null; label: string; description: string; sample?: string }> = [
    { id: null, label: 'Household default', description: 'No instruction: Jarvis uses the level the family chose' },
    ...READING_LEVEL_OPTIONS.map(l => ({ id: l.id, label: l.label, description: l.description, sample: l.sample })),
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
    <Modal isOpen={true} onClose={onClose} title="Reading Level" size="lg">
      <div className="flex flex-col h-full max-h-[90dvh]">
        <div className="flex items-center gap-4 pb-4">
          <UserAvatar username={targetUsername} avatar={source.avatar} name={displayName} size={56} />
          <div className="min-w-0 flex-1">
            {/* The window title above says "Reading Level"; this line only adds
                what the choice does. */}
            <p className="text-xs text-slate-400">
              {isMinor && !isParentView
                ? 'Your parents choose how grown-up the words in your replies are.'
                : isParentView
                ? `Choose how Jarvis talks with ${displayName}.`
                : 'Set how grown-up the words in Jarvis replies are.'}
            </p>
          </div>
        </div>

        <div
          ref={groupRef}
          role="radiogroup"
          aria-label="Reading level"
          data-testid="reading-level-options"
          onKeyDown={onGroupKeyDown}
          className="space-y-3"
        >
          {options.map((option) => {
            const selected = current === option.id;
            const isDefault = option.id === null;
            return (
              <button
                key={option.label}
                type="button"
                role="radio"
                aria-checked={selected}
                aria-label={`${option.label}: ${option.description}${selected ? ', selected' : ''}`}
                disabled={isBusy || !canChange}
                data-testid={isDefault ? 'reading-level-default' : `reading-level-${option.id}`}
                onClick={() => (isDefault ? clear.mutate() : choose.mutate(option.id))}
                className={`relative w-full text-left transition-all rounded-2xl border p-4 ${
                  selected
                    ? 'border-purple-400/60 bg-purple-500/15 ring-2 ring-purple-400'
                    : 'border-white/10 bg-white/[0.02] hover:bg-white/5 hover:border-white/20'
                } disabled:opacity-50 disabled:cursor-not-allowed`}
              >
                <span className="flex items-center gap-2">
                  {/* The dot marks the radio choice itself: chosen dot, or an
                      empty circle, the way a native radio button reads. */}
                  <span
                    aria-hidden
                    className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full border-2 ${
                      selected ? 'border-purple-300 bg-purple-400' : 'border-white/30 bg-transparent'
                    }`}
                  >
                    {selected && <span className="h-2 w-2 rounded-full bg-white" />}
                  </span>
                  <span className="text-base font-semibold text-white">{option.label}</span>
                  {selected && <Check size={16} className="text-purple-300" aria-hidden />}
                </span>
                <span className="mt-1 block text-xs text-slate-400">{option.description}</span>
                {option.sample && (
                  <span className="mt-2 block rounded-xl border border-white/10 bg-white/[0.04] px-3 py-2 text-xs italic text-slate-300">
                    &ldquo;{option.sample}&rdquo;
                  </span>
                )}
              </button>
            );
          })}
        </div>
      </div>
    </Modal>
  );
}
