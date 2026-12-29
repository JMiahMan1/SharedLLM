import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../../context/AuthContext';
import { shareTargetPlugin, takePendingShare } from '../../plugins/shareTarget';
import { stageShare } from './shareTargetHandoff';
import ShareTargetSheet from './ShareTargetSheet';

import type { File as FileObj } from '../chatModel';

/**
 * Global handler for text or attachments shared into the app from another app.
 * Holds the content until someone is signed in, then shows "Share to" so they can
 * pick a family conversation. Nothing is sent until they tap Send in the chat.
 */
export default function ShareTargetHandler() {
  const { token } = useAuth();
  const navigate = useNavigate();
  const [pendingText, setPendingText] = useState<string | undefined>(undefined);
  const [pendingAttachments, setPendingAttachments] = useState<FileObj[]>([]);

  useEffect(() => {
    const plugin = shareTargetPlugin();
    if (!plugin) return;

    let cancelled = false;
    void takePendingShare(plugin).then((payload) => {
      if (!cancelled && payload) {
        if (typeof payload === 'string') {
          setPendingText(payload);
        } else {
          setPendingText(payload.text);
          // Convert attachments for the composer
          setPendingAttachments(payload.attachments?.map((a) => ({
            name: a.name,
            type: a.mimeType,
            size: a.size,
            uri: a.uri,
          })) || []);
        }
      }
    });

    let remove: (() => void) | undefined;
    void plugin
      .addListener('shareReceived', (payload) => {
        const text = typeof payload?.text === 'string' ? payload.text : undefined;
        const attachments = payload.attachments || [];
        const mappedAttachments = attachments.map((a) => ({
          name: a.name,
          type: a.mimeType,
          size: a.size,
          uri: a.uri,
        }));
        if (text || attachments.length) {
          setPendingText(text);
          setPendingAttachments(mappedAttachments);
        }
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
  if (!pendingText && pendingAttachments.length === 0) return null;
  if (!token) return null;

  const close = () => {
    setPendingText(undefined);
    setPendingAttachments([]);
    void shareTargetPlugin()?.clear();
  };

  const choose = (chatToken: string) => {
    const text = pendingText;
    const attachments = pendingAttachments;
    setPendingText(undefined);
    setPendingAttachments([]);
    void shareTargetPlugin()?.clear();
    stageShare(chatToken, text, attachments);
    navigate(`/family?chat=${encodeURIComponent(chatToken)}`);
  };

  return (
    <ShareTargetSheet
      text={pendingText}
      attachments={pendingAttachments}
      onChoose={choose}
      onClose={close}
    />
  );
}