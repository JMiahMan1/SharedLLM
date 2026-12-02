import { useEffect, useState } from 'react';
import { useAuth } from '../../context/AuthContext';
import VoiceAssistantOverlay from './VoiceAssistantOverlay';
import { onVoiceAssistantRequested, takePendingVoiceRequest, voiceRequestedHere } from '../../lib/voiceLaunch';

/**
 * The one mount of the assistant sheet, so a voice trigger from anywhere (the
 * header mic, the Quick Settings tile, the widget, the Digital Assistant, a
 * `/?voice=1` deep link) opens it over whatever page is showing.
 *
 * It lives here, in the shell, instead of inside the Dashboard: a sheet mounted
 * per page meant a tap on `/media` navigated to `/` first and only then asked
 * for the assistant, which kicked the person off the page they were on. This
 * host owns the request and renders the sheet; the page only raises the request.
 */
export default function VoiceAssistantHost() {
  const { token, user, isLoading } = useAuth();
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (isLoading || !token) return;
    const openSheet = () => setOpen(true);
    const off = onVoiceAssistantRequested(openSheet);
    // A request made from a page that has no sheet (the header button on /media,
    // a native trigger that raced the route change) is claimed here, once.
    if (takePendingVoiceRequest() || voiceRequestedHere(window.location.search, window.location.hash)) {
      openSheet();
      // Consumed: a reload or a back-navigation must not open it again.
      try {
        const url = new URL(window.location.href);
        url.searchParams.delete('voice');
        if (url.hash === '#assistant' || url.hash === '#/assistant') url.hash = '';
        window.history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
      } catch {
        // A WebView that refuses history edits only reopens the sheet on reload.
      }
    }
    return off;
  }, [token, isLoading]);

  if (isLoading || !token) return null;

  return (
    <VoiceAssistantOverlay
      isOpen={open}
      onClose={() => setOpen(false)}
      userId={user?.id?.toString()}
    />
  );
}
