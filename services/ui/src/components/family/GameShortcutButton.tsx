import { useMutation, useQuery } from '@tanstack/react-query';
import { Loader2, Smartphone } from 'lucide-react';
import toast from 'react-hot-toast';
import {
  gameShortcutPlugin,
  gameShortcutRequest,
  gameShortcutSupported,
  pinGameShortcut,
  type GameShortcutTarget,
} from '../../plugins/gameShortcut';

/**
 * "Add to home screen" for one game. Android only: the plugin is null on the
 * web and iOS, and a launcher that cannot pin hides the button too.
 */
export default function GameShortcutButton({
  game,
  className = '',
}: {
  game: GameShortcutTarget;
  className?: string;
}) {
  const plugin = gameShortcutPlugin();
  const supported = useQuery({
    queryKey: ['game-shortcut-supported'],
    queryFn: () => gameShortcutSupported(plugin),
    enabled: Boolean(plugin),
    staleTime: Infinity,
    retry: false,
  });
  const pin = useMutation({
    mutationFn: () => pinGameShortcut(plugin!, gameShortcutRequest(game)),
    onSuccess: (result) => {
      toast.success(result.updated ? 'Shortcut updated' : 'Added to home screen');
    },
    onError: () => toast.error('Could not add the shortcut'),
  });

  if (!plugin || !supported.data) return null;

  return (
    <button
      type="button"
      onClick={() => pin.mutate()}
      disabled={pin.isPending}
      data-testid={`game-shortcut-${game.slug}`}
      aria-label={`Add ${game.title || game.slug} to home screen`}
      className={`inline-flex min-h-11 w-full items-center justify-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3 text-xs font-semibold text-slate-200 transition hover:bg-white/10 disabled:opacity-50 ${className}`}
    >
      {pin.isPending ? (
        <Loader2 size={14} className="animate-spin text-purple-300" />
      ) : (
        <Smartphone size={14} className="text-purple-300" />
      )}
      Add to home screen
    </button>
  );
}
