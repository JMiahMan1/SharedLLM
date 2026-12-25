import { useState } from 'react';

/** The name of a new album, or another name for one. */
export default function AlbumNameForm({ start = '', action, onSave, onCancel }: {
  start?: string;
  action: string;
  onSave: (title: string) => Promise<void>;
  onCancel: () => void;
}) {
  const [title, setTitle] = useState(start);
  const [busy, setBusy] = useState(false);
  const save = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    try {
      await onSave(title.trim());
    } finally {
      setBusy(false);
    }
  };
  return (
    <form onSubmit={(event) => void save(event)} className="space-y-3 rounded-xl bg-white/5 p-3" data-testid="album-name">
      <label className="block text-sm font-medium text-slate-200">
        Name of the album
        <input
          autoFocus value={title} onChange={(event) => setTitle(event.target.value)} maxLength={80} placeholder="Summer at the lake"
          className="mt-1 min-h-11 w-full rounded-xl border border-white/15 bg-slate-900 px-3 text-base text-white placeholder:text-slate-500"
        />
      </label>
      <div className="flex flex-wrap justify-end gap-2">
        <button type="button" onClick={onCancel} className="min-h-11 rounded-xl px-4 text-sm font-medium text-slate-200 hover:bg-white/10">Cancel</button>
        <button type="submit" disabled={busy || !title.trim()} className="min-h-11 rounded-xl bg-rose-600 px-4 text-sm font-semibold text-white disabled:opacity-50">{action}</button>
      </div>
    </form>
  );
}
