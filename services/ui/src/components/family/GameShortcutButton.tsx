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
    onSuccess: () => {
      toast.success('Added to your home screen');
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
      className={`inline-flex min-h-11 w-full items-center justify-center gap-1.5 rounded-xl border border-white/20 bg-white/10 px-4 text-sm font-semibold text-white transition hover:bg-white/20 disabled:opacity-50 ${className}`}
    >
      {pin.isPending ? (
        <Loader2 size={16} className="animate-spin text-purple-300" aria-hidden="true" />
      ) : (
        <Smartphone size={16} className="text-purple-300" aria-hidden="true" />
      )}
      Add to home screen
    </button>
  );
}
