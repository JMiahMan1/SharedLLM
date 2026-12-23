import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Check, X } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../services/api';
import type { UserProfile, FamilyRecord } from '../types/api';
import { READING_LEVEL_OPTIONS } from './ReadingLevelConstants';
import UserAvatar from './UserAvatar';
import { errorText } from '../lib/errorText';
import Modal from '../components/ui/Modal';

/**
 * Choose a reading level vocabulary preset. A grown member sets their own;
 * a minor's parents set theirs.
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
  const [busy, setBusy] = useState(false);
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
    onSettled: () => setBusy(false),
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
    onSettled: () => setBusy(false),
  });

  return (
    <Modal isOpen={true} onClose={onClose} title="Reading Level" size="lg">
      <div className="space-y-5">
        <div className="flex items-center gap-4">
          <UserAvatar username={targetUsername} avatar={source.avatar} name={displayName} size={72} />
          <div className="min-w-0 flex-1">
            <h2 className="text-lg font-bold text-white">Reading Level</h2>
            <p className="text-xs text-slate-400">
              {isMinor && !isParentView
                ? 'Your parents choose your reading level.'
                : isParentView
                ? `Choose ${displayName}'s reading level.`
                : 'Set vocabulary and sentence complexity for Jarvis replies.'}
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
            <X size={14} /> No instruction (use default)
          </button>
        </div>

        <div className="mt-5 grid grid-cols-1 sm:grid-cols-3 gap-3" data-testid="reading-level-options">
          {READING_LEVEL_OPTIONS.map((option) => {
            const selected = current === option.id;
            return (
              <button
                key={option.id}
                type="button"
                disabled={busy || !canChange}
                onClick={() => { setBusy(true); choose.mutate(option.id); }}
                aria-pressed={selected}
                aria-label={`${option.label}: ${option.description}`}
                data-testid={`reading-level-${option.id}`}
                className={`relative flex flex-col items-center gap-1.5 rounded-2xl p-4 text-center transition ${
                  selected ? 'bg-purple-500/20 ring-2 ring-purple-400' : 'hover:bg-white/5 disabled:opacity-50'
                }`}
              >
                <span className="text-base font-semibold text-white">{option.label}</span>
                <span className="text-[11px] leading-tight text-slate-400">{option.description}</span>
                {selected && <Check size={14} className="absolute right-2 top-2 text-purple-200" />}
              </button>
            );
          })}
        </div>

        {isMinor && !isParentView && (
          <div className="mt-4 p-3 rounded-xl bg-amber-500/10 border border-amber-500/20 text-amber-300 text-xs">
            Your parents choose your reading level from their account.
          </div>
        )}
      </div>
    </Modal>
  );
}
