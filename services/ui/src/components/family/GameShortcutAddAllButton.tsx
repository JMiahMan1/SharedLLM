import { useMutation, useQuery } from '@tanstack/react-query';
import { LayoutGrid, Loader2 } from 'lucide-react';
import { useState } from 'react';
import toast from 'react-hot-toast';
import type { PinAllProgress } from '../../plugins/chatShortcut';
import {
  gameShortcutPlugin,
  gameShortcutSupported,
  pinAllGameShortcuts,
  watchPinAllProgress,
  type GameShortcutTarget,
} from '../../plugins/gameShortcut';

/**
 * "Add all games to home screen" for the Family Games shelf. Android only:
 * it asks the launcher once for every game it does not already have pinned,
 * and Android shows its own confirmation for each icon.
 */
export default function GameShortcutAddAllButton({ games }: { games: GameShortcutTarget[] }) {
  const plugin = gameShortcutPlugin();
  const [progress, setProgress] = useState<PinAllProgress | null>(null);
  const supported = useQuery({
    queryKey: ['game-shortcut-supported'],
    queryFn: () => gameShortcutSupported(plugin),
    enabled: Boolean(plugin),
    staleTime: Infinity,
    retry: false,
  });
  const addAll = useMutation({
    mutationFn: async () => {
      setProgress({ done: 0, total: games.length });
      // Subscribe before asking, so the first icon's progress is not missed.
      const handle = await watchPinAllProgress(plugin!, setProgress);
      try {
        return await pinAllGameShortcuts(plugin!, games);
      } finally {
        await handle?.remove();
      }
    },
    onSuccess: (result) => {
      if (result.missing === 0) {
        toast.success('Every game is already on your home screen');
      } else if (result.requested === 0) {
        toast.error('This home screen cannot add shortcuts');
      } else {
        toast.success(`Added ${result.requested} of ${result.missing} games to your home screen`);
      }
    },
    onError: () => toast.error('Could not add the game icons'),
    onSettled: () => setProgress(null),
  });

  if (!plugin || !supported.data || games.length === 0) return null;

  const pending = addAll.isPending;
  const label = !pending
    ? 'Add all games to home screen'
    : progress && progress.done > 0
      ? `Adding ${progress.done} of ${progress.total}...`
      : 'Adding games...';

  return (
    <button
      type="button"
      onClick={() => addAll.mutate()}
      disabled={pending}
      data-testid="game-shortcut-add-all"
      className="glass-button flex min-h-11 w-full items-center justify-center gap-2 px-4 py-3 text-sm font-semibold disabled:opacity-60"
    >
      {pending ? (
        <Loader2 size={18} className="animate-spin text-purple-300" aria-hidden="true" />
      ) : (
        <LayoutGrid size={18} className="text-purple-300" aria-hidden="true" />
      )}
      {label}
    </button>
  );
}
