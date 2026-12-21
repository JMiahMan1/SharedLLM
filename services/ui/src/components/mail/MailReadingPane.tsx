import { ArrowLeft, Paperclip } from 'lucide-react';
import { mailDate, mailReaderDocument, type MailMessageDetail } from '../../lib/mail';
import { ErrorRetry } from '../ui/StateViews';

/**
 * The reading pane. The HTML body is the mail service's sanitized output
 * (services/mail/sanitize.py) and is still rendered inside a locked-down
 * iframe: sandboxed with no allow flags, plus a CSP that forbids every network
 * load. So even a body that slipped past the sanitizer can run no script and
 * cannot phone home through a remote image.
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
}: {
  detail: MailMessageDetail | null;
  loading?: boolean;
  error?: boolean;
  onRetry?: () => void;
  onClose: () => void;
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
    <article className="glass-panel rounded-2xl border border-white/10" aria-label="Message" data-testid="mail-reading-pane">
      <header className="space-y-1 border-b border-white/5 p-4">
        <button
          type="button"
          onClick={onClose}
          className="mb-2 inline-flex min-h-11 items-center gap-1 rounded-xl text-sm text-slate-300 hover:text-white md:hidden"
        >
          <ArrowLeft size={16} aria-hidden /> Back to the list
        </button>
        <h2 className="text-lg font-bold text-white">{detail.subject || '(no subject)'}</h2>
        <p className="text-sm text-slate-300">{detail.sender}</p>
        <time className="block text-xs text-slate-500">{mailDate(detail.date)}</time>
      </header>

      {detail.attachments.length > 0 && (
        <section className="border-b border-white/5 p-4" aria-label="Attachments">
          <h3 className="mb-2 flex items-center gap-1 text-xs font-semibold uppercase tracking-wide text-slate-400">
            <Paperclip size={13} aria-hidden /> Attachments
          </h3>
          <ul className="space-y-1">
            {detail.attachments.map((attachment, index) => (
              <li key={`${attachment.filename}-${index}`} className="flex flex-wrap items-baseline gap-2 text-sm text-slate-300">
                <span className="min-w-0 break-all">{attachment.filename}</span>
                <span className="text-xs text-slate-500">
                  {attachment.content_type}
                  {attachment.size ? ` - ${sizeText(attachment.size)}` : ''}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <div className="p-2">
        {detail.html_body ? (
          <iframe
            title="Message content"
            sandbox=""
            referrerPolicy="no-referrer"
            srcDoc={mailReaderDocument(detail.html_body)}
            className="min-h-[50vh] w-full rounded-xl border border-white/5 bg-white"
            data-testid="mail-html-body"
          />
        ) : (
          <pre className="whitespace-pre-wrap break-words p-2 font-sans text-sm text-slate-200">{detail.text_body}</pre>
        )}
      </div>
    </article>
  );
}
