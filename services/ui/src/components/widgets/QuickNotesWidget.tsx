import { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { FileText, Plus, Trash2, Loader2 } from 'lucide-react';
import type { IWidgetProps } from '../../types/widget';
import { api } from '../../services/api';
import { WidgetCard } from './WidgetCard';
import { useSendAsPref } from '../chat/sendAsPref';
import toast from 'react-hot-toast';
import { confirmDialog } from '../ui/confirmDialog';

interface NoteItem {
  id: string;
  title: string;
  path?: string;
  content: string;
  category: string;
}

const STORAGE = 'nextcloud';

const QuickNotesWidget = ({ settingsButton }: IWidgetProps) => {
  const navigate = useNavigate();
  const [notes, setNotes] = useState<NoteItem[]>([]);
  const [newNote, setNewNote] = useState('');
  const [newTitle, setNewTitle] = useState('');
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // Same account choice as the Notes page, and the same default: your own
  // notes. Admins who switched Notes to the shared account see it here too.
  const { data: me } = useQuery({ queryKey: ['me'], queryFn: () => api.getMe(), staleTime: 300_000 });
  const [sendAs] = useSendAsPref(Boolean(me?.is_admin), 'notes');
  const asUser = sendAs === 'admin' ? ('admin' as const) : undefined;

  const loadNotes = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const data = await api.listNotes({ storage: STORAGE, as_user: asUser });
      let loaded: NoteItem[] = [];
      if (typeof data === 'object' && data !== null) {
        // /execute/note wraps the listing in `detail.notes` on SUCCESS.
        // On FAILURE, `detail` may be a traceback array; surface the message.
        const resp = data as {
          status?: string;
          message?: string;
          detail?: { notes?: Array<{ title?: string; path?: string; modified?: string }> } | unknown;
        };
        const notesList =
          resp.detail && typeof resp.detail === 'object' && !Array.isArray(resp.detail)
            ? (resp.detail as { notes?: unknown }).notes
            : undefined;
        if (resp.status && resp.status !== 'SUCCESS') {
          throw new Error(resp.message || 'Failed to load notes');
        }
        if (Array.isArray(notesList)) {
          loaded = (notesList as Array<{ title?: string; path?: string }>).map((n, idx) => ({
            id: n.path ?? n.title ?? `note-${idx}`,
            path: n.path,
            title: n.title ?? 'Untitled',
            content: '',
            category: 'Quick',
          }));
        }
      }
      setNotes(loaded);
    } catch (err) {
      setNotes([]);
      setError(err instanceof Error ? err.message : 'Failed to load notes');
    } finally {
      setIsLoading(false);
    }
  }, [asUser]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- intentional fetch-on-mount
    loadNotes();
  }, [loadNotes]);

  const addNote = async () => {
    if (!newTitle.trim()) {
      toast.error('Please enter a title');
      return;
    }
    setSaving(true);
    try {
      const resp = await api.createNote({ title: newTitle, content: newNote, storage: STORAGE, as_user: asUser });
      if (resp.status !== 'SUCCESS') {
        throw new Error(resp.message || 'Failed to save note');
      }
      setNewTitle('');
      setNewNote('');
      toast.success('Note saved');
      // Reload rather than inventing a row: the saved note's real path is what
      // delete needs, and a made-up id left delete guessing by title.
      void loadNotes();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to save note');
    } finally {
      setSaving(false);
    }
  };

  const deleteNote = async (id: string) => {
    const note = notes.find((n) => n.id === id);
    if (!note) return;
    // Deletes the file from the notes storage, so it is not a one-tap action.
    if (!(await confirmDialog({ title: 'Delete this note?', body: `Delete "${note.title}"?`, confirmLabel: 'Delete', danger: true }))) return;
    // Optimistic removal
    setNotes((prev) => prev.filter((n) => n.id !== id));
    try {
      const resp = await api.deleteNote(note.title, STORAGE, note.path, asUser);
      if (resp.status !== 'SUCCESS') {
        throw new Error(resp.message || 'Failed to delete note');
      }
      toast.success('Note deleted');
    } catch (err) {
      // Re-add on failure
      setNotes((prev) => [note, ...prev]);
      toast.error(err instanceof Error ? err.message : 'Failed to delete note');
    }
  };

  return (
    <WidgetCard
      title="Quick Notes"
      icon="📝"
      isLoading={isLoading}
      error={error}
      onRetry={loadNotes}
      settingsButton={settingsButton}
      actions={
        notes.length > 0 || asUser ? (
          <span className="text-xs text-slate-500 font-mono">
            {asUser && <span className="text-amber-400 mr-1.5" title="Showing the shared Admin account's notes (change it on the Notes page)">Admin</span>}
            {notes.length > 0 && `${notes.length} note${notes.length !== 1 ? 's' : ''}`}
          </span>
        ) : undefined
      }
    >
      <div className="flex flex-col h-full gap-3">
        {/* Notes list */}
        <div className="flex-1 min-h-0 overflow-y-auto space-y-2 pr-0.5">
          {notes.length === 0 ? (
            <div className="flex flex-col items-center justify-center text-center py-6">
              <FileText size={28} className="text-slate-700 mb-2" />
              <p className="text-xs text-slate-500">No notes yet</p>
            </div>
          ) : (
            notes.map((note) => (
              <div
                key={note.id}
                role="button"
                tabIndex={0}
                onClick={() => navigate(`/notes?note=${encodeURIComponent(note.path ?? note.title)}`)}
                onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') navigate(`/notes?note=${encodeURIComponent(note.path ?? note.title)}`); }}
                title="Open in Notes"
                className="glass-card p-3 group cursor-pointer hover:border-purple-500/40"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="text-sm font-semibold text-white [overflow-wrap:anywhere]">{note.title}</p>
                    {note.content && (
                      <p data-preview className="text-xs text-slate-400 mt-0.5 line-clamp-2">{note.content}</p>
                    )}
                  </div>
                  <button
                    onClick={(e) => { e.stopPropagation(); deleteNote(note.id); }}
                    onKeyDown={(e) => e.stopPropagation()}
                    className="shrink-0 p-1 text-slate-600 hover:text-red-400 transition-colors opacity-100 md:opacity-0 md:group-hover:opacity-100 focus:opacity-100 pointer-coarse:opacity-100 pointer-coarse:min-h-11 pointer-coarse:min-w-11 pointer-coarse:flex pointer-coarse:items-center pointer-coarse:justify-center"
                    aria-label={`Delete ${note.title}`}
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              </div>
            ))
          )}
        </div>

        {/* Add note form */}
        <div className="shrink-0 space-y-2 pt-2 border-t border-white/5">
          <input
            type="text"
            value={newTitle}
            onChange={(e) => setNewTitle(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') addNote(); }}
            className="glass-input w-full px-3 py-2 text-base"
            aria-label="Note title"
            placeholder="Note title"
          />
          <textarea
            value={newNote}
            onChange={(e) => setNewNote(e.target.value)}
            className="glass-input w-full px-3 py-2 text-base resize-none"
            aria-label="Note content"
            placeholder="Note content"
            rows={2}
          />
          <button
            onClick={addNote}
            disabled={saving || !newTitle.trim()}
            className="glass-button w-full px-4 py-2 text-sm text-blue-400 hover:text-blue-300"
          >
            {saving ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />}
            {saving ? 'Saving...' : 'Save Note'}
          </button>
        </div>
      </div>
    </WidgetCard>
  );
};

export default QuickNotesWidget;
