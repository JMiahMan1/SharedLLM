import { Archive, ArrowLeft, Download, Forward, Mail, MailOpen, Paperclip, Reply, Star, Trash2 } from 'lucide-react';
import { mailAttachmentUrl, mailDate, mailHasRemoteImages, mailReaderDocument, type MailAction, type MailFolder, type MailMessageDetail } from '../../lib/mail';
import MailMoveSelect from './MailMoveSelect';
import { ErrorRetry } from '../ui/StateViews';

/**
 * The reading pane. The HTML body is the mail service's sanitized output
 * (services/mail/sanitize.py) and is still rendered inside a locked-down
 * iframe: sandboxed with no allow flags, plus a CSP that forbids every network
 * load until the person asks to load images for this message (or enables
 * Always load images in Mail settings). Even then script and other network
 * loads remain blocked and a body that slipped past the sanitizer cannot phone
 * home accidentally through a remote image.
 */

function sizeText(bytes: number): string {
  if (!bytes) return '';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export default function MailReadingPane({
  detail,
  loading,
  error,
  onRetry,
  onClose,
  folder = 'INBOX',
  accountId = null,
  onReply,
  onForward,
  onAct,
  acting = false,
  folders = [],
  allowImages = false,
  onLoadImages,
}: {
  detail: MailMessageDetail | null;
  loading?: boolean;
  error?: boolean;
  onRetry?: () => void;
  onClose: () => void;
  folder?: string;
  accountId?: string | null;
  onReply?: (detail: MailMessageDetail) => void;
  onForward?: (detail: MailMessageDetail) => void;
  onAct?: (action: MailAction, detail: MailMessageDetail, target?: string) => void;
  acting?: boolean;
  folders?: MailFolder[];
  allowImages?: boolean;
  onLoadImages?: () => void;
}) {
  if (loading) {
    return (
      <section className="glass-panel rounded-2xl border border-white/10 p-4" aria-label="Message" data-testid="mail-reading-pane">
        <div role="status" aria-label="Loading message" className="space-y-2">
          <div className="skeleton h-5 w-2/3 rounded" />
          <div className="skeleton h-4 w-1/3 rounded" />
          <div className="skeleton h-48 w-full rounded-xl" />
        </div>
      </section>
    );
  }

  if (error) {
    return (
      <section className="glass-panel rounded-2xl border border-white/10 p-4" aria-label="Message" data-testid="mail-reading-pane">
        <ErrorRetry title="Could not open that message" onRetry={onRetry} />
      </section>
    );
  }

  if (!detail) {
    return (
      <section
        className="glass-panel hidden min-h-[24rem] items-center justify-center rounded-2xl border border-white/10 p-4 text-sm text-slate-400 md:flex"
        aria-label="Message"
        data-testid="mail-reading-pane"
      >
        Pick a message to read it here.
      </section>
    );
  }

  return (
    <article className="glass-panel min-w-0 rounded-2xl border border-white/10" aria-label="Message" data-testid="mail-reading-pane">
      <header className="space-y-1 border-b border-white/5 p-4">
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={onClose}
            className="inline-flex min-h-11 items-center gap-1 rounded-xl text-sm text-slate-300 hover:text-white md:hidden"
          >
            <ArrowLeft size={16} aria-hidden /> Back to the list
          </button>
          <div className="ml-auto flex flex-wrap gap-2">
            {onAct && (
              <>
                {detail.seen ? (
                  <button
                    type="button"
                    disabled={acting}
                    onClick={() => onAct('mark_unread', detail)}
                    className="inline-flex min-h-11 items-center gap-1 rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-slate-200 disabled:opacity-40"
                    title="Mark as unread"
                  >
                    <Mail size={14} aria-hidden /> <span className="sr-only sm:not-sr-only">Mark as unread</span>
                  </button>
                ) : (
                  <button
                    type="button"
                    disabled={acting}
                    onClick={() => onAct('mark_read', detail)}
                    className="inline-flex min-h-11 items-center gap-1 rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-slate-200 disabled:opacity-40"
                    title="Mark as read"
                  >
                    <MailOpen size={14} aria-hidden /> <span className="sr-only sm:not-sr-only">Mark as read</span>
                  </button>
                )}
                {detail.flagged ? (
                  <button
                    type="button"
                    disabled={acting}
                    onClick={() => onAct('unstar', detail)}
                    className="inline-flex min-h-11 items-center gap-1 rounded-xl border border-amber-300/40 bg-amber-400/15 px-3 text-sm text-amber-100 disabled:opacity-40"
                    title="Remove star"
                  >
                    <Star size={14} aria-hidden className="fill-amber-300 text-amber-300" /> <span className="sr-only sm:not-sr-only">Starred</span>
                  </button>
                ) : (
                  <button
                    type="button"
                    disabled={acting}
                    onClick={() => onAct('star', detail)}
                    className="inline-flex min-h-11 items-center gap-1 rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-slate-200 disabled:opacity-40"
                    title="Star this message"
                  >
                    <Star size={14} aria-hidden /> <span className="sr-only sm:not-sr-only">Star</span>
                  </button>
                )}
              </>
            )}
            {onReply && (
              <button type="button" onClick={() => onReply(detail)} className="inline-flex min-h-11 items-center gap-1 rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-slate-200">
                <Reply size={14} aria-hidden /> Reply
              </button>
            )}
            {onForward && (
              <button type="button" onClick={() => onForward(detail)} className="inline-flex min-h-11 items-center gap-1 rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-slate-200">
                <Forward size={14} aria-hidden /> Forward
              </button>
            )}
            {onAct && (
              <>
                <button
                  type="button"
                  disabled={acting}
                  onClick={() => onAct('archive', detail)}
                  className="inline-flex min-h-11 items-center gap-1 rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-slate-200 disabled:opacity-40"
                  title="Move to archive"
                >
                  <Archive size={14} aria-hidden /> <span className="sr-only sm:not-sr-only">Archive</span>
                </button>
                <MailMoveSelect folders={folders} current={folder} disabled={acting} onMove={(target) => onAct('move', detail, target)} />
                <button
                  type="button"
                  disabled={acting}
                  onClick={() => onAct('delete', detail)}
                  className="inline-flex min-h-11 items-center gap-1 rounded-xl border border-rose-400/30 bg-rose-500/10 px-3 text-sm text-rose-200 disabled:opacity-40"
                  title="Move to trash"
                >
                  <Trash2 size={14} aria-hidden /> <span className="sr-only sm:not-sr-only">Delete</span>
                </button>
              </>
            )}
          </div>
        </div>
        <h2 className="break-words text-lg font-bold text-white">{detail.subject || '(no subject)'}</h2>
        <div className="flex flex-wrap items-center gap-2">
          <p className="break-words text-sm text-slate-300">{detail.sender}</p>
          <span
            data-testid="mail-read-status"
            className={
              detail.seen
                ? 'rounded-full border border-white/10 bg-white/5 px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-slate-400'
                : 'rounded-full border border-sky-400/40 bg-sky-400/15 px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-sky-200'
            }
          >
            {detail.seen ? 'Read' : 'Unread'}
          </span>
        </div>
        <time className="block text-xs text-slate-500">{mailDate(detail.date)}</time>
      </header>

      {detail.attachments.length > 0 && (
        <section className="border-b border-white/5 p-4" aria-label="Attachments">
          <h3 className="mb-2 flex items-center gap-1 text-xs font-semibold uppercase tracking-wide text-slate-400">
            <Paperclip size={13} aria-hidden /> Attachments
          </h3>
          <ul className="space-y-1">
            {detail.attachments.map((attachment, index) => (
              <li key={`${attachment.filename}-${index}`} className="flex min-w-0 flex-wrap items-baseline gap-2 text-sm text-slate-300">
                <span className="min-w-0 break-all">{attachment.filename}</span>
                <span className="text-xs text-slate-500">
                  {attachment.content_type}
                  {attachment.size ? ` - ${sizeText(attachment.size)}` : ''}
                </span>
                <a
                  href={mailAttachmentUrl(detail.uid, index, folder, accountId)}
                  className="inline-flex items-center gap-1 text-xs text-blue-300 underline"
                  download
                >
                  <Download size={12} aria-hidden /> Download
                </a>
              </li>
            ))}
          </ul>
        </section>
      )}

      <div className="p-2">
        {detail.html_body ? (
          <>
            {!allowImages && mailHasRemoteImages(detail.html_body) && (
              <div
                data-testid="mail-blocked-images"
                className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-sm text-slate-300"
              >
                <span>Remote images are blocked to protect your privacy.</span>
                <button
                  type="button"
                  onClick={onLoadImages}
                  className="inline-flex min-h-11 items-center rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-white hover:bg-white/10"
                >
                  Load images
                </button>
              </div>
            )}
            <iframe
              title="Message content"
              sandbox=""
              referrerPolicy="no-referrer"
              srcDoc={mailReaderDocument(detail.html_body, allowImages)}
              className="min-h-[50vh] w-full rounded-xl border border-white/5 bg-white"
              data-testid="mail-html-body"
            />
          </>
        ) : (
          <pre className="whitespace-pre-wrap break-words p-2 font-sans text-sm text-slate-200">{detail.text_body}</pre>
        )}
      </div>
    </article>
  );
}
