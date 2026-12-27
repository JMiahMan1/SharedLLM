import { useCallback, useEffect, useMemo, useState } from 'react';
import { isAxiosError } from 'axios';
import {
  ArrowLeft,
  ChevronRight,
  CloudDownload,
  CloudUpload,
  FileText,
  Folder,
  Loader2,
  RefreshCw,
  Search,
  Send,
} from 'lucide-react';
import toast from 'react-hot-toast';
import Modal from '../ui/Modal';
import { api, type Workspace } from '../../services/api';
import { confirmDialog } from '../ui/confirmDialog';

type NextcloudEntry = { name: string; path: string; is_dir: boolean; size?: number; modified?: string };

type NoteSummary = { title: string; path: string; size?: number; modified?: string; content?: string };

function slugifyNote(value: string): string {
  const slug = value
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '');
  return slug || 'note';
}

function defaultNoteDest(note: { title?: string; path?: string }): string {
  const base = note.path?.split('/').pop()?.replace(/\.md$/i, '') || note.title || 'note';
  return `notes/${slugifyNote(base)}.md`;
}

function basename(path: string): string {
  const parts = path.split('/').filter(Boolean);
  return parts[parts.length - 1] || path;
}

function parentPath(path: string): string {
  const clean = path.replace(/\/+$/, '');
  const idx = clean.lastIndexOf('/');
  if (idx <= 0) return '/';
  return clean.slice(0, idx);
}

function joinRemote(base: string, name: string): string {
  const clean = base === '/' ? '' : base.replace(/\/+$/, '');
  return `${clean}/${name}`.replace(/\/+/g, '/');
}

function statusFromError(err: unknown): number | undefined {
  if (isAxiosError(err)) return err.response?.status;
  return undefined;
}

function messageFromError(err: unknown, fallback: string): string {
  if (isAxiosError(err)) {
    const data = err.response?.data as { message?: string; detail?: string } | undefined;
    return data?.message || data?.detail || err.message || fallback;
  }
  if (err instanceof Error) return err.message;
  return fallback;
}

