import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Archive,
  Download,
  Eye,
  File,
  FileAudio,
  FileCode,
  FileImage,
  FileText,
  FileVideo,
  FolderOpen,
  Package,
  Search,
  Trash2,
  X,
} from 'lucide-react';
import JSZip from 'jszip';
import toast from 'react-hot-toast';
import { api, type Workspace } from '../../services/api';
import type { WorkspaceStorageSummaryResponse } from '../../types/api';
import { formatDateTime } from '../../lib/utils';
import { confirmDialog } from '../ui/confirmDialog';
import { saveBlob } from '../../lib/saveFile';
import WorkspaceCuratorPanel from './WorkspaceCuratorPanel';

type Category = 'all' | 'documents' | 'images' | 'audio_video' | 'data_code' | 'archives';
type SortKey = 'newest' | 'largest' | 'name' | 'type';

interface ArtifactEntry {
  path: string;
  name: string;
  folder: string;
  ext: string;
  size: number;
  mtime: number | null;
  is_dir: boolean;
}

const CATEGORIES: { id: Category; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'documents', label: 'Documents' },
  { id: 'images', label: 'Images' },
  { id: 'audio_video', label: 'Audio & Video' },
  { id: 'data_code', label: 'Data & Code' },
  { id: 'archives', label: 'Archives' },
];

const EXT_SETS: Record<Exclude<Category, 'all'>, Set<string>> = {
  documents: new Set(['pdf', 'doc', 'docx', 'odt', 'md', 'txt', 'rtf', 'pages']),
  images: new Set(['png', 'jpg', 'jpeg', 'gif', 'webp', 'svg', 'bmp', 'ico', 'tiff', 'heic']),
  audio_video: new Set(['mp3', 'wav', 'ogg', 'm4a', 'flac', 'aac', 'mp4', 'mov', 'webm', 'mkv', 'avi']),
  data_code: new Set(['json', 'csv', 'tsv', 'xml', 'yaml', 'yml', 'js', 'ts', 'tsx', 'jsx', 'py', 'go', 'rs', 'java', 'c', 'cpp', 'h', 'sql', 'sh', 'html', 'css']),
  archives: new Set(['zip', 'tar', 'gz', 'tgz', 'rar', '7z']),
};

function extOf(path: string): string {
  const m = /\.([^.]+)$/.exec(path.toLowerCase());
  return m?.[1] || '';
}

function categoryOf(ext: string): Exclude<Category, 'all'> | 'other' {
  for (const [cat, set] of Object.entries(EXT_SETS) as [Exclude<Category, 'all'>, Set<string>][]) {
    if (set.has(ext)) return cat;
  }
  return 'other';
}

function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function iconFor(ext: string) {
  const cat = categoryOf(ext);
  if (cat === 'images') return FileImage;
  if (cat === 'audio_video') return ['mp4', 'mov', 'webm', 'mkv', 'avi'].includes(ext) ? FileVideo : FileAudio;
  if (cat === 'data_code') return FileCode;
  if (cat === 'archives') return Archive;
  if (cat === 'documents') return FileText;
  return File;
}

function isPreviewable(ext: string): boolean {
  return new Set(['png', 'jpg', 'jpeg', 'gif', 'webp', 'svg', 'bmp', 'ico', 'mp3', 'wav', 'ogg', 'm4a', 'mp4', 'webm', 'mov', 'pdf', 'md', 'txt', 'json', 'csv', 'ts', 'tsx', 'js', 'jsx', 'py', 'go', 'rs', 'java', 'html', 'css', 'xml', 'yaml', 'yml', 'sh']).has(ext);
}

function previewKind(ext: string): 'image' | 'audio' | 'video' | 'pdf' | 'text' | 'none' {
  if (EXT_SETS.images.has(ext)) return 'image';
  if (['mp3', 'wav', 'ogg', 'm4a', 'flac', 'aac'].includes(ext)) return 'audio';
  if (['mp4', 'webm', 'mov', 'mkv', 'avi'].includes(ext)) return 'video';
  if (ext === 'pdf') return 'pdf';
  if (isPreviewable(ext)) return 'text';
  return 'none';
}

