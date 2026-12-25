import { ChevronLeft, ChevronRight, Flag, MailOpen } from 'lucide-react';
import { cn } from '../../lib/utils';
import { mailDate, type MailMessageSummary } from '../../lib/mail';
import { EmptyState, ErrorRetry } from '../ui/StateViews';

/**
 * One page of the folder's messages (newest first, the server's order), or the
 * matching messages when a search is active. Paging is only offered for a
 * folder listing: a search answer is one page by design.
 *
 * Selecting several messages for an action works alongside opening one: the
 * checkbox picks the message, the row itself still opens it.
 */
export default function MailMessageList({
  messages,
  selectedUid,
  onSelect,
  loading,
  error,
  onRetry,
  page,
  pageSize,
  total,
  onPage,
  pageable = true,
  searching = false,
  query = '',
  selectedUids = [],
  onToggleSelect,
  onClearSelection,
  onAct,
  acting = false,
}: {
  messages: MailMessageSummary[];
  selectedUid: number | null;
  onSelect: (uid: number) => void;
  loading?: boolean;
  error?: boolean;
  onRetry?: () => void;
  page: number;
  pageSize: number;
  total: number;
  onPage: (page: number) => void;
  pageable?: boolean;
  searching?: boolean;
  query?: string;
  selectedUids?: number[];
  onToggleSelect?: (uid: number, checked: boolean) => void;
  onClearSelection?: () => void;
  onAct?: (action: 'archive' | 'delete' | 'mark_read' | 'mark_unread') => void;
  acting?: boolean;
}) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const hasSelection = selectedUids.length > 0 && Boolean(onAct);

  return (
    <section className="glass-panel flex min-h-[24rem] flex-col rounded-2xl border border-white/10" aria-label="Messages" data-testid="mail-messages">
      {hasSelection && (
        <div
          className="flex flex-wrap items-center gap-2 border-b border-white/10 bg-purple-500/10 p-2"
          data-testid="mail-selection-bar"
        >
          <span className="text-sm text-slate-200">
            {selectedUids.length} selected
          </span>
          <button
            type="button"
            disabled={acting}
            onClick={() => onAct?.('mark_read')}
            className="inline-flex min-h-11 items-center gap-1 rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-slate-200 hover:bg-white/10 disabled:opacity-40"
          >
            Mark read
          </button>
          <button
            type="button"
            disabled={acting}
            onClick={() => onAct?.('mark_unread')}
            className="inline-flex min-h-11 items-center gap-1 rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-slate-200 hover:bg-white/10 disabled:opacity-40"
          >
            Mark unread
          </button>
          <button
            type="button"
            disabled={acting}
            onClick={() => onAct?.('archive')}
            className="inline-flex min-h-11 items-center gap-1 rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-slate-200 hover:bg-white/10 disabled:opacity-40"
          >
            Archive
          </button>
          <button
            type="button"
            disabled={acting}
            onClick={() => onAct?.('delete')}
            className="inline-flex min-h-11 items-center gap-1 rounded-xl border border-rose-400/30 bg-rose-500/10 px-3 text-sm text-rose-200 hover:bg-rose-500/20 disabled:opacity-40"
          >
            Delete
          </button>
          <button
            type="button"
            disabled={acting}
            onClick={() => onClearSelection?.()}
            className="ml-auto inline-flex min-h-11 items-center gap-1 rounded-xl px-3 text-sm text-slate-300 hover:bg-white/5 disabled:opacity-40"
          >
            Clear
          </button>
        </div>
      )}
      {loading && (
        <div role="status" aria-label="Loading messages" className="space-y-2 p-3">
          {[0, 1, 2, 3].map((row) => (
            <div key={row} className="skeleton h-16 w-full rounded-xl" />
          ))}
        </div>
      )}
      {error && (
        <div className="p-3">
          <ErrorRetry title="Could not load your messages" onRetry={onRetry} />
        </div>
      )}
      {!loading && !error && messages.length === 0 && (
        <div className="p-3">
          {searching ? (
            <EmptyState
              icon={<MailOpen size={28} />}
              title={`No messages match "${query}"`}
              detail="Try a shorter word, or clear the search to see the folder again."
              testId="mail-search-empty"
            />
          ) : (
            <EmptyState
              icon={<MailOpen size={28} />}
              title="Nothing in this folder"
              detail="New mail will appear here."
              testId="mail-folder-empty"
            />
          )}
        </div>
      )}
      {messages.length > 0 && (
        <ul className="divide-y divide-white/5" aria-label="Message list">
          {messages.map((message) => {
            const checked = selectedUids.includes(message.uid);
            return (
              <li key={message.uid} className={cn(checked && 'bg-purple-500/10')}>
                <div className="flex items-stretch">
                  {onToggleSelect && (
                    <label className="flex min-h-16 shrink-0 cursor-pointer items-center pl-3 pr-1">
                      <span className="sr-only">Select {message.subject || 'message'}</span>
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={(event) => onToggleSelect(message.uid, event.target.checked)}
                        className="h-5 w-5 accent-purple-500"
                        data-testid={`mail-select-${message.uid}`}
                      />
                    </label>
                  )}
                  <button
                    type="button"
                    onClick={() => onSelect(message.uid)}
                    aria-current={selectedUid === message.uid ? 'true' : undefined}
                    className={cn(
                      'flex w-full min-h-16 flex-col gap-0.5 px-3 py-2 text-left',
                      selectedUid === message.uid ? 'bg-purple-500/15' : 'hover:bg-white/5',
                    )}
                  >
                    <span className="flex items-center gap-2">
                      <span
                        className={cn('min-w-0 flex-1 truncate text-sm', message.seen ? 'text-slate-300' : 'font-semibold text-white')}
                      >
                        {message.sender || 'Unknown sender'}
                      </span>
                      {message.flagged && <Flag size={13} className="shrink-0 text-amber-300" aria-label="Flagged" />}
                      <time className="shrink-0 text-xs text-slate-500">{mailDate(message.date)}</time>
                    </span>
                    <span className={cn('truncate text-sm', message.seen ? 'text-slate-400' : 'text-slate-100')}>
                      {message.subject || '(no subject)'}
                    </span>
                    {message.snippet && <span className="truncate text-xs text-slate-500">{message.snippet}</span>}
                    {!message.seen && <span className="sr-only">Unread</span>}
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
      {pageable && !loading && !error && total > pageSize && (
        <div className="mt-auto flex items-center justify-between gap-2 border-t border-white/5 p-2">
          <button
            type="button"
            onClick={() => onPage(page - 1)}
            disabled={page <= 1}
            className="inline-flex min-h-11 items-center gap-1 rounded-xl px-3 text-sm text-slate-300 hover:bg-white/5 disabled:opacity-40"
          >
            <ChevronLeft size={16} aria-hidden /> Newer
          </button>
          <span className="text-xs text-slate-400">
            Page {page} of {pages}
          </span>
          <button
            type="button"
            onClick={() => onPage(page + 1)}
            disabled={page >= pages}
            className="inline-flex min-h-11 items-center gap-1 rounded-xl px-3 text-sm text-slate-300 hover:bg-white/5 disabled:opacity-40"
          >
            Older <ChevronRight size={16} aria-hidden />
          </button>
        </div>
      )}
    </section>
  );
}