function useWorkspaces(open: boolean) {
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [loading, setLoading] = useState(open);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const ws = await api.getWorkspaces();
      setWorkspaces(ws);
    } catch (err) {
      setError(messageFromError(err, 'Could not load workspaces'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    void (async () => {
      try {
        const ws = await api.getWorkspaces();
        if (!cancelled) {
          setWorkspaces(ws);
          setError('');
        }
      } catch (err) {
        if (!cancelled) setError(messageFromError(err, 'Could not load workspaces'));
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [open]);

  return { workspaces, loading, error, reload: load };
}

function WorkspacePicker({
  workspaces,
  loading,
  error,
  value,
  onChange,
  onReload,
}: {
  workspaces: Workspace[];
  loading: boolean;
  error: string;
  value: string;
  onChange: (id: string) => void;
  onReload: () => void;
}) {
  return (
    <label className="block text-sm text-slate-300">
      <span className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-400">Target workspace</span>
      <div className="flex gap-2">
        <select
          value={value}
          onChange={(e) => onChange(e.target.value)}
          className="min-h-11 w-full rounded-xl border border-white/10 bg-black/30 px-3 text-sm text-slate-100 outline-none focus:border-indigo-400"
          disabled={loading}
          data-testid="workspace-transfer-target"
        >
          <option value="">Select a workspace</option>
          {workspaces.map((ws) => (
            <option key={ws.id} value={ws.id}>
              {ws.display_name || ws.id}
            </option>
          ))}
        </select>
        <button
          type="button"
          onClick={onReload}
          className="flex min-h-11 min-w-11 items-center justify-center rounded-xl border border-white/10 bg-white/5 text-slate-300 hover:bg-white/10"
          aria-label="Reload workspaces"
        >
          <RefreshCw size={16} className={loading ? 'animate-spin' : ''} />
        </button>
      </div>
      {error && <p className="mt-1 text-xs text-rose-300">{error}</p>}
    </label>
  );
}

function SendNoteToWorkspaceContent({
  onClose,
  note,
  onSent,
}: {
  onClose: () => void;
  note: { title: string; path?: string; storage?: string } | null;
  onSent?: (destPath: string, workspaceId: string) => void;
}) {
  const { workspaces, loading, error, reload } = useWorkspaces(true);
  const [workspaceId, setWorkspaceId] = useState('');
  const [destPath, setDestPath] = useState(() => (note ? defaultNoteDest(note) : ''));
  const [sending, setSending] = useState(false);

  const submit = async (overwriteWorkspace = false) => {
    if (!note || !workspaceId) return;
    const cleanDest = destPath.trim();
    if (!cleanDest) {
      toast.error('Choose a destination path');
      return;
    }
    setSending(true);
    try {
      const res = await api.sendNoteToWorkspace({
        workspace_id: workspaceId,
        title: note.title,
        path: note.path,
        storage: note.storage,
        dest_path: cleanDest,
        overwrite_workspace: overwriteWorkspace,
      });
      toast.success(res.message || `Copied note to workspace as ${cleanDest}`);
      onSent?.(cleanDest, workspaceId);
      onClose();
    } catch (err) {
      if (statusFromError(err) === 409) {
        const overwrite = await confirmDialog({
          title: 'File already exists in workspace',
          body: `${cleanDest} already exists in the selected workspace. Overwrite the workspace copy, or cancel to rename the destination.`,
          confirmLabel: 'Overwrite workspace copy',
          cancelLabel: 'Rename',
          danger: true,
        });
        if (overwrite) {
          await submit(true);
        }
      } else {
        toast.error(messageFromError(err, 'Could not send note to workspace'));
      }
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="space-y-4" data-testid="send-note-to-workspace-modal">
      <p className="text-sm text-slate-400">
        Create an editable copy of this note in a workspace. The original note stays untouched.
      </p>
      <WorkspacePicker
        workspaces={workspaces}
        loading={loading}
        error={error}
        value={workspaceId}
        onChange={setWorkspaceId}
        onReload={() => void reload()}
      />
      <label className="block text-sm text-slate-300">
        <span className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-400">Destination path</span>
        <input
          value={destPath}
          onChange={(e) => setDestPath(e.target.value)}
          className="min-h-11 w-full rounded-xl border border-white/10 bg-black/30 px-3 text-sm text-slate-100 outline-none focus:border-indigo-400"
          placeholder="notes/my-note.md"
          data-testid="send-note-dest-path"
        />
      </label>
      <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <button type="button" onClick={onClose} className="min-h-11 rounded-xl px-4 text-sm text-slate-300 hover:bg-white/5">
          Cancel
        </button>
        <button
          type="button"
          disabled={sending || !workspaceId || !note}
          onClick={() => void submit(false)}
          className="inline-flex min-h-11 items-center justify-center gap-2 rounded-xl bg-indigo-600 px-4 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-40"
          data-testid="send-note-to-workspace-submit"
        >
          {sending ? <Loader2 size={16} className="animate-spin" /> : <Send size={16} />}
          Copy to workspace
        </button>
      </div>
    </div>
  );
}

export function SendNoteToWorkspaceModal({
  open,
  onClose,
  note,
  onSent,
}: {
  open: boolean;
  onClose: () => void;
  note: { title: string; path?: string; storage?: string } | null;
  onSent?: (destPath: string, workspaceId: string) => void;
}) {
  return (
    <Modal isOpen={open} onClose={onClose} title="Send to workspace" size="lg">
      {open ? (
        <SendNoteToWorkspaceContent
          key={note?.path ?? note?.title ?? 'note'}
          onClose={onClose}
          note={note}
          onSent={onSent}
        />
      ) : null}
    </Modal>
  );
}

function PullNotesContent({
  onClose,
  workspaceId,
  onImported,
}: {
  onClose: () => void;
  workspaceId: string;
  onImported?: () => void;
}) {
  const [notes, setNotes] = useState<NoteSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [importing, setImporting] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const res = await api.listNotes({ storage: 'nextcloud', previews: false });
        const list = (res?.detail?.notes as NoteSummary[] | undefined) || [];
        if (!cancelled) setNotes(Array.isArray(list) ? list : []);
      } catch (err) {
        if (!cancelled) setError(messageFromError(err, 'Could not load notes'));
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return notes;
    return notes.filter((n) => n.title.toLowerCase().includes(q) || n.path.toLowerCase().includes(q));
  }, [notes, search]);

  const toggle = (path: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });
  };

  const submit = async () => {
    const chosen = notes.filter((n) => selected.has(n.path));
    if (chosen.length === 0) {
      toast.error('Select at least one note');
      return;
    }
    setImporting(true);
    let ok = 0;
    try {
      for (const note of chosen) {
        let overwriteWorkspace = false;
        let done = false;
        while (!done) {
          try {
            await api.sendNoteToWorkspace({
              workspace_id: workspaceId,
              title: note.title,
              path: note.path,
              storage: 'nextcloud',
              dest_path: defaultNoteDest(note),
              overwrite_workspace: overwriteWorkspace,
            });
            ok += 1;
            done = true;
          } catch (err) {
            if (statusFromError(err) === 409 && !overwriteWorkspace) {
              const overwrite = await confirmDialog({
                title: 'File already exists in workspace',
                body: `${defaultNoteDest(note)} already exists in this workspace. Overwrite the workspace copy?`,
                confirmLabel: 'Overwrite workspace copy',
                cancelLabel: 'Skip this note',
                danger: true,
              });
              if (overwrite) {
                overwriteWorkspace = true;
                continue;
              }
              done = true;
            } else {
              toast.error(messageFromError(err, `Could not copy ${note.title}`));
              done = true;
            }
          }
        }
      }
      if (ok > 0) {
        toast.success(ok === 1 ? 'Copied 1 note into the workspace' : `Copied ${ok} notes into the workspace`);
        onImported?.();
        onClose();
      }
    } finally {
      setImporting(false);
    }
  };

  return (
    <div className="space-y-4" data-testid="pull-notes-modal">
      <p className="text-sm text-slate-400">
        Copy notes into this workspace. The original notes stay untouched.
      </p>
      <div className="relative">
        <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
        <input
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search notes"
          aria-label="Search notes"
          data-no-writing-help="true"
          autoCorrect="off"
          autoCapitalize="off"
          spellCheck={false}
          className="min-h-11 w-full rounded-xl border border-white/10 bg-black/30 pl-9 pr-3 text-sm text-slate-100 outline-none focus:border-indigo-400"
          data-testid="pull-notes-search"
        />
      </div>
      <div className="max-h-[50vh] overflow-y-auto rounded-xl border border-white/10 bg-black/20">
        {loading ? (
          <div className="flex items-center justify-center gap-2 p-6 text-sm text-slate-400">
            <Loader2 size={16} className="animate-spin" /> Loading notes...
          </div>
        ) : error ? (
          <div className="p-4 text-sm text-rose-300">{error}</div>
        ) : filtered.length === 0 ? (
          <div className="p-4 text-sm text-slate-400">No notes found.</div>
        ) : (
          <ul className="divide-y divide-white/5">
            {filtered.map((note) => {
              const checked = selected.has(note.path);
              return (
                <li key={note.path}>
                  <label className="flex min-h-11 cursor-pointer items-center gap-3 px-3 py-2 hover:bg-white/5">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggle(note.path)}
                      className="h-4 w-4 rounded border-white/20 bg-black/30"
                      data-testid={`pull-note-${note.path}`}
                    />
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-sm text-slate-100">{note.title}</div>
                      <div className="truncate text-xs text-slate-500">{note.path}</div>
                    </div>
                  </label>
                </li>
              );
            })}
          </ul>
        )}
      </div>
      <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <button type="button" onClick={onClose} className="min-h-11 rounded-xl px-4 text-sm text-slate-300 hover:bg-white/5">
          Cancel
        </button>
        <button
          type="button"
          disabled={importing || selected.size === 0}
          onClick={() => void submit()}
          className="inline-flex min-h-11 items-center justify-center gap-2 rounded-xl bg-indigo-600 px-4 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-40"
          data-testid="pull-notes-submit"
        >
          {importing ? <Loader2 size={16} className="animate-spin" /> : <CloudDownload size={16} />}
          Copy into workspace
        </button>
      </div>
    </div>
  );
}

