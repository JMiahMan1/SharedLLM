import { folderLabel, type MailFolder } from '../../lib/mail';

/** "Move to..." with the mailbox's own folders. The phone shows its own picker for it. */
export default function MailMoveSelect({
  folders,
  current,
  disabled = false,
  onMove,
}: {
  folders: MailFolder[];
  current: string;
  disabled?: boolean;
  onMove: (folder: string) => void;
}) {
  const others = folders.filter((folder) => folder.name !== current);
  if (others.length === 0) return null;
  return (
    <select
      aria-label="Move to a folder"
      value=""
      disabled={disabled}
      onChange={(event) => event.target.value && onMove(event.target.value)}
      className="min-h-11 w-32 rounded-xl border border-white/10 bg-slate-900 px-3 text-sm text-slate-200 disabled:opacity-40"
    >
      <option value="">Move to...</option>
      {others.map((folder) => (
        <option key={folder.name} value={folder.name}>
          {folderLabel(folder)}
        </option>
      ))}
    </select>
  );
}
