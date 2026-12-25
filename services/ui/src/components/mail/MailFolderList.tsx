import { Folder } from 'lucide-react';
import { cn } from '../../lib/utils';
import { folderLabel, type MailFolder } from '../../lib/mail';

/**
 * The mailbox's folders, as a sidebar on wide screens and the drawer's content
 * on a phone. Names come from the server; INBOX reads as Inbox.
 */
export default function MailFolderList({
  folders,
  active,
  onSelect,
  loading,
  error,
  onRetry,
}: {
  folders: MailFolder[];
  active: string;
  onSelect: (name: string) => void;
  loading?: boolean;
  error?: boolean;
  onRetry?: () => void;
}) {
  return (
    <nav className="glass-panel rounded-2xl border border-white/10 p-2" aria-label="Mail folders" data-testid="mail-folders">
      <h2 className="px-2 py-1 text-xs font-semibold uppercase tracking-wide text-slate-400">Folders</h2>
      {loading && <p className="px-2 py-1 text-sm text-slate-400">Loading folders...</p>}
      {error && (
        <button type="button" onClick={onRetry} className="min-h-11 w-full rounded-xl px-2 py-1 text-left text-sm text-red-300">
          Could not load folders. Try again
        </button>
      )}
      <ul className="space-y-1">
        {folders.map((folder) => (
          <li key={folder.name}>
            <button
              type="button"
              onClick={() => onSelect(folder.name)}
              aria-current={folder.name === active ? 'page' : undefined}
              className={cn(
                'flex min-h-11 w-full items-center gap-2 rounded-xl px-2 text-left text-sm',
                folder.name === active
                  ? 'bg-purple-500/20 font-semibold text-purple-100'
                  : 'text-slate-300 hover:bg-white/5 hover:text-white',
              )}
            >
              <Folder size={16} className="shrink-0" aria-hidden />
              <span className="min-w-0 break-words">{folderLabel(folder)}</span>
            </button>
          </li>
        ))}
      </ul>
    </nav>
  );
}
