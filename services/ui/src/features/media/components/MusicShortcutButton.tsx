import { useMutation, useQuery } from '@tanstack/react-query';
import { Loader2, Smartphone } from 'lucide-react';
import toast from 'react-hot-toast';
import {
  gameShortcutPlugin,
  gameShortcutSupported,
  musicShortcutRequest,
  pinGameShortcut,
} from '../../../plugins/gameShortcut';
import { secondaryButton } from './ui';

/**
 * Add the Music icon to the Android home screen. The same page is also on a
 * long-press of the Jarvis icon (res/xml/shortcuts.xml); this button is the
 * discoverable way to get a separate icon. Hidden everywhere but Android.
 */
export default function MusicShortcutButton() {
  const plugin = gameShortcutPlugin();
  const supported = useQuery({
    queryKey: ['game-shortcut-supported'],
    queryFn: () => gameShortcutSupported(plugin),
    enabled: Boolean(plugin),
    staleTime: Infinity,
    retry: false,
  });
  const pin = useMutation({
    mutationFn: () => pinGameShortcut(plugin!, musicShortcutRequest()),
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
      data-testid="music-home-shortcut"
      className={`${secondaryButton} w-full`}
    >
      {pin.isPending ? <Loader2 size={16} className="animate-spin" aria-hidden /> : <Smartphone size={16} aria-hidden />}
      Add Music to home screen
    </button>
  );
}