export function PullNotesModal({
  open,
  onClose,
  workspaceId,
  onImported,
}: {
  open: boolean;
  onClose: () => void;
  workspaceId: string;
  onImported?: () => void;
}) {
  return (
    <Modal isOpen={open} onClose={onClose} title="Pull notes" size="2xl">
      {open ? <PullNotesContent key={workspaceId} onClose={onClose} workspaceId={workspaceId} onImported={onImported} /> : null}
    </Modal>
  );
}

function NextcloudBrowser({
  workspaceId,
  path,
  onPathChange,
  onPickFile,
  onPickFolder,
  selectedPath,
  mode,
}: {
  workspaceId: string;
  path: string;
  onPathChange: (path: string) => void;
  onPickFile?: (entry: NextcloudEntry) => void;
  onPickFolder?: (entry: NextcloudEntry) => void;
  selectedPath?: string;
  mode: 'import' | 'export';
}) {
  const [entries, setEntries] = useState<NextcloudEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const load = useCallback(async (targetPath: string) => {
    setLoading(true);
    setError('');
    try {
      const res = await api.listNextcloud(workspaceId, targetPath);
      setEntries(Array.isArray(res.entries) ? res.entries : []);
    } catch (err) {
      setError(messageFromError(err, 'Could not list Nextcloud folder'));
      setEntries([]);
    } finally {
      setLoading(false);
    }
  }, [workspaceId]);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const res = await api.listNextcloud(workspaceId, path);
        if (!cancelled) {
          setEntries(Array.isArray(res.entries) ? res.entries : []);
          setError('');
        }
      } catch (err) {
        if (!cancelled) {
          setError(messageFromError(err, 'Could not list Nextcloud folder'));
          setEntries([]);
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [path, workspaceId]);

  const crumbs = useMemo(() => {
    const clean = path === '/' ? '' : path.replace(/^\/+|\/+$/g, '');
    const parts = clean ? clean.split('/') : [];
    const out: Array<{ label: string; path: string }> = [{ label: 'Nextcloud', path: '/' }];
    let acc = '';
    for (const part of parts) {
      acc += `/${part}`;
      out.push({ label: part, path: acc });
    }
    return out;
  }, [path]);

  return (
    <div className="space-y-3" data-testid="nextcloud-browser">
      <div className="flex flex-wrap items-center gap-1 text-xs text-slate-400">
        {crumbs.map((crumb, i) => (
          <span key={crumb.path} className="inline-flex min-w-0 items-center gap-1">
            {i > 0 && <ChevronRight size={12} className="text-slate-600" />}
            <button
              type="button"
              onClick={() => onPathChange(crumb.path)}
              className="min-h-9 max-w-[10rem] truncate rounded-lg px-2 hover:bg-white/5 hover:text-slate-200"
              data-testid={`nextcloud-crumb-${i}`}
            >
              {crumb.label}
            </button>
          </span>
        ))}
      </div>
      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={() => onPathChange(parentPath(path))}
          disabled={path === '/'}
          className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-slate-200 hover:bg-white/10 disabled:opacity-40"
          data-testid="nextcloud-up"
        >
          <ArrowLeft size={15} /> Up
        </button>
        <button
          type="button"
          onClick={() => void load(path)}
          className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-xl border border-white/10 bg-white/5 text-slate-200 hover:bg-white/10"
          aria-label="Refresh Nextcloud folder"
        >
          <RefreshCw size={15} className={loading ? 'animate-spin' : ''} />
        </button>
        <div className="min-w-0 flex-1 truncate text-xs text-slate-500" title={path}>{path}</div>
      </div>
      <div className="max-h-[45vh] overflow-y-auto rounded-xl border border-white/10 bg-black/20">
        {loading ? (
          <div className="flex items-center justify-center gap-2 p-6 text-sm text-slate-400">
            <Loader2 size={16} className="animate-spin" /> Loading Nextcloud...
          </div>
        ) : error ? (
          <div className="p-4 text-sm text-rose-300">{error}</div>
        ) : entries.length === 0 ? (
          <div className="p-4 text-sm text-slate-400">This folder is empty.</div>
        ) : (
          <ul className="divide-y divide-white/5">
            {entries.map((entry) => {
              const selected = selectedPath === entry.path;
              return (
                <li key={entry.path} className={`flex items-stretch gap-2 px-2 py-1 ${selected ? 'bg-indigo-500/10' : ''}`}>
                  <button
                    type="button"
                    onClick={() => {
                      if (entry.is_dir) onPathChange(entry.path);
                      else onPickFile?.(entry);
                    }}
                    className="flex min-h-11 min-w-0 flex-1 items-center gap-3 rounded-lg px-2 text-left hover:bg-white/5"
                    data-testid={`nextcloud-entry-${entry.name}`}
                  >
                    {entry.is_dir ? <Folder size={16} className="shrink-0 text-amber-300" /> : <FileText size={16} className="shrink-0 text-slate-400" />}
                    <span className="min-w-0 flex-1 truncate text-sm text-slate-100">{entry.name}</span>
                    {entry.is_dir && <ChevronRight size={14} className="shrink-0 text-slate-600" />}
                  </button>
                  {mode === 'import' && (
                    <button
                      type="button"
                      onClick={() => (entry.is_dir ? onPickFolder?.(entry) : onPickFile?.(entry))}
                      className="my-1 inline-flex min-h-10 shrink-0 items-center rounded-lg border border-white/10 px-3 text-xs text-slate-200 hover:bg-white/10"
                      data-testid={`nextcloud-copy-${entry.name}`}
                    >
                      Copy
                    </button>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </div>
  );
}

function ImportFromNextcloudContent({
  onClose,
  workspaceId,
  onImported,
}: {
  onClose: () => void;
  workspaceId: string;
  onImported?: () => void;
}) {
  const [path, setPath] = useState('/');
  const [importing, setImporting] = useState(false);

  const doImport = async (entry: NextcloudEntry) => {
    setImporting(true);
    let overwriteWorkspace = false;
    try {
      for (;;) {
        try {
          const res = await api.importFromNextcloud({
            workspace_id: workspaceId,
            remote_path: entry.path,
            overwrite_workspace: overwriteWorkspace,
          });
          toast.success(res.message || `Imported ${entry.name} into the workspace`);
          onImported?.();
          onClose();
          return;
        } catch (err) {
          if (statusFromError(err) === 409 && !overwriteWorkspace) {
            const overwrite = await confirmDialog({
              title: 'File already exists in workspace',
              body: `${basename(entry.path)} already exists in this workspace. Overwrite the workspace copy?`,
              confirmLabel: 'Overwrite workspace copy',
              cancelLabel: 'Cancel',
              danger: true,
            });
            if (overwrite) {
              overwriteWorkspace = true;
              continue;
            }
            return;
          }
          throw err;
        }
      }
    } catch (err) {
      toast.error(messageFromError(err, 'Could not import from Nextcloud'));
    } finally {
      setImporting(false);
    }
  };

  return (
    <div className="space-y-4" data-testid="import-from-nextcloud-modal">
      <p className="text-sm text-slate-400">
        Browse Nextcloud and copy any file or folder into this workspace. The Nextcloud source stays untouched.
      </p>
      <NextcloudBrowser
        key={`${workspaceId}:${path}`}
        workspaceId={workspaceId}
        path={path}
        onPathChange={setPath}
        onPickFile={(entry) => void doImport(entry)}
        onPickFolder={(entry) => void doImport(entry)}
        mode="import"
      />
      {importing && (
        <div className="flex items-center gap-2 text-sm text-slate-300">
          <Loader2 size={16} className="animate-spin" /> Importing...
        </div>
      )}
      <div className="flex justify-end">
        <button type="button" onClick={onClose} className="min-h-11 rounded-xl px-4 text-sm text-slate-300 hover:bg-white/5">
          Close
        </button>
      </div>
    </div>
  );
}

export function ImportFromNextcloudModal({
  open,
  onClose,
  workspaceId,
  onImported,
}: {
  open: boolean;
  onClose: () => void;
  workspaceId: string;
  onImported?: () => void;
}) {
  return (
    <Modal isOpen={open} onClose={onClose} title="Import from Nextcloud" size="2xl">
      {open ? <ImportFromNextcloudContent key={workspaceId} onClose={onClose} workspaceId={workspaceId} onImported={onImported} /> : null}
    </Modal>
  );
}

function SendToNextcloudContent({
  onClose,
  workspaceId,
  workspacePath,
  onSent,
}: {
  onClose: () => void;
  workspaceId: string;
  workspacePath: string;
  onSent?: () => void;
}) {
  const [browserPath, setBrowserPath] = useState('/');
  const [remotePath, setRemotePath] = useState(() => joinRemote('/', basename(workspacePath)));
  const [sending, setSending] = useState(false);
  const [conflict, setConflict] = useState(false);

  const pickFolder = (folderPath: string) => {
    setBrowserPath(folderPath);
    setRemotePath(joinRemote(folderPath, basename(workspacePath)));
    setConflict(false);
  };

  const submit = async (overwrite: boolean) => {
    const dest = remotePath.trim();
    if (!dest) {
      toast.error('Choose a Nextcloud destination path');
      return;
    }
    setSending(true);
    try {
      const res = await api.exportToNextcloud({
        workspace_id: workspaceId,
        workspace_path: workspacePath,
        remote_path: dest,
        overwrite,
      });
      toast.success(res.message || `Sent ${basename(workspacePath)} to Nextcloud`);
      onSent?.();
      onClose();
    } catch (err) {
      if (statusFromError(err) === 409) {
        setConflict(true);
      } else {
        toast.error(messageFromError(err, 'Could not send to Nextcloud'));
      }
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="space-y-4" data-testid="send-to-nextcloud-modal">
      <p className="text-sm text-slate-400">
        Copy this workspace file or folder to Nextcloud. The workspace copy stays untouched.
      </p>
      <NextcloudBrowser
        key={`${workspaceId}:${browserPath}`}
        workspaceId={workspaceId}
        path={browserPath}
        onPathChange={pickFolder}
        onPickFolder={(entry) => pickFolder(entry.path)}
        mode="export"
      />
      <label className="block text-sm text-slate-300">
        <span className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-400">Nextcloud destination path</span>
        <input
          value={remotePath}
          onChange={(e) => {
            setRemotePath(e.target.value);
            setConflict(false);
          }}
          className="min-h-11 w-full rounded-xl border border-white/10 bg-black/30 px-3 text-sm text-slate-100 outline-none focus:border-indigo-400"
          placeholder="/Documents/file.txt"
          data-testid="send-to-nextcloud-path"
        />
      </label>
      {conflict && (
        <div className="rounded-xl border border-amber-400/30 bg-amber-500/10 p-3 text-sm text-amber-100" data-testid="send-to-nextcloud-conflict">
          <p className="font-medium">Destination already exists in Nextcloud.</p>
          <p className="mt-1 text-amber-200/90">
            Overwriting will replace the existing Nextcloud file or folder at {remotePath.trim()}. This only affects the Nextcloud copy.
          </p>
          <button
            type="button"
            disabled={sending}
            onClick={() => void submit(true)}
            className="mt-3 inline-flex min-h-11 items-center justify-center gap-2 rounded-xl bg-amber-500 px-4 text-sm font-medium text-slate-950 hover:bg-amber-400 disabled:opacity-40"
            data-testid="send-to-nextcloud-overwrite"
          >
            {sending ? <Loader2 size={16} className="animate-spin" /> : <CloudUpload size={16} />}
            Overwrite in Nextcloud
          </button>
        </div>
      )}
      <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <button type="button" onClick={onClose} className="min-h-11 rounded-xl px-4 text-sm text-slate-300 hover:bg-white/5">
          Cancel
        </button>
        <button
          type="button"
          disabled={sending}
          onClick={() => void submit(false)}
          className="inline-flex min-h-11 items-center justify-center gap-2 rounded-xl bg-indigo-600 px-4 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-40"
          data-testid="send-to-nextcloud-submit"
        >
          {sending ? <Loader2 size={16} className="animate-spin" /> : <CloudUpload size={16} />}
          Send to Nextcloud
        </button>
      </div>
    </div>
  );
}

export function SendToNextcloudModal({
  open,
  onClose,
  workspaceId,
  workspacePath,
  onSent,
}: {
  open: boolean;
  onClose: () => void;
  workspaceId: string;
  workspacePath: string;
  onSent?: () => void;
}) {
  return (
    <Modal isOpen={open} onClose={onClose} title="Send to Nextcloud" size="2xl">
      {open ? (
        <SendToNextcloudContent
          key={workspacePath}
          onClose={onClose}
          workspaceId={workspaceId}
          workspacePath={workspacePath}
          onSent={onSent}
        />
      ) : null}
    </Modal>
  );
}
