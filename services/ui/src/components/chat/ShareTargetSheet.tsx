import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Search, X, FileText, ImageIcon } from 'lucide-react';
import { api } from '../../services/api';
import { useDialogFocus } from '../../lib/focusTrap';
import ConversationAvatar from './ConversationAvatar';
import { detailList, type TalkConversation } from './chatModel';
import { useFamilyDirectory } from './familyDirectory';
import { formatBytes } from './chatModel';

/** An attachment shared from another app. */
export interface SharedAttachment {
  name: string;
  type: string;
  size: number;
  uri: string;
}

/** Pick a family conversation for a text or attachment shared in from another app.
 * Nothing is sent here: choosing opens the chat with the content in the field.
 */
export default function ShareTargetSheet({
  text,
  attachments,
  onChoose,
  onClose,
}: {
  text?: string;
  attachments?: SharedAttachment[];
  onChoose: (token: string) => void;
  onClose: () => void;
}) {
  const panelRef = useDialogFocus<HTMLDivElement>(true, onClose);
  const people = useFamilyDirectory();
  const [query, setQuery] = useState('');
  const { data: conversations = [], isLoading, isError } = useQuery({
    queryKey: ['talk-conversations'],
    queryFn: () => api.getTalkConversations(),
    select: (response) =>
      detailList<TalkConversation>(response, 'conversations').filter((c) => !c.private),
  });

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    const sorted = [...conversations].sort(
      (a, b) =>
        (b.last_message_timestamp ?? b.last_activity ?? 0) -
        (a.last_message_timestamp ?? a.last_activity ?? 0),
    );
    if (!q) return sorted;
    return sorted.filter((c) => (c.display_name || '').toLowerCase().includes(q));
  }, [conversations, query]);

  // Build the preview: text and/or attachments
  const hasAttachments = attachments && attachments.length > 0;
  const attachmentCount = attachments?.length ?? 0;

  const previewText = text || (hasAttachments ? `${attachmentCount} file${attachmentCount > 1 ? 's' : ''}` : '');
  const isImageOrVideo = (mimeType?: string) => mimeType?.startsWith('image/') || mimeType?.startsWith('video/');

  return (
    <div
      className="fixed inset-0 z-[90] flex items-end sm:items-center sm:justify-center"
      role="dialog"
      aria-modal="true"
      aria-label="Share to"
    >
      <button
        type="button"
        aria-label="Close"
        onClick={onClose}
        className="absolute inset-0 bg-black/60 backdrop-blur-sm"
      />
      <div
        ref={panelRef}
        tabIndex={-1}
        className="relative flex h-[100dvh] w-full flex-col bg-slate-950 p-4 pb-[max(1rem,var(--safe-bottom))] outline-none sm:h-[min(100dvh,52rem)] sm:max-w-md sm:rounded-2xl sm:border sm:border-white/10"
        data-testid="share-target-sheet"
      >
        <div className="mb-3 flex items-center gap-2">
          <h2 className="flex-1 text-base font-bold text-white">Share to</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="flex min-h-11 min-w-11 items-center justify-center rounded-xl text-slate-400 hover:text-white"
            data-testid="share-target-cancel"
          >
            <X size={16} />
          </button>
        </div>

        {/* Preview of what's being shared */}
        {(previewText || hasAttachments) && (
          <div className="mb-3 rounded-xl border border-white/10 bg-white/5 p-3">
            {text && (
              <p
                className="mb-2 text-xs text-slate-300"
                data-testid="share-target-text-preview"
                data-preview
              >
                {text.length > 160 ? `${text.slice(0, 160)}...` : text}
              </p>
            )}
            {attachments && attachments.length > 0 && (
              <div className="space-y-2" data-testid="share-target-attachments">
                {attachments.slice(0, 5).map((a, idx) => (
                  <div
                    key={idx}
                    className="flex items-center gap-2 rounded-lg bg-white/10 p-2 text-xs"
                    data-testid={`share-target-attachment-${idx}`}
                  >
                    {isImageOrVideo(a.type) ? (
                      <ImageIcon size={14} className="text-sky-300" />
                    ) : (
                      <FileText size={14} className="text-amber-300" />
                    )}
                    <span className="flex-1 truncate" title={a.name}>
                      {a.name}
                    </span>
                    <span className="text-slate-400">({formatBytes(a.size)})</span>
                  </div>
                ))}
                {attachments.length > 5 && (
                  <p className="text-xs text-slate-400">
                    +{attachments.length - 5} more
                  </p>
                )}
              </div>
            )}
          </div>
        )}

        <label className="relative mb-2 block">
          <Search
            size={14}
            className="pointer-events-none absolute left-3 top-1/2 z-10 -translate-y-1/2 text-slate-400"
          />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search"
            aria-label="Search conversations"
            className="glass-input w-full rounded-full pl-8 text-base"
            data-testid="share-target-search"
          />
        </label>

        <ul className="min-h-0 flex-1 overflow-y-auto overscroll-contain" aria-label="Conversations">
          {isLoading && <li className="px-1 py-3 text-sm text-slate-400">Loading conversations...</li>}
          {isError && (
            <li className="px-1 py-3 text-sm text-red-300">Could not load your conversations.</li>
          )}
          {!isLoading && !isError && visible.length === 0 && (
            <li className="px-1 py-3 text-sm text-slate-400">No conversations found.</li>
          )}
          {visible.map((c) => (
            <li key={c.token}>
              <button
                type="button"
                onClick={() => onChoose(c.token)}
                className="flex min-h-14 w-full items-center gap-3 rounded-2xl px-2 py-2.5 text-left hover:bg-white/5"
                data-testid="share-target-row"
                data-token={c.token}
              >
                <ConversationAvatar conversation={c} people={people} size={48} />
                <span className="min-w-0 flex-1 break-words text-[15px] font-semibold text-slate-100">
                  {c.display_name || c.token}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}