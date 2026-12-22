import { useState, useEffect } from 'react';
import { createPortal } from 'react-dom';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Check, X } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../services/api';
import type { UserProfile } from '../types/api';
import { errorText } from '../lib/errorText';
import { READING_LEVEL_OPTIONS } from './ReadingLevelConstants';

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
  user: UserProfile;
  onClose: () => void;
  isParentView?: boolean;
  targetUser?: UserProfile;
}) {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const current = targetUser?.reading_level ?? user.reading_level ?? null;
  const displayName = targetUser?.full_name || targetUser?.username || user.full_name || user.username;
  const targetUsername = targetUser?.username || user.username;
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
      queryClient.invalidateQueries({ queryKey: ['family-directory'] });
      queryClient.invalidateQueries({ queryKey: ['users'] });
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
      queryClient.invalidateQueries({ queryKey: ['family-directory'] });
      queryClient.invalidateQueries({ queryKey: ['users'] });
      toast.success('Reading level cleared to no instruction');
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
    <div className="fixed inset-0 z-50 flex items-end sm:items-center sm:justify-center" role="dialog" aria-modal="true" aria-label="Choose reading level">
      <button type="button" aria-label="Close" onClick={onClose} className="absolute inset-0 bg-black/60 backdrop-blur-sm" />
      <div className="relative w-full sm:max-w-2xl max-h-[88vh] overflow-y-auto rounded-t-2xl sm:rounded-2xl border border-white/10 bg-slate-950 p-5 pb-[max(1.25rem,var(--safe-bottom))]">
        <div className="flex items-center gap-4">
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
                className={`relative flex flex-col items-center gap-1.5 rounded-2xl p-4 text-center transition min-h-[120px] min-w-[80px] ${
                  selected ? 'bg-purple-500/20 ring-2 ring-purple-400' : 'hover:bg-white/5 disabled:opacity-50'
                }`}
              >
                <div className="text-4xl">{selected ? '✓' : ''}</div>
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
    </div>,
    document.body
  );
}