async function blobToText(blob: Blob): Promise<string> {
  const text = await blob.text();
  return text.length > 20000 ? `${text.slice(0, 20000)}\n\n... truncated preview ...` : text;
}

export default function WorkspaceArtifactsPanel({
  workspace,
  isAdmin,
  onOpenFile,
}: {
  workspace: Workspace;
  isAdmin: boolean;
  onOpenFile: (path: string) => void;
}) {
  const [entries, setEntries] = useState<ArtifactEntry[]>([]);
  const [cut, setCut] = useState(false);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState('');
  const [category, setCategory] = useState<Category>('all');
  const [sort, setSort] = useState<SortKey>('newest');
  const [groupByFolder, setGroupByFolder] = useState(false);
  const [selected, setSelected] = useState<Record<string, boolean>>({});
  const [preview, setPreview] = useState<{ path: string; url: string; kind: 'image' | 'audio' | 'video' | 'pdf' | 'text'; text?: string } | null>(null);
  const [storage, setStorage] = useState<WorkspaceStorageSummaryResponse | null>(null);

  /** Fetch the file list + storage summary for a workspace. Pure: no setState. */
  async function fetchArtifacts(workspaceId: string): Promise<{ entries: ArtifactEntry[]; storage: WorkspaceStorageSummaryResponse | null; cut: boolean }> {
    const [filesResp, storageResp] = await Promise.all([
      api.listWorkspaceFiles(workspaceId, '.', true, 20, { include_dirs: false }),
      api.getWorkspaceStorageSummary().catch(() => null),
    ]);
    const list = (filesResp.entries ?? [])
      .filter((e) => !e.is_dir)
      .map((e) => {
        const ext = extOf(e.path);
        const slash = e.path.lastIndexOf('/');
        return {
          path: e.path,
          name: e.name || e.path.split('/').pop() || e.path,
          folder: slash >= 0 ? e.path.slice(0, slash) : '.',
          ext,
          size: e.size ?? 0,
          mtime: e.mtime ?? null,
          is_dir: false,
        } as ArtifactEntry;
      });
    return { entries: list, storage: storageResp ?? null, cut: Boolean(filesResp.truncated) };
  }

  const load = useCallback(async () => {
    try {
      const { entries: list, storage: stored, cut: more } = await fetchArtifacts(workspace.id);
      setEntries(list);
      setCut(more);
      if (stored) setStorage(stored);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Failed to load artifacts');
    } finally {
      setLoading(false);
    }
  }, [workspace.id]);

  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        const { entries: list, storage: stored, cut: more } = await fetchArtifacts(workspace.id);
        if (!active) return;
        setEntries(list);
        setCut(more);
        if (stored) setStorage(stored);
      } catch (e) {
        if (active) toast.error(e instanceof Error ? e.message : 'Failed to load artifacts');
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => { active = false; };
  }, [workspace.id]);

  const wsStorage = useMemo(
    () => storage?.workspaces?.find((w) => w.workspace_id === workspace.id) ?? null,
    [storage, workspace.id],
  );
  const ownerQuota = useMemo(() => {
    if (!workspace.owner_user) return null;
    return storage?.users?.find((u) => u.username === workspace.owner_user) ?? null;
  }, [storage, workspace.owner_user]);

  const filtered = useMemo(() => {
    let out = entries;
    if (query.trim()) {
      const q = query.toLowerCase();
      out = out.filter((e) => e.path.toLowerCase().includes(q) || e.name.toLowerCase().includes(q));
    }
    if (category !== 'all') {
      out = out.filter((e) => categoryOf(e.ext) === category);
    }
    const sorted = [...out];
    sorted.sort((a, b) => {
      if (sort === 'newest') return (b.mtime ?? 0) - (a.mtime ?? 0);
      if (sort === 'largest') return b.size - a.size;
      if (sort === 'type') return a.ext.localeCompare(b.ext) || a.name.localeCompare(b.name);
      return a.name.localeCompare(b.name);
    });
    return sorted;
  }, [entries, query, category, sort]);

  const totalBytes = useMemo(() => entries.reduce((s, e) => s + e.size, 0), [entries]);
  const selectedPaths = useMemo(() => Object.keys(selected).filter((k) => selected[k]), [selected]);
  const allFilteredSelected = filtered.length > 0 && filtered.every((e) => selected[e.path]);

  const toggleSelect = (path: string) => setSelected((prev) => ({ ...prev, [path]: !prev[path] }));
  const toggleSelectAll = () => {
    if (allFilteredSelected) {
      setSelected((prev) => {
        const next = { ...prev };
        for (const e of filtered) delete next[e.path];
        return next;
      });
    } else {
      setSelected((prev) => {
        const next = { ...prev };
        for (const e of filtered) next[e.path] = true;
        return next;
      });
    }
  };

  const openPreview = async (entry: ArtifactEntry) => {
    const kind = previewKind(entry.ext);
    if (kind === 'none') {
      toast.error('Preview not available for this file type');
      return;
    }
    try {
      const blob = await api.fetchWorkspaceFileRaw(workspace.id, entry.path);
      const url = URL.createObjectURL(blob);
      const text = kind === 'text' ? await blobToText(blob) : undefined;
      if (preview?.url) URL.revokeObjectURL(preview.url);
      setPreview({ path: entry.path, url, kind, text });
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Failed to preview file');
    }
  };

  useEffect(() => () => { if (preview?.url) URL.revokeObjectURL(preview.url); }, [preview?.url]);

  const downloadOne = async (path: string) => {
    try {
      const blob = await api.fetchWorkspaceFileRaw(workspace.id, path);
      await saveBlob(blob, path);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Download failed');
    }
  };

  const deleteOne = async (path: string) => {
    const ok = await confirmDialog({ title: 'Delete file', body: `Delete "${path}"?`, confirmLabel: 'Delete', danger: true });
    if (!ok) return;
    try {
      await api.deleteWorkspaceFile(workspace.id, path);
      toast.success('File deleted');
      setSelected((prev) => { const n = { ...prev }; delete n[path]; return n; });
      setLoading(true);
      await load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Delete failed');
    }
  };

  const deleteSelected = async () => {
    if (selectedPaths.length === 0) return;
    const ok = await confirmDialog({ title: 'Delete selected', body: `Delete ${selectedPaths.length} selected file(s)?`, confirmLabel: 'Delete', danger: true });
    if (!ok) return;
    let failed = 0;
    for (const path of selectedPaths) {
      try { await api.deleteWorkspaceFile(workspace.id, path); }
      catch { failed += 1; }
    }
    if (failed) toast.error(`${failed} file(s) could not be deleted`);
    else toast.success(`Deleted ${selectedPaths.length} file(s)`);
    setSelected({});
    setLoading(true);
    await load();
  };

  const downloadSelectedZip = async () => {
    if (selectedPaths.length === 0) return;
    const zip = new JSZip();
    const missing: string[] = [];
    for (const path of selectedPaths) {
      try {
        const blob = await api.fetchWorkspaceFileRaw(workspace.id, path);
        zip.file(path, blob);
      } catch {
        missing.push(path);
      }
    }
    const out = await zip.generateAsync({ type: 'blob' });
    if (missing.length) toast.error(`Left out, could not be read: ${missing.join(', ')}`);
    await saveBlob(out, `${workspace.id}-artifacts.zip`).catch((e: unknown) => toast.error(e instanceof Error ? e.message : 'Download failed'));
  };

  const purgeAll = async () => {
    const ok = await confirmDialog({
      title: 'Remove all files',
      body: `Remove ALL files from "${workspace.display_name || workspace.id}"?\n\nThis will delete ${cut ? 'more than ' : ''}${entries.length} file(s) and free ${cut ? 'more than' : 'about'} ${formatBytes(totalBytes)}. The workspace record will be kept.`,
      confirmLabel: 'Remove all files',
      danger: true,
    });
    if (!ok) return;
    try {
      const resp = await api.purgeWorkspaceFiles(workspace.id, workspace.id, false);
      toast.success(`Removed ${resp.deleted_files} file(s), freed ${formatBytes(resp.freed_bytes)}`);
      setSelected({});
      setLoading(true);
      await load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Purge failed');
    }
  };

  const quotaMb = wsStorage?.quota_mb ?? workspace.quota_mb ?? null;
  const usedBytes = wsStorage?.used_bytes ?? totalBytes;
  const quotaBytes = quotaMb ? quotaMb * 1024 * 1024 : null;
  const pct = quotaBytes ? Math.min(100, (usedBytes / quotaBytes) * 100) : null;

  const groups = useMemo(() => {
    if (!groupByFolder) return [['All files', filtered] as const];
    const map = new Map<string, ArtifactEntry[]>();
    for (const e of filtered) {
      const key = e.folder || '.';
      const arr = map.get(key) ?? [];
      arr.push(e);
      map.set(key, arr);
    }
    return Array.from(map.entries()).sort((a, b) => a[0].localeCompare(b[0]));
  }, [filtered, groupByFolder]);

  return (
    <div className="flex-1 min-h-0 overflow-y-auto custom-scrollbar p-3 sm:p-4 space-y-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <div className="flex items-center gap-2 text-slate-200">
            <Package size={18} className="text-indigo-400" />
            <h2 className="text-sm font-bold uppercase tracking-wide">Artifacts</h2>
          </div>
          <p className="text-xs text-slate-500 mt-1">Workspace files organized for preview, download, and cleanup.</p>
        </div>
        <div className="flex items-center gap-2">
          <button type="button" onClick={() => { setLoading(true); void load(); }} className="px-3 py-2 text-xs rounded-lg bg-white/5 border border-white/10 text-slate-300 hover:bg-white/10 min-h-11 sm:min-h-0">Refresh</button>
          {isAdmin && (
            <button type="button" onClick={() => void purgeAll()} className="px-3 py-2 text-xs rounded-lg bg-red-500/10 border border-red-500/30 text-red-300 hover:bg-red-500/20 min-h-11 sm:min-h-0">Remove all files</button>
          )}
        </div>
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <div className="bg-white/5 border border-white/10 rounded-xl p-3"><div className="text-xs text-slate-500 uppercase">Artifacts</div><div className="text-lg font-semibold text-slate-100">{entries.length}{cut ? '+' : ''}</div></div>
        <div className="bg-white/5 border border-white/10 rounded-xl p-3"><div className="text-xs text-slate-500 uppercase">Artifact bytes</div><div className="text-lg font-semibold text-slate-100">{formatBytes(totalBytes)}</div></div>
        <div className="bg-white/5 border border-white/10 rounded-xl p-3"><div className="text-xs text-slate-500 uppercase">Workspace used</div><div className="text-lg font-semibold text-slate-100">{formatBytes(usedBytes)}</div></div>
        <div className="bg-white/5 border border-white/10 rounded-xl p-3"><div className="text-xs text-slate-500 uppercase">Quota</div><div className="text-lg font-semibold text-slate-100">{quotaMb ? `${quotaMb} MB` : 'Unlimited'}</div></div>
      </div>

      <div className="bg-white/5 border border-white/10 rounded-xl p-3 space-y-2">
        <div className="flex items-center justify-between text-xs text-slate-400">
          <span>Workspace storage</span>
          <span>{formatBytes(usedBytes)}{quotaBytes ? ` / ${formatBytes(quotaBytes)}` : ' / unlimited'}</span>
        </div>
        <div className="h-2 bg-black/30 rounded-full overflow-hidden">
          <div className={`h-full ${pct && pct > 90 ? 'bg-red-500' : pct && pct > 75 ? 'bg-amber-500' : 'bg-indigo-500'}`} style={{ width: `${pct ?? (usedBytes > 0 ? 100 : 0)}%`, opacity: quotaBytes ? 1 : 0.35 }} />
        </div>
        {ownerQuota?.quota_mb ? (
          <div className="text-xs text-slate-500">User quota ({ownerQuota.username}): {ownerQuota.quota_mb} MB, used {formatBytes(ownerQuota.used_bytes)} across {ownerQuota.workspace_count} workspace(s).</div>
        ) : null}
      </div>

      <WorkspaceCuratorPanel workspace={workspace} isAdmin={isAdmin} />

      <div className="flex flex-col gap-3">
        <div className="flex flex-col sm:flex-row gap-2">
          <div className="relative flex-1">
            <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
            <input aria-label="Search artifacts" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search artifacts..." className="w-full pl-9 pr-3 py-2 rounded-lg bg-black/20 border border-white/10 text-sm text-slate-200 placeholder:text-slate-500" />
          </div>
          <select aria-label="Sort artifacts" value={sort} onChange={(e) => setSort(e.target.value as SortKey)} className="px-3 py-2 rounded-lg bg-black/20 border border-white/10 text-sm text-slate-200">
            <option value="newest">Newest</option>
            <option value="largest">Largest</option>
            <option value="name">Name</option>
            <option value="type">Type</option>
          </select>
          <label className="inline-flex items-center gap-2 px-3 py-2 rounded-lg bg-black/20 border border-white/10 text-sm text-slate-300">
            <input type="checkbox" checked={groupByFolder} onChange={(e) => setGroupByFolder(e.target.checked)} />
            Group by folder
          </label>
        </div>
        <div className="flex flex-wrap gap-2">
          {CATEGORIES.map((c) => (
            <button key={c.id} type="button" onClick={() => setCategory(c.id)} className={`px-3 py-1.5 rounded-full text-xs border min-h-11 sm:min-h-0 ${category === c.id ? 'bg-indigo-500/20 border-indigo-400/40 text-indigo-200' : 'bg-white/5 border-white/10 text-slate-400 hover:text-slate-200'}`}>
              {c.label}
            </button>
          ))}
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2 text-xs">
        <button type="button" onClick={toggleSelectAll} className="px-3 py-1.5 rounded-lg bg-white/5 border border-white/10 text-slate-300 hover:bg-white/10 min-h-11 sm:min-h-0">
          {allFilteredSelected ? 'Clear selection' : 'Select all'}
        </button>
        <span className="text-slate-500">{selectedPaths.length} selected</span>
        <button type="button" disabled={selectedPaths.length === 0} onClick={() => void downloadSelectedZip()} className="px-3 py-1.5 rounded-lg bg-white/5 border border-white/10 text-slate-300 hover:bg-white/10 disabled:opacity-40 min-h-11 sm:min-h-0">Download ZIP</button>
        <button type="button" disabled={selectedPaths.length === 0} onClick={() => void deleteSelected()} className="px-3 py-1.5 rounded-lg bg-red-500/10 border border-red-500/30 text-red-300 hover:bg-red-500/20 disabled:opacity-40 min-h-11 sm:min-h-0">Delete selected</button>
      </div>

      {cut ? <p className="text-sm text-amber-300">This workspace holds more files than fit here. The first {entries.length} are shown; the rest is under Files.</p> : null}
      {loading ? <div className="text-sm text-slate-500">Loading artifacts...</div> : null}
      {!loading && filtered.length === 0 ? <div className="text-sm text-slate-500">No artifacts found.</div> : null}

      <div className="space-y-4">
        {groups.map(([folder, items]) => (
          <div key={folder} className="space-y-2">
            {groupByFolder && <div className="flex items-center gap-2 text-xs text-slate-400"><FolderOpen size={14} />{folder}</div>}
            <div className="space-y-2">
              {items.map((entry) => {
                const Icon = iconFor(entry.ext);
                const cat = categoryOf(entry.ext);
                return (
                  <div key={entry.path} className="bg-white/5 border border-white/10 rounded-xl p-3 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                    <div className="flex items-start gap-3 min-w-0">
                      <label className="px-2 py-1 min-h-11 sm:min-h-0 inline-flex items-center shrink-0" aria-label={`Select ${entry.path}`}>
                        <input type="checkbox" checked={Boolean(selected[entry.path])} onChange={() => toggleSelect(entry.path)} className="mt-0.5 shrink-0" />
                      </label>
                      <Icon size={18} className="text-slate-400 mt-0.5 shrink-0" />
                      <div className="min-w-0">
                        <div className="text-sm text-slate-200 [overflow-wrap:anywhere]">{entry.name}</div>
                        {entry.folder !== '.' && <div className="text-xs text-slate-500 [overflow-wrap:anywhere]">{entry.folder}</div>}
                        <div className="flex flex-wrap gap-2 mt-1 text-xs text-slate-400">
                          <span className="px-2 py-0.5 rounded-full bg-black/20 border border-white/10 uppercase">{entry.ext || 'file'}</span>
                          <span className="px-2 py-0.5 rounded-full bg-black/20 border border-white/10">{cat === 'other' ? 'Other' : CATEGORIES.find((c) => c.id === cat)?.label}</span>
                          <span>{formatBytes(entry.size)}</span>
                          <span>{entry.mtime ? formatDateTime(new Date(entry.mtime * 1000).toISOString()) : 'Unknown date'}</span>
                        </div>
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-2 sm:justify-end">
                      <button type="button" onClick={() => void openPreview(entry)} className="px-2.5 py-1.5 rounded-lg bg-white/5 border border-white/10 text-xs text-slate-300 hover:bg-white/10 inline-flex items-center gap-1 min-h-11 sm:min-h-0"><Eye size={13} />Preview</button>
                      <button type="button" onClick={() => onOpenFile(entry.path)} className="px-2.5 py-1.5 rounded-lg bg-white/5 border border-white/10 text-xs text-slate-300 hover:bg-white/10 inline-flex items-center gap-1 min-h-11 sm:min-h-0"><FileCode size={13} />Open in Editor</button>
                      <button type="button" onClick={() => void downloadOne(entry.path)} className="px-2.5 py-1.5 rounded-lg bg-white/5 border border-white/10 text-xs text-slate-300 hover:bg-white/10 inline-flex items-center gap-1 min-h-11 sm:min-h-0"><Download size={13} />Download</button>
                      <button type="button" onClick={() => void deleteOne(entry.path)} className="px-2.5 py-1.5 rounded-lg bg-red-500/10 border border-red-500/30 text-xs text-red-300 hover:bg-red-500/20 inline-flex items-center gap-1 min-h-11 sm:min-h-0"><Trash2 size={13} />Delete</button>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        ))}
      </div>

      {preview && (
        <div className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label={preview.path}>
          <div className="w-full max-w-4xl max-h-[85vh] bg-[#0d1222] border border-white/10 rounded-2xl overflow-hidden flex flex-col">
            <div className="flex items-center justify-between gap-3 px-4 py-3 border-b border-white/10">
              <div className="min-w-0"><div className="text-sm text-slate-200 truncate">{preview.path}</div></div>
              <button type="button" onClick={() => { if (preview.url) URL.revokeObjectURL(preview.url); setPreview(null); }} className="p-2 rounded-lg hover:bg-white/10 text-slate-400" aria-label="Close preview"><X size={16} /></button>
            </div>
            <div className="p-4 overflow-auto min-h-0">
              {preview.kind === 'image' && <img src={preview.url} alt={preview.path} className="max-w-full max-h-[65vh] object-contain mx-auto" />}
              {preview.kind === 'audio' && <audio controls src={preview.url} className="w-full" />}
              {preview.kind === 'video' && <video controls src={preview.url} className="max-w-full max-h-[65vh] mx-auto" />}
              {preview.kind === 'pdf' && <iframe src={preview.url} title={preview.path} className="w-full h-[65vh] rounded-lg bg-white" />}
              {preview.kind === 'text' && <pre className="text-xs text-slate-300 whitespace-pre-wrap break-words">{preview.text}</pre>}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
