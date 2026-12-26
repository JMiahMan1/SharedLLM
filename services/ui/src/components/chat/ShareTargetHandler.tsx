import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../../context/AuthContext';
import { shareTargetPlugin, takePendingShare } from '../../plugins/shareTarget';
import { stageShareText } from './shareTargetHandoff';
import ShareTargetSheet from './ShareTargetSheet';

/**
 * Global handler for text shared into the app from another app.
 * Holds the text until someone is signed in, then shows "Share to" so they can
 * pick a family conversation. Nothing is sent until they tap Send in the chat.
 */
export default function ShareTargetHandler() {
  const { token } = useAuth();
  const navigate = useNavigate();
  const [pendingText, setPendingText] = useState<string | null>(null);

  useEffect(() => {
    const plugin = shareTargetPlugin();
    if (!plugin) return;

    let cancelled = false;
    void takePendingShare(plugin).then((text) => {
      if (!cancelled && text) setPendingText(text);
    });

    let remove: (() => void) | undefined;
    void plugin
      .addListener('shareReceived', (payload) => {
        const text = typeof payload?.text === 'string' ? payload.text : '';
        if (text) setPendingText(text);
      })
      .then((handle) => {
        if (cancelled) {
          void handle.remove();
        } else {
          remove = () => void handle.remove();
        }
      });

    return () => {
      cancelled = true;
      remove?.();
    };
  }, []);

  // "If nobody is signed in, the sheet comes after signing in."
  if (!pendingText || !token) return null;

  const close = () => {
    setPendingText(null);
    void shareTargetPlugin()?.clear();
  };

  const choose = (chatToken: string) => {
    const text = pendingText;
    setPendingText(null);
    void shareTargetPlugin()?.clear();
    stageShareText(chatToken, text);
    navigate(`/family?chat=${encodeURIComponent(chatToken)}`);
  };

  return <ShareTargetSheet text={pendingText} onChoose={choose} onClose={close} />;
}
