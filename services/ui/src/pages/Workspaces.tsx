import { useCallback, useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useSearchParams } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import {
  Database,
  Plus,
  Edit3,
  Trash2,
  Save,
  Copy,
  Check,
  GitPullRequest,
  Folder,
  FolderOpen,
  Globe,
  ShieldCheck,
  ShieldAlert,
  RotateCcw,
  AlertTriangle,
  Star,
  Brain,
  Calendar,
  KeyRound,
  Package,
  Cloud,
  Search,
  ChevronDown
} from 'lucide-react';
import toast from 'react-hot-toast';
import { api, type Workspace } from '../services/api';
import type { WorkspaceSyncMode } from '../types/api';
import { cn, formatDateTime } from '../lib/utils';

import Modal from '../components/ui/Modal';
import Toggle from '../components/ui/Toggle';
import { errorText } from '../lib/errorText';
import { confirmDialog } from '../components/ui/confirmDialog';
import WorkspaceIDE from '../components/workspace/WorkspaceIDE';
import { WorkspaceSecrets } from '../components/workspace/WorkspaceSecrets';
import {
  hydrateWorkspaceSessions,
  mergeWorkspaceSessions,
  normaliseWorkspaceSession,
  readWorkspaceSession,
  type WorkspaceSession,
} from '../components/workspace/workspaceSession';

/** A webhook secret: 32 random bytes from the platform CSPRNG, as hex. */
const generateWebhookToken = () =>
  Array.from(crypto.getRandomValues(new Uint8Array(32)), (b) => b.toString(16).padStart(2, '0')).join('');

/** Icon buttons reach a 44px touch target on phones without growing on desktop. */
const ICON_BUTTON = 'p-2 rounded-xl transition-colors pointer-coarse:min-h-11 pointer-coarse:min-w-11 inline-flex items-center justify-center';

const STORAGE_OPTIONS: { value: WorkspaceSyncMode; label: string; hint: string }[] = [
  { value: 'local_git_authoritative', label: 'Git', hint: 'A git checkout whose own history is the source of truth. Push webhooks are ignored; pull by hand. A Nextcloud folder, if set, can receive backups.' },
  { value: 'git', label: 'Git (follows remote)', hint: 'A git checkout that fast-forwards from its remote whenever a push webhook arrives.' },
  { value: 'nextcloud', label: 'Nextcloud', hint: 'No git. The workspace is a two-way synced copy of a Nextcloud folder, synced after every change and every few minutes.' },
  { value: 'git_and_nextcloud', label: 'Git + Nextcloud', hint: 'A git checkout that follows its remote and is also two-way synced with a Nextcloud folder (.git itself never syncs).' },
];

const usesNextcloud = (mode?: string | null) => mode === 'nextcloud' || mode === 'git_and_nextcloud';
const usesGit = (mode?: string | null) => mode !== 'nextcloud';
/** Whether a push webhook pulls this workspace (the runtime skips authoritative checkouts). */
const followsRemote = (mode?: string | null) => mode === 'git' || mode === 'git_and_nextcloud';
const storageValue = (mode?: string | null): WorkspaceSyncMode =>
  (mode as WorkspaceSyncMode) || 'local_git_authoritative';

/**
 * The fields the form may change. The list response also carries values the
 * runtime computes (resolved paths, effective capabilities, sync status...);
 * sending those back would store them as if an admin had set them.
 */
const EDITABLE_FIELDS = [
  'display_name', 'local_path', 'nextcloud_path', 'repo_url', 'git_remote', 'default_branch',
  'sync_mode', 'auto_pull_enabled', 'auto_backup_enabled', 'excludes', 'quota_mb',
] as const;

function workspacePayload(form: Partial<Workspace>, creating: boolean): Partial<Workspace> {
  const out: Partial<Workspace> = {};
  for (const key of EDITABLE_FIELDS) {
    if (form[key] !== undefined) (out as Record<string, unknown>)[key] = form[key];
  }
  // An empty token field on edit means "keep the saved one" (it is never sent to the browser).
  if (form.webhook_token) out.webhook_token = form.webhook_token;
  if (creating) {
    out.id = form.id;
    out.scope = form.scope;
    if (!out.local_path) delete out.local_path; // the runtime derives it from the id
  }
  return out;
}

/** The form a new workspace starts from, with a fresh webhook secret. */
const newWorkspaceForm = (): Partial<Workspace> => ({
  id: '',
  display_name: '',
  local_path: '',
  git_remote: 'origin',
  default_branch: 'main',
  sync_mode: 'local_git_authoritative',
  auto_pull_enabled: false,
  auto_backup_enabled: false,
  webhook_token: generateWebhookToken(),
  repo_url: '',
  scope: 'user',
});

/** Last Nextcloud sync of a workspace, as recorded by the runtime. */
function NextcloudSyncStatus({ ws }: { ws: Workspace }) {
  if (!usesNextcloud(ws.sync_mode) && !ws.auto_backup_enabled) {
    return <p className="text-sm text-slate-500">Backup off</p>;
  }
  if (!ws.last_sync_at) {
    return <p className="text-sm text-slate-500">Not synced yet</p>;
  }
  const when = formatDateTime(ws.last_sync_at) ?? ws.last_sync_at;
  if (ws.last_sync_status === 'error') {
    return (
      <p className="text-sm text-red-300 break-words" title={ws.last_sync_error ?? undefined}>
        Failed {when}{ws.last_sync_error ? `: ${ws.last_sync_error}` : ''}
      </p>
    );
  }
  return (
    <p className={`text-sm ${ws.last_sync_status === 'conflicts' ? 'text-amber-300' : 'text-slate-300'}`}>
      {ws.last_sync_status === 'conflicts' ? 'Synced with conflicts' : 'Synced'} {when}
    </p>
  );
}

function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function StorageQuotasModal({ isOpen, onClose, onChanged }: { isOpen: boolean; onClose: () => void; onChanged: () => void }) {
  const [loading, setLoading] = useState(true);
  const [summary, setSummary] = useState<import('../types/api').WorkspaceStorageSummaryResponse | null>(null);
  const [userQuotaDrafts, setUserQuotaDrafts] = useState<Record<string, string>>({});
  const [wsQuotaDrafts, setWsQuotaDrafts] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    try {
      const data = await api.getWorkspaceStorageSummary();
      setSummary(data);
      const uq: Record<string, string> = {};
      for (const u of data.users ?? []) uq[u.username] = u.quota_mb == null ? '' : String(u.quota_mb);
      setUserQuotaDrafts(uq);
      const wq: Record<string, string> = {};
      for (const w of data.workspaces ?? []) wq[w.workspace_id] = w.quota_mb == null ? '' : String(w.quota_mb);
      setWsQuotaDrafts(wq);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Failed to load storage summary');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!isOpen) return;
    let active = true;
    void (async () => {
      try {
        const data = await api.getWorkspaceStorageSummary();
        if (!active) return;
        setSummary(data);
        const uq: Record<string, string> = {};
        for (const u of data.users ?? []) uq[u.username] = u.quota_mb == null ? '' : String(u.quota_mb);
        setUserQuotaDrafts(uq);
        const wq: Record<string, string> = {};
        for (const w of data.workspaces ?? []) wq[w.workspace_id] = w.quota_mb == null ? '' : String(w.quota_mb);
        setWsQuotaDrafts(wq);
      } catch (e) {
        if (active) toast.error(e instanceof Error ? e.message : 'Failed to load storage summary');
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => { active = false; };
  }, [isOpen]);

  const saveUserQuota = async (username: string, quota_mb: number | null) => {
    try {
      await api.setUserWorkspaceQuota(username, quota_mb);
      toast.success(`Quota updated for ${username}`);
      await load();
      onChanged();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Failed to update user quota');
    }
  };

  const saveWsQuota = async (workspaceId: string, quota_mb: number | null) => {
    try {
      await api.updateWorkspace(workspaceId, { quota_mb } as Partial<Workspace>);
      toast.success('Workspace quota updated');
      await load();
      onChanged();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Failed to update workspace quota');
    }
  };

  const purgeWs = async (workspaceId: string, name: string, usedBytes: number, fileCount: number) => {
    const ok = await confirmDialog({
      title: 'Purge workspace files',
      body: `Remove ALL files from "${name}"? This will remove about ${fileCount} file(s) and free ${fmtBytes(usedBytes)}.`,
      confirmLabel: 'Purge files',
      danger: true,
    });
    if (!ok) return;
    try {
      const resp = await api.purgeWorkspaceFiles(workspaceId, workspaceId, false);
      toast.success(`Purged ${resp.deleted_files} file(s), freed ${fmtBytes(resp.freed_bytes)}`);
      await load();
      onChanged();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Failed to purge files');
    }
  };

  return (
    <Modal isOpen={isOpen} onClose={onClose} title="Storage & Quotas" size="xl">
      <div className="space-y-6">
        {loading && <div className="text-sm text-slate-400">Loading storage summary...</div>}
        {!loading && summary && (
          <>
            <section className="space-y-3">
              <h3 className="text-sm font-bold text-slate-200">Per-user storage</h3>
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead><tr className="text-left text-slate-500 border-b border-white/10"><th className="py-2 pr-2">User</th><th className="py-2 pr-2">Workspaces</th><th className="py-2 pr-2">Used</th><th className="py-2 pr-2">Quota (MB)</th><th className="py-2">Actions</th></tr></thead>
                  <tbody>
                    {(summary.users ?? []).map((u) => {
                      const draft = userQuotaDrafts[u.username] ?? '';
                      const parsed = draft === '' ? null : Math.max(1, parseInt(draft, 10) || 1);
                      return (
                        <tr key={u.username} className="border-b border-white/5">
                          <td className="py-2 pr-2 text-slate-200">{u.username}</td>
                          <td className="py-2 pr-2 text-slate-400">{u.workspace_count}</td>
                          <td className="py-2 pr-2 text-slate-400">{fmtBytes(u.used_bytes)}</td>
                          <td className="py-2 pr-2"><input aria-label={`Quota in MB for ${u.username}`} type="number" min={1} value={draft} onChange={(e) => setUserQuotaDrafts((p) => ({ ...p, [u.username]: e.target.value }))} placeholder="Unlimited" className="glass-input w-28 py-1 px-2 text-sm" /></td>
                          <td className="py-2"><div className="flex gap-2"><button type="button" className="glass-button px-2 py-1 text-xs min-h-11 sm:min-h-0" onClick={() => void saveUserQuota(u.username, parsed)}>Save</button><button type="button" className="glass-button px-2 py-1 text-xs min-h-11 sm:min-h-0" onClick={() => { setUserQuotaDrafts((p) => ({ ...p, [u.username]: '' })); void saveUserQuota(u.username, null); }}>Clear Unlimited</button></div></td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>

            <section className="space-y-3">
              <h3 className="text-sm font-bold text-slate-200">Per-workspace storage</h3>
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead><tr className="text-left text-slate-500 border-b border-white/10"><th className="py-2 pr-2">Workspace</th><th className="py-2 pr-2">Owner</th><th className="py-2 pr-2">Artifacts</th><th className="py-2 pr-2">Used</th><th className="py-2 pr-2">Quota (MB)</th><th className="py-2">Actions</th></tr></thead>
                  <tbody>
                    {(summary.workspaces ?? []).map((w) => {
                      const draft = wsQuotaDrafts[w.workspace_id] ?? '';
                      const parsed = draft === '' ? null : Math.max(1, parseInt(draft, 10) || 1);
                      return (
                        <tr key={w.workspace_id} className="border-b border-white/5">
                          <td className="py-2 pr-2 text-slate-200">{w.display_name || w.workspace_id}</td>
                          <td className="py-2 pr-2 text-slate-400">{w.owner_user || '-'}</td>
                          <td className="py-2 pr-2 text-slate-400">{w.artifact_count}</td>
                          <td className="py-2 pr-2 text-slate-400">{fmtBytes(w.used_bytes)}</td>
                          <td className="py-2 pr-2"><input aria-label={`Quota in MB for ${w.display_name || w.workspace_id}`} type="number" min={1} value={draft} onChange={(e) => setWsQuotaDrafts((p) => ({ ...p, [w.workspace_id]: e.target.value }))} placeholder="Unlimited" className="glass-input w-28 py-1 px-2 text-sm" /></td>
                          <td className="py-2"><div className="flex gap-2"><button type="button" className="glass-button px-2 py-1 text-xs min-h-11 sm:min-h-0" onClick={() => void saveWsQuota(w.workspace_id, parsed)}>Save</button><button type="button" className="glass-button px-2 py-1 text-xs border-red-500/30 text-red-300 min-h-11 sm:min-h-0" onClick={() => void purgeWs(w.workspace_id, w.display_name || w.workspace_id, w.used_bytes, w.artifact_count)}>Purge files</button></div></td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          </>
        )}
      </div>
    </Modal>
  );
}

const Workspaces = () => {
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const isAdmin = user?.is_admin ?? false;
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [isQuotasOpen, setIsQuotasOpen] = useState(false);
  const [editingWs, setEditingWs] = useState<Workspace | null>(null);
  const [deleteArtifactPrompt, setDeleteArtifactPrompt] = useState<{
    id: string;
    name: string;
    count: number;
  } | null>(null);
  const [ideWs, setIdeWs] = useState<Workspace | null>(null);
  const [ideInitialPath, setIdeInitialPath] = useState<string | null>(null);
  const [ideInitialView, setIdeInitialView] = useState<'explorer' | 'artifacts' | 'git' | 'tools' | 'chat' | 'terminal' | undefined>(undefined);
  const [ideSession, setIdeSession] = useState<WorkspaceSession | null>(null);

  /**
   * Open the IDE where this reader last left off.
   *
   * The server copy is asked for because it is the one every device shares,
   * and the browser copy is both the fallback and the thing it is compared
   * against: whichever was saved more recently wins, so a device that has been
   * offline is not silently reverted. A failure to reach the server is logged
   * and opening carries on -- a workspace must never be blocked by the sync.
   */
  const openIde = useCallback(async (ws: Workspace, view?: 'explorer' | 'artifacts' | 'git' | 'tools' | 'chat' | 'terminal') => {
    let merged = readWorkspaceSession(ws.id);
    try {
      const remote = await api.getWorkspaceSessions();
      hydrateWorkspaceSessions(remote.sessions);
      merged = mergeWorkspaceSessions(merged, normaliseWorkspaceSession(remote.sessions[ws.id]));
    } catch (error) {
      console.warn('[workspace] could not read the saved sessions from the server:', error);
    }
    setIdeInitialView(view);
    setIdeSession(merged);
    setIdeWs(ws);
  }, []);
  const [secretsWs, setSecretsWs] = useState<Workspace | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const [form, setForm] = useState<Partial<Workspace>>(newWorkspaceForm);

  const [pathError, setPathError] = useState<string | null>(null);
  const [excludeDraft, setExcludeDraft] = useState('');

  const addExclude = () => {
    const val = excludeDraft.trim();
    const current = Array.isArray(form.excludes) ? form.excludes : [];
    if (val && !current.includes(val)) setForm({ ...form, excludes: [...current, val] });
    setExcludeDraft('');
  };

  const {
    data: workspaces = [],
    isLoading,
    isError: workspacesError,
    error: workspacesErrorObj,
    refetch: refetchWorkspaces,
  } = useQuery({
    queryKey: ['workspaces'],
    queryFn: () => api.getWorkspaces(),
  });

  const { data: storageSummary } = useQuery({
    queryKey: ['workspace-storage-summary'],
    queryFn: () => api.getWorkspaceStorageSummary(),
    staleTime: 30000,
  });
  const storageByWs = new Map((storageSummary?.workspaces ?? []).map((r) => [r.workspace_id, r]));

  // Bulk actions used to be tappable twice, which fired every update twice.
  const [syncingAll, setSyncingAll] = useState(false);
  const [launchingScan, setLaunchingScan] = useState(false);

  // Mobile niceties: a search box and a per-card "Details & Webhook" collapse.
  const [searchQuery, setSearchQuery] = useState('');
  const [detailsOpen, setDetailsOpen] = useState<Record<string, boolean>>({});
  const toggleDetails = (id: string) => setDetailsOpen((prev) => ({ ...prev, [id]: !prev[id] }));

  // Deep-link from the dashboard Workspaces widget (?select=<id>)
  const [searchParams, setSearchParams] = useSearchParams();
  useEffect(() => {
    const select = searchParams.get('select');
    if (!select || ideWs) return;
    const ws = workspaces.find((w) => w.id === select);
    if (ws) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- deep-link selection on load
      void openIde(ws);
      setSearchParams({}, { replace: true });
    }
  }, [searchParams, workspaces, ideWs, setSearchParams, openIde]);

  const saveMutation = useMutation({
    mutationFn: (data: Partial<Workspace>) => {
      if (editingWs) {
        return api.updateWorkspace(editingWs.id, data);
      }
      return api.createWorkspace(data as Partial<Workspace> & { id: string });
    },
    onSuccess: (_res, data) => {
      queryClient.invalidateQueries({ queryKey: ['workspaces'] });
      setIsModalOpen(false);
      setEditingWs(null);
      toast.success(editingWs ? 'Workspace updated' : 'Workspace created');
      // A new Nextcloud-backed workspace starts empty: pull its folder now
      // instead of waiting for the background sync.
      if (!editingWs && data.id && usesNextcloud(data.sync_mode)) {
        const id = data.id;
        toast.promise(
          api.syncWorkspace(id).then(() => queryClient.invalidateQueries({ queryKey: ['workspaces'] })),
          {
            loading: `Syncing ${id} with Nextcloud...`,
            success: `${id} synced with Nextcloud`,
            error: (e: Error) => `First Nextcloud sync failed: ${e.message}`,
          },
        );
      }
    },
    onError: (err: Error) => toast.error(err.message || 'Failed to save workspace'),
  });

  /** Admin-only purge of all files in the workspace being edited. */
  const purgeEditingWs = async () => {
    if (!editingWs) return;
    const s = storageByWs.get(editingWs.id);
    const used = s?.used_bytes ?? 0;
    const count = s?.artifact_count ?? 0;
    const ok = await confirmDialog({
      title: 'Remove all files',
      body: `Remove ALL files from "${editingWs.display_name || editingWs.id}"? This will remove about ${count} file(s) and free ${fmtBytes(used)}.`,
      confirmLabel: 'Remove all files',
      danger: true,
    });
    if (!ok) return;
    try {
      const resp = await api.purgeWorkspaceFiles(editingWs.id, editingWs.id, false);
      toast.success(`Removed ${resp.deleted_files} file(s), freed ${fmtBytes(resp.freed_bytes)}`);
      void queryClient.invalidateQueries({ queryKey: ['workspace-storage-summary'] });
      void queryClient.invalidateQueries({ queryKey: ['workspaces'] });
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Failed to remove files');
    }
  };

  // Inline toggles (star / share) patch a single field; they must UPDATE, never
  // create, even when the edit modal is closed.
  const updateMutation = useMutation({
    mutationFn: (data: { id: string } & Partial<Workspace>) => {
      const { id, ...patch } = data;
      return api.updateWorkspace(id, patch);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['workspaces'] });
    },
    onError: (err: Error) => toast.error(err.message || 'Failed to update workspace'),
  });

  const deleteMutation = useMutation({
    mutationFn: ({ id, deleteArtifacts }: { id: string; deleteArtifacts?: boolean }) =>
      api.deleteWorkspace(id, deleteArtifacts),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['workspaces'] });
      toast.success('Workspace deleted');
    },
    onError: (err: Error, variables) => {
      const response = (err as Error & {
        response?: { data?: { needs_confirmation?: boolean; artifact_count?: number } };
      }).response?.data;
      if (response?.needs_confirmation) {
        const ws = workspaces.find((item) => item.id === variables.id);
        setDeleteArtifactPrompt({
          id: variables.id,
          name: ws?.display_name || variables.id,
          count: Number(response.artifact_count || 0),
        });
        return;
      }
      toast.error(err.message || 'Failed to delete workspace');
    },
  });

  const pullMutation = useMutation({
    mutationFn: (id: string) => api.pullWorkspace(id),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ['workspaces'] });
      const note = data.recovery_note ? ` (${data.recovery_note})` : '';
      toast.success(`Successfully pulled latest changes on ${data.branch}${note}`);
    },
    onError: (err: Error) => toast.error(err.message || 'Git pull failed'),
  });

  // A Nextcloud-backed workspace has no git remote to pull: "Sync now" runs
  // its two-way sync instead.
  const syncMutation = useMutation({
    mutationFn: (id: string) => api.syncWorkspace(id),
    onSuccess: (data, id) => {
      queryClient.invalidateQueries({ queryKey: ['workspaces'] });
      const r = data.result;
      const conflicts = r?.conflicts?.length ?? 0;
      toast.success(
        conflicts
          ? `${id} synced with ${conflicts} conflict${conflicts === 1 ? '' : 's'} (both copies kept)`
          : `${id} synced with Nextcloud`,
      );
    },
    onError: (err: Error) => toast.error(err.message || 'Nextcloud sync failed'),
  });

  /** Bring every workspace up to date the way its storage works: pull git, sync Nextcloud. */
  const syncAll = async () => {
    const runs = workspaces.map((ws) =>
      usesGit(ws.sync_mode) ? api.pullWorkspace(ws.id) : api.syncWorkspace(ws.id),
    );
    setSyncingAll(true);
    try {
      await toast.promise(
        Promise.allSettled(runs).then((results) => {
          const failed = results.filter((r) => r.status === 'rejected').length;
          if (failed) throw new Error(`${failed} of ${results.length} workspaces failed to update`);
        }).finally(() => queryClient.invalidateQueries({ queryKey: ['workspaces'] })),
        {
          loading: 'Updating every workspace...',
          success: 'All workspaces up to date',
          error: (e: Error) => e.message,
        },
      );
    } finally {
      setSyncingAll(false);
    }
  };

  const revertMutation = useMutation({
    mutationFn: (id: string) => api.revertWorkspace(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['workspaces'] });
      toast.success('Workspace reverted to previous stable state');
    },
    onError: (err: Error) => toast.error(err.message || 'Revert failed'),
  });

  const openEdit = (ws: Workspace) => {
    setEditingWs(ws);
    setForm(ws);
    setPathError(null);
    setExcludeDraft('');
    setIsModalOpen(true);
  };

  const openCreate = () => {
    setEditingWs(null);
    setForm(newWorkspaceForm());
    setPathError(null);
    setExcludeDraft('');
    setIsModalOpen(true);
  };

  const copyToClipboard = async (text: string, id: string) => {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      toast.error('Could not copy: select the text and copy it by hand');
      return;
    }
    setCopiedId(id);
    toast.success('Copied to clipboard');
    setTimeout(() => setCopiedId(null), 2000);
  };

  // The token is not part of the URL: GitHub signs each delivery with it and
  // GitLab sends it in a header. The server never returns a saved token, so
  // only a freshly generated one can be shown (and copied) here.
  const getWebhookUrl = (id: string) => `${window.location.origin}/api/webhook/git-pull/${encodeURIComponent(id)}`;

  const draftWorkspaceId = editingWs?.id || form.id || 'workspace-id';
  const draftWebhookToken = form.webhook_token || '';
  const draftWebhookUrl = getWebhookUrl(draftWorkspaceId);

  // Only run the search against what the card actually shows (name, path, id).
  const filteredWorkspaces = searchQuery.trim().length === 0
    ? workspaces
    : workspaces.filter((ws) =>
        [ws.display_name, ws.local_path, ws.id].some((v) => (v ?? '').toLowerCase().includes(searchQuery.trim().toLowerCase())),
      );

  return (
    <div className="space-y-8 pb-12 animate-in fade-in duration-500">
      <header className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
        <div>
          <h2 className="text-3xl font-bold tracking-tight text-white">{isAdmin ? 'Workspaces' : 'My Workspaces'}</h2>
          <p className="mt-1 text-slate-400">{isAdmin ? 'Manage repository locations and automated sync triggers.' : 'View your workspaces and shared resources.'}</p>
        </div>
        {isAdmin && (
          <div className="flex flex-wrap items-center gap-3">
            <button
              onClick={() => void syncAll()}
              disabled={workspaces.length === 0 || syncingAll}
              title="Pull every git workspace and sync every Nextcloud workspace"
              className="glass-button px-5 py-2.5 pointer-coarse:min-h-11 bg-slate-800/40 border-slate-700/50 text-slate-300 font-bold flex items-center gap-2 disabled:opacity-40"
            >
              <GitPullRequest size={18} />
              Sync All
            </button>
            <button
              onClick={() => setIsQuotasOpen(true)}
              className="glass-button px-5 py-2.5 pointer-coarse:min-h-11 bg-slate-800/40 border-slate-700/50 text-slate-300 font-bold flex items-center gap-2"
            >
              <Database size={18} />
              Storage &amp; Quotas
            </button>
            <button
              onClick={openCreate}
              className="glass-button px-5 py-2.5 pointer-coarse:min-h-11 bg-indigo-600/20 border-indigo-500/30 text-indigo-300 font-bold flex items-center gap-2"
            >
              <Plus size={18} />
              Add Workspace
            </button>
          </div>
        )}
      </header>

      {!isLoading && !workspacesError && workspaces.length > 0 && (
        <div className="relative">
          <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500 pointer-events-none" />
          <input
            type="search"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            aria-label="Search workspaces"
            placeholder="Search workspaces..."
            className="glass-input w-full pl-10 pr-4 py-2.5 pointer-coarse:min-h-11 text-sm text-slate-100 placeholder:text-slate-500"
          />
        </div>
      )}

      {isAdmin && (
        <div className="glass-card p-3 sm:p-4 border-l-4 border-l-purple-500 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div className="flex items-center gap-3 min-w-0">
            <div className="p-2 rounded-xl bg-purple-500/10">
              <Brain size={20} className="text-purple-400" />
            </div>
            <div>
              <h3 className="text-sm font-bold text-white">Raven Autonomous Scan</h3>
              <p className="text-xs text-slate-400">Deploy Raven to scan workspaces for anomalies, security issues, and stability.</p>
            </div>
          </div>
          <button
            onClick={async () => {
              setLaunchingScan(true);
              try {
                await toast.promise(
                  api.createUserMission('System diagnostic and maintenance scan', 2),
                  {
                    loading: 'Launching Raven mission...',
                    success: (data) => {
                      return `Raven mission #${data.mission.id} deployed`;
                    },
                    error: 'Failed to launch Raven mission'
                  }
                );
              } finally {
                setLaunchingScan(false);
              }
            }}
            disabled={launchingScan}
            className="glass-button px-6 py-2.5 pointer-coarse:min-h-11 bg-purple-600/20 border-purple-500/30 text-purple-300 font-bold flex items-center justify-center gap-2 hover:bg-purple-600/30 transition-colors shrink-0 disabled:opacity-50"
          >
            <Brain size={18} />
            Launch Scan
          </button>
        </div>
      )}

      <div className="grid grid-cols-1 gap-6">
        {isLoading ? (
          <div className="glass-panel p-12 flex items-center justify-center">
            <div className="flex flex-col items-center gap-4">
               <div className="w-12 h-12 border-4 border-indigo-500/30 border-t-indigo-500 rounded-full animate-spin" />
               <p className="text-slate-500 font-medium">Loading system registries...</p>
            </div>
          </div>
        ) : workspacesError ? (
          // A failed read used to render "No Workspaces Found", which claims
          // there are none when the truth is that we could not ask.
          <div className="glass-panel p-12 text-center">
            <Database size={48} className="mx-auto text-amber-500/40 mb-4" />
            <h3 className="text-xl font-bold text-white">Could not load your workspaces</h3>
            <p className="text-amber-200 mt-2 max-w-md mx-auto text-sm">
              {errorText(workspacesErrorObj, 'The workspace service did not answer.')}
            </p>
            <button
              onClick={() => void refetchWorkspaces()}
              className="mt-6 glass-button px-8 py-3 pointer-coarse:min-h-11 font-bold"
            >
              Try again
            </button>
          </div>
        ) : workspaces.length === 0 ? (
          <div className="glass-panel p-12 text-center">
            <Database size={48} className="mx-auto text-slate-700 mb-4" />
            <h3 className="text-xl font-bold text-white">No Workspaces Found</h3>
            <p className="text-slate-500 mt-2 max-w-md mx-auto">
              {isAdmin
                ? 'Add a workspace backed by a git repository, a Nextcloud folder, or both.'
                : 'No workspace is shared with you yet. Ask Raven in chat to create one, or ask an admin to share one.'}
            </p>
            {isAdmin && (
              <button
                onClick={openCreate}
                className="mt-6 glass-button px-8 py-3 pointer-coarse:min-h-11 font-bold"
              >
                Get Started
              </button>
            )}
          </div>
        ) : filteredWorkspaces.length === 0 ? (
          <div className="glass-panel p-8 text-center">
            <Search size={40} className="mx-auto text-slate-700 mb-4" />
            <p className="text-slate-400">No workspaces match your search.</p>
          </div>
        ) : (
          filteredWorkspaces.map((ws) => {
            const isPulling = pullMutation.isPending && pullMutation.variables === ws.id;
            const isSyncing = syncMutation.isPending && syncMutation.variables === ws.id;
            // The star, share and delete buttons fired with no busy state, so a
            // slow update looked like nothing had happened and invited a second
            // click. Disable the row's own button while its mutation runs.
            const isUpdating = updateMutation.isPending && updateMutation.variables?.id === ws.id;
            const isDeleting = deleteMutation.isPending && deleteMutation.variables?.id === ws.id;
            const mode = storageValue(ws.sync_mode);
            const storageLabel = STORAGE_OPTIONS.find((o) => o.value === mode)?.label ?? mode;
            return (
            <div key={ws.id} className="glass-panel group overflow-hidden border-white/5 hover:border-white/10 transition-colors">
              <div className="flex flex-col xl:flex-row">
                {/* Info Section */}
                <div className="flex-1 min-w-0 p-4 sm:p-6 border-b xl:border-b-0 xl:border-r border-white/5">
                  <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between mb-4">
                    <div className="flex items-center gap-3 min-w-0">
                      <div className="p-3 rounded-2xl bg-indigo-500/10 text-indigo-400 shrink-0">
                        <Database size={24} />
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="text-xl font-bold text-white truncate max-w-full">{ws.display_name}</h3>
                          {ws.is_default && (
                            <span className="flex items-center gap-1 bg-emerald-500/10 text-emerald-400 px-2 py-0.5 rounded text-[10px] font-black uppercase tracking-widest border border-emerald-500/20">
                              <Star size={10} /> Default
                            </span>
                          )}
                          {ws.owner_user === 'default' && (
                            <span className="flex items-center gap-1 bg-blue-500/10 text-blue-400 px-2 py-0.5 rounded text-[10px] font-black uppercase tracking-widest border border-blue-500/20">
                              <Globe size={10} /> Shared
                            </span>
                          )}
                          {ws.quarantined && (
                            <span className="flex items-center gap-1 bg-red-500/10 text-red-400 px-2 py-0.5 rounded text-[10px] font-black uppercase tracking-widest border border-red-500/20 animate-pulse">
                              <ShieldAlert size={10} /> Quarantined
                            </span>
                          )}
                        </div>
                        <p className="text-xs font-mono text-slate-500 truncate">ID: {ws.id}</p>
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-1 sm:gap-2">
                      <button
                        onClick={() => void openIde(ws)}
                        aria-label={`Open ${ws.display_name}`}
                        title="Open workspace files (IDE)"
                        className="px-4 py-2.5 pointer-coarse:min-h-11 bg-indigo-600/90 hover:bg-indigo-600 text-white font-bold text-sm flex items-center gap-2 shrink-0 rounded-xl transition-colors"
                      >
                        <FolderOpen size={16} />
                        Open Workspace
                      </button>
                      <button
                        onClick={() => void openIde(ws, 'artifacts')}
                        aria-label={`Open artifacts for ${ws.display_name}`}
                        title="Open workspace artifacts"
                        className="px-4 py-2.5 pointer-coarse:min-h-11 bg-white/5 hover:bg-white/10 border border-white/10 text-slate-200 font-bold text-sm flex items-center gap-2 shrink-0 rounded-xl transition-colors"
                      >
                        <Package size={16} />
                        Artifacts
                      </button>
                      {isAdmin && (
                        <>
                          <button
                            onClick={() => updateMutation.mutate({ id: ws.id, is_default: !ws.is_default })}
                            disabled={isUpdating}
                            className={`${ICON_BUTTON} ${ws.is_default ? 'text-emerald-400 hover:bg-emerald-500/10' : 'text-slate-500 hover:text-emerald-400 hover:bg-white/5'} disabled:opacity-50 disabled:cursor-not-allowed`}
                            title={ws.is_default ? 'Unset as default' : 'Set as default'}
                            aria-label={ws.is_default ? 'Unset as default' : 'Set as default'}
                            aria-pressed={!!ws.is_default}
                          >
                            <Star size={18} />
                          </button>
                          <button
                            onClick={() => updateMutation.mutate({ id: ws.id, owner_user: ws.owner_user === 'default' ? null : 'default' })}
                            disabled={isUpdating}
                            className={`${ICON_BUTTON} ${ws.owner_user === 'default' ? 'text-blue-400 hover:bg-blue-500/10' : 'text-slate-500 hover:text-blue-400 hover:bg-white/5'} disabled:opacity-50 disabled:cursor-not-allowed`}
                            title={ws.owner_user === 'default' ? 'Unshare (make private)' : 'Share with all users'}
                            aria-label={ws.owner_user === 'default' ? 'Unshare (make private)' : 'Share with all users'}
                            aria-pressed={ws.owner_user === 'default'}
                          >
                            <Globe size={18} />
                          </button>
                          <button
                            onClick={() => setSecretsWs(ws)}
                            className={`${ICON_BUTTON} text-slate-500 hover:text-indigo-400 hover:bg-white/5`}
                            title="Secrets & Environment"
                            aria-label="Secrets & Environment"
                          >
                            <KeyRound size={18} />
                          </button>
                          <button
                            onClick={() => openEdit(ws)}
                            className={`${ICON_BUTTON} text-slate-500 hover:text-white hover:bg-white/5`}
                            title="Configure"
                            aria-label={`Configure ${ws.display_name}`}
                          >
                            <Edit3 size={18} />
                          </button>
                          <button
                            onClick={async () => {
                              if (
                                await confirmDialog({
                                  title: 'Delete this workspace?',
                                  body: `Delete ${ws.display_name}? Its registration and sandbox are removed.`,
                                  confirmLabel: 'Delete',
                                  danger: true,
                                })
                              ) {
                                deleteMutation.mutate({ id: ws.id });
                              }
                            }}
                            disabled={isDeleting}
                            className={`${ICON_BUTTON} text-slate-500 hover:text-red-400 hover:bg-red-500/10 disabled:opacity-50 disabled:cursor-not-allowed`}
                            title="Delete"
                            aria-label={`Delete ${ws.display_name}`}
                          >
                            <Trash2 size={18} />
                          </button>
                        </>
                      )}
                    </div>
                  </div>

                  {(() => {
                    const s = storageByWs.get(ws.id);
                    const used = s?.used_bytes ?? 0;
                    const quotaMb = s?.quota_mb ?? ws.quota_mb ?? null;
                    const quotaBytes = quotaMb ? quotaMb * 1024 * 1024 : null;
                    const pct = quotaBytes ? Math.min(100, (used / quotaBytes) * 100) : null;
                    const fmt = (n: number) => n < 1024 ? `${n} B` : n < 1024 * 1024 ? `${(n / 1024).toFixed(1)} KB` : n < 1024 * 1024 * 1024 ? `${(n / (1024 * 1024)).toFixed(1)} MB` : `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
                    return (
                      <div className="mt-3 rounded-xl bg-white/5 border border-white/10 p-3 space-y-2">
                        <div className="flex flex-wrap items-center gap-2 text-xs text-slate-300">
                          <span className="px-2 py-1 rounded-full bg-black/20 border border-white/10">{s?.artifact_count ?? 0} artifacts</span>
                          <span className="px-2 py-1 rounded-full bg-black/20 border border-white/10">{fmt(used)} used</span>
                          <span className="px-2 py-1 rounded-full bg-black/20 border border-white/10">{quotaMb ? `${quotaMb} MB quota` : 'Unlimited quota'}</span>
                        </div>
                        <div className="h-2 bg-black/30 rounded-full overflow-hidden">
                          <div className={`${pct && pct > 90 ? 'bg-red-500' : pct && pct > 75 ? 'bg-amber-500' : 'bg-indigo-500'} h-full`} style={{ width: `${pct ?? (used > 0 ? 100 : 0)}%`, opacity: quotaBytes ? 1 : 0.35 }} />
                        </div>
                      </div>
                    );
                  })()}

                  {/* Storage summary: always visible so Pull/Sync stays one tap away on mobile. */}
                  <div className="flex items-center justify-between gap-2 mt-1">
                    <div className="flex items-center gap-2 text-sm text-slate-300 min-w-0">
                      {usesGit(ws.sync_mode) ? (
                        <>
                          <GitPullRequest size={14} className="text-slate-600 shrink-0" />
                          <span className="truncate">{ws.git_remote || 'origin'}/{ws.default_branch || 'main'}</span>
                        </>
                      ) : (
                        <>
                          <Cloud size={14} className="text-slate-600 shrink-0" />
                          <span className="font-mono truncate">{ws.nextcloud_path}</span>
                        </>
                      )}
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      <span className="text-[10px] font-black uppercase tracking-widest text-slate-500">{storageLabel}</span>
                      {usesGit(ws.sync_mode) ? (
                        <button
                          onClick={() => pullMutation.mutate(ws.id)}
                          disabled={isPulling}
                          className="pointer-coarse:min-h-11 px-1 text-[10px] font-black uppercase tracking-widest text-indigo-400 hover:text-indigo-300 transition-colors disabled:opacity-50"
                        >
                          {isPulling ? 'Pulling...' : 'Pull Now'}
                        </button>
                      ) : (
                        <button
                          onClick={() => syncMutation.mutate(ws.id)}
                          disabled={isSyncing}
                          className="pointer-coarse:min-h-11 px-1 text-[10px] font-black uppercase tracking-widest text-indigo-400 hover:text-indigo-300 transition-colors disabled:opacity-50"
                        >
                          {isSyncing ? 'Syncing...' : 'Sync Now'}
                        </button>
                      )}
                    </div>
                  </div>

                  <button
                    type="button"
                    onClick={() => toggleDetails(ws.id)}
                    aria-expanded={!!detailsOpen[ws.id]}
                    className="md:hidden pointer-coarse:min-h-11 w-full mt-3 flex items-center justify-center gap-2 rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-xs font-bold text-slate-300"
                  >
                    <span>Details &amp; Webhook</span>
                    <ChevronDown size={14} className={detailsOpen[ws.id] ? 'rotate-180 transition-transform' : 'transition-transform'} />
                  </button>

                  <div
                    className={cn('mt-4', detailsOpen[ws.id] ? 'block' : 'hidden md:block')}
                    data-testid={`workspace-details-${ws.id}`}
                  >
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                      <div className="space-y-1 min-w-0">
                        <p className="text-[10px] font-black uppercase tracking-widest text-slate-500">Path</p>
                        <div className="flex items-center gap-2 text-sm text-slate-300 min-w-0">
                          <Folder size={14} className="text-slate-600 shrink-0" />
                          <span className="font-mono truncate">{ws.local_path}</span>
                        </div>
                      </div>
                      <div className="space-y-1 min-w-0">
                        <p className="text-[10px] font-black uppercase tracking-widest text-slate-500">Created</p>
                        <div className="flex items-center gap-2 text-sm text-slate-300">
                          <Calendar size={14} className="text-slate-600 shrink-0" />
                          <span>{formatDateTime(ws.created_at) ?? 'Unknown'}</span>
                        </div>
                      </div>
                      {ws.nextcloud_path && (
                        <div className="space-y-1 min-w-0">
                          <p className="text-[10px] font-black uppercase tracking-widest text-slate-500">Nextcloud Sync</p>
                          <NextcloudSyncStatus ws={ws} />
                        </div>
                      )}
                      {ws.repo_url && usesGit(ws.sync_mode) && (
                        <div className="space-y-1 sm:col-span-2 min-w-0">
                          <p className="text-[10px] font-black uppercase tracking-widest text-slate-500">Source Repository</p>
                          <div className="flex items-center gap-2 text-sm text-slate-300 min-w-0">
                            <Globe size={14} className="text-slate-600 shrink-0" />
                            <span className="truncate">{ws.repo_url}</span>
                          </div>
                        </div>
                      )}
                      {Array.isArray(ws.excludes) && ws.excludes.length > 0 && (
                        <div className="space-y-1 sm:col-span-2">
                          <p className="text-[10px] font-black uppercase tracking-widest text-slate-500">Sync Exclusions</p>
                          <div className="flex flex-wrap gap-1.5">
                            {ws.excludes.map((ex, idx) => (
                              <span key={idx} className="bg-white/5 border border-white/10 px-1.5 py-0.5 rounded text-[10px] font-bold text-slate-400 break-all">
                                {ex}
                              </span>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  </div>

                  {ws.quarantined && (
                    <div className="mt-6 p-4 rounded-2xl bg-red-500/5 border border-red-500/10 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
                      <div className="flex items-center gap-3">
                        <AlertTriangle className="text-red-400 shrink-0" size={20} />
                        <div>
                          <p className="text-xs font-bold text-white uppercase tracking-widest">Autonomous Lockdown</p>
                          <p className="text-xs text-slate-400">
                            {ws.last_raven_mission_id
                              ? `Raven flagged this workspace after Mission #${ws.last_raven_mission_id}.`
                              : 'Raven flagged this workspace after repeated failed edits.'}{' '}
                            Operations are restricted.
                          </p>
                        </div>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          onClick={async () => {
                            if (
                              await confirmDialog({
                                title: 'Revert this workspace?',
                                body: 'Revert this workspace to its previous stable state? This discards the last Raven patch.',
                                confirmLabel: 'Revert',
                                danger: true,
                              })
                            ) {
                              revertMutation.mutate(ws.id);
                            }
                          }}
                          disabled={revertMutation.isPending}
                          className="glass-button pointer-coarse:min-h-11 bg-emerald-500/10 border-emerald-500/20 text-emerald-300 hover:bg-emerald-500/20 px-4 py-2 flex items-center gap-2 text-[10px] font-black uppercase tracking-widest"
                        >
                          <RotateCcw size={12} className={revertMutation.isPending ? 'animate-spin' : ''} />
                          {revertMutation.isPending ? 'Reverting...' : 'Rollback & Restore'}
                        </button>
                        {isAdmin && (
                          <button
                            onClick={() => {
                              toast.promise(
                                api.createUserMission(`Investigate and fix quarantined workspace: ${ws.display_name}`, 3),
                                {
                                  loading: 'Sending Raven to investigate...',
                                  success: (data) => `Raven mission #${data.mission.id} deployed`,
                                  error: 'Failed to launch Raven mission'
                                }
                              );
                            }}
                            className="glass-button pointer-coarse:min-h-11 bg-purple-500/10 border-purple-500/20 text-purple-300 hover:bg-purple-500/20 px-4 py-2 flex items-center gap-2 text-[10px] font-black uppercase tracking-widest"
                          >
                            <Brain size={12} />
                            Send Raven
                          </button>
                        )}
                      </div>
                    </div>
                  )}
                </div>

                {/* Webhook Section: only a git workspace has anything to pull. */}
                {usesGit(ws.sync_mode) && (
                <div
                  className={cn('w-full xl:w-96 p-4 sm:p-6 bg-white/[0.01] min-w-0', detailsOpen[ws.id] ? 'block' : 'hidden md:block')}
                  data-testid={`workspace-webhook-${ws.id}`}
                >
                   <div className="flex items-center justify-between mb-4">
                      <h4 className="text-xs font-black uppercase tracking-widest text-slate-400">Push Webhook</h4>
                      <div className={`px-2 py-0.5 rounded-full text-[10px] font-black uppercase tracking-widest ${ws.auto_pull_enabled && followsRemote(ws.sync_mode) ? 'bg-emerald-500/10 text-emerald-400' : 'bg-white/5 text-slate-500'}`}>
                        {!ws.auto_pull_enabled ? 'Disabled' : followsRemote(ws.sync_mode) ? 'Active' : 'Ignored'}
                      </div>
                   </div>

                   {ws.auto_pull_enabled && !followsRemote(ws.sync_mode) ? (
                     <p className="text-xs text-slate-400">
                       This checkout's own history is authoritative, so pushes to the remote are not pulled here.
                       {isAdmin && ' Choose "Git (follows remote)" under Configure to pull on every push.'}
                     </p>
                   ) : ws.auto_pull_enabled ? (
                     <div className="space-y-4">
                        <div>
                          <p className="text-[10px] text-slate-500 mb-1.5 ml-1">Payload URL</p>
                          <div className="flex items-center gap-2 p-2 rounded-lg bg-black/40 border border-white/5 font-mono text-[10px] text-slate-400 min-w-0">
                            <span className="truncate flex-1 min-w-0">{getWebhookUrl(ws.id)}</span>
                            <button
                              onClick={() => void copyToClipboard(getWebhookUrl(ws.id), ws.id)}
                              className={`${ICON_BUTTON} p-1.5 rounded-md hover:bg-white/10 text-slate-500 hover:text-white`}
                              aria-label="Copy payload URL"
                            >
                              {copiedId === ws.id ? <Check size={14} className="text-emerald-400" /> : <Copy size={14} />}
                            </button>
                          </div>
                        </div>
                        <div className="flex items-center gap-2 text-xs text-slate-500 bg-white/5 p-3 rounded-lg border border-white/5">
                           <ShieldCheck size={14} className="text-emerald-500 shrink-0" />
                           <span>Deliveries must carry the workspace's secret token. It is stored encrypted and never shown again; regenerate it under Configure.</span>
                        </div>
                     </div>
                   ) : (
                     <div className="flex flex-col items-center justify-center py-4 text-center">
                        <GitPullRequest size={32} className="text-slate-700 mb-2" />
                        <p className="text-xs text-slate-500">Pushes to the remote are not pulled automatically.</p>
                        {isAdmin && (
                          <button
                            onClick={() => openEdit(ws)}
                            className="mt-2 pointer-coarse:min-h-11 px-2 text-[10px] font-bold text-indigo-400 hover:text-indigo-300 uppercase tracking-widest"
                          >
                            Enable Now
                          </button>
                        )}
                     </div>
                   )}
                </div>
                )}
              </div>
            </div>
            );
          })
        )}
      </div>

      {ideWs && (
        <WorkspaceIDE
          key={ideWs.id}
          workspace={ideWs}
          initialPath={ideInitialPath}
          initialView={ideInitialView}
          initialSession={ideSession}
          onClose={() => {
            setIdeWs(null);
            setIdeInitialPath(null);
            setIdeInitialView(undefined);
            setIdeSession(null);
          }}
        />
      )}
      {secretsWs && (
        <WorkspaceSecrets workspace={secretsWs} onClose={() => setSecretsWs(null)} />
      )}

      <Modal
        isOpen={isModalOpen}
        onClose={() => setIsModalOpen(false)}
        title={editingWs ? `Configure ${editingWs.display_name}` : 'Register New Workspace'}
      >
        <div className="space-y-6">
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <label className="space-y-2">
              <span className="text-[10px] font-black uppercase tracking-widest text-slate-500">Workspace ID</span>
              <input 
                type="text" 
                value={form.id}
                disabled={Boolean(editingWs)}
                onChange={(e) => setForm({ ...form, id: e.target.value })}
                placeholder="project-id"
                className="glass-input w-full disabled:opacity-50"
              />
            </label>
            <label className="space-y-2">
              <span className="text-[10px] font-black uppercase tracking-widest text-slate-500">Display Name</span>
              <input 
                type="text" 
                value={form.display_name}
                onChange={(e) => setForm({ ...form, display_name: e.target.value })}
                placeholder="My Project"
                className="glass-input w-full"
              />
            </label>
          </div>

          <div className="space-y-2">
            <span className="text-[10px] font-black uppercase tracking-widest text-slate-500">Storage</span>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2" role="radiogroup" aria-label="Workspace storage">
              {STORAGE_OPTIONS.map((opt) => {
                const selected = storageValue(form.sync_mode) === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    role="radio"
                    aria-checked={selected}
                    onClick={() => setForm({ ...form, sync_mode: opt.value })}
                    className={`rounded-xl border px-2 py-2 text-xs font-semibold transition-colors pointer-coarse:min-h-11 ${
                      selected ? 'border-indigo-400/60 bg-indigo-500/20 text-indigo-200' : 'border-white/10 bg-white/5 text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
            <p className="text-xs text-slate-500">
              {STORAGE_OPTIONS.find((o) => o.value === storageValue(form.sync_mode))?.hint}
            </p>
          </div>

          <label className="space-y-2">
            <span className="text-[10px] font-black uppercase tracking-widest text-slate-500">
              Nextcloud Folder{usesNextcloud(form.sync_mode) ? '' : ' (optional backup target)'}
            </span>
            <div className="relative">
              <Cloud size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-600" />
              <input
                type="text"
                value={form.nextcloud_path || ''}
                onChange={(e) => setForm({ ...form, nextcloud_path: e.target.value })}
                placeholder="/Documents/My Project"
                className="glass-input w-full pl-10"
                aria-label="Nextcloud folder"
              />
            </div>
            <p className="text-xs text-slate-500">
              Path inside the Nextcloud account of whoever syncs it first (set up under Identity). Changing it later starts a fresh sync history.
            </p>
          </label>

          {form.sync_mode !== 'nextcloud' && (
          <label className="space-y-2">
            <span className="text-[10px] font-black uppercase tracking-widest text-slate-500">Repository URL (GitHub/GitLab)</span>
            <div className="relative">
              <Globe size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-600" />
              <input 
                type="text" 
                value={form.repo_url || ''}
                onChange={(e) => setForm({ ...form, repo_url: e.target.value })}
                placeholder="https://github.com/user/repo.git"
                className="glass-input w-full pl-10"
              />
            </div>
            <p className="text-xs text-slate-500">Cloned into an empty workspace, and pulled from by webhooks.</p>
          </label>
          )}

          <label className="space-y-2">
            <span className="text-[10px] font-black uppercase tracking-widest text-slate-500">Path</span>
            <div className="relative">
              <Folder size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-600" />
              <input 
                type="text" 
                value={form.local_path || ''}
                onChange={(e) => {
                  const val = e.target.value;
                  setForm({ ...form, local_path: val });
                  if (form.scope === 'user' && /^\//.test(val)) {
                    setPathError('User workspaces must use relative paths (e.g. "my-project")');
                  } else {
                    setPathError(null);
                  }
                }}
                placeholder={editingWs ? 'my-project' : 'Leave empty to use the workspace ID'}
                className={`glass-input w-full pl-10 ${pathError ? 'border-red-500/50' : ''}`}
              />
            </div>
            <p className="text-xs text-slate-500">Folder under the workspace root. Only system workspaces may use an absolute path inside it.</p>
            {pathError && <p className="text-xs text-red-400 mt-1">{pathError}</p>}
          </label>

          {form.sync_mode !== 'nextcloud' && (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <label className="space-y-2">
              <span className="text-[10px] font-black uppercase tracking-widest text-slate-500">Git Remote</span>
              <input 
                type="text" 
                value={form.git_remote || ''}
                onChange={(e) => setForm({ ...form, git_remote: e.target.value })}
                placeholder="origin"
                className="glass-input w-full"
              />
            </label>
            <label className="space-y-2">
              <span className="text-[10px] font-black uppercase tracking-widest text-slate-500">Default Branch</span>
              <input 
                type="text" 
                value={form.default_branch || ''}
                onChange={(e) => setForm({ ...form, default_branch: e.target.value })}
                placeholder="main"
                className="glass-input w-full"
              />
            </label>
          </div>
          )}

          <div className="p-4 rounded-2xl bg-indigo-500/5 border border-indigo-500/10 space-y-4">
             {usesGit(form.sync_mode) && (
             <div className="flex items-center justify-between gap-3">
                <div className="min-w-0">
                   <h4 className="text-sm font-bold text-white flex items-center gap-2">
                      <GitPullRequest size={16} className="text-indigo-400 shrink-0" />
                      Pull on Push
                   </h4>
                   <p className="text-xs text-slate-500">
                     {followsRemote(form.sync_mode)
                       ? 'A push webhook from GitHub or GitLab fast-forwards this checkout.'
                       : 'Ignored while local git is authoritative; choose "Git (follows remote)" to use it.'}
                   </p>
                </div>
                <Toggle
                  ariaLabel="Toggle automated sync"
                  checked={!!form.auto_pull_enabled}
                  onChange={(on) => setForm({ ...form, auto_pull_enabled: on })}
                />
             </div>
             )}

             {usesGit(form.sync_mode) && !usesNextcloud(form.sync_mode) && (
             <div className="flex items-center justify-between gap-3">
                <div className="min-w-0">
                   <h4 className="text-sm font-bold text-white flex items-center gap-2">
                      <Save size={16} className="text-indigo-400 shrink-0" />
                      Nextcloud Backup
                   </h4>
                   <p className="text-xs text-slate-500">After each successful pull, copy the checkout to the Nextcloud folder above.</p>
                </div>
                <Toggle
                  ariaLabel="Toggle nextcloud backup"
                  checked={!!form.auto_backup_enabled}
                  onChange={(on) => setForm({ ...form, auto_backup_enabled: on })}
                />
             </div>
             )}

              {(usesNextcloud(form.sync_mode) || form.auto_backup_enabled) && (
              <div className={usesGit(form.sync_mode) ? 'pt-2 border-t border-white/5' : ''}>
                <p className="text-[10px] font-black uppercase tracking-widest text-slate-500 mb-1">Nextcloud Sync Exclusions</p>
                <p className="text-xs text-slate-500 mb-2">Files or folders (glob patterns) that never travel to or from Nextcloud. .git is always excluded.</p>
                <div className="flex flex-wrap gap-2 mb-3">
                   {(Array.isArray(form.excludes) ? form.excludes : []).map((ex, idx) => (
                      <span key={idx} className="flex items-center gap-1 pl-2 rounded-lg bg-indigo-500/10 text-indigo-300 text-xs font-bold border border-indigo-500/20 break-all">
                         {ex}
                         <button
                            type="button"
                            aria-label={`Remove exclusion ${ex}`}
                            onClick={() => setForm({ ...form, excludes: (Array.isArray(form.excludes) ? form.excludes : []).filter((_, i) => i !== idx) })}
                            className={`${ICON_BUTTON} p-1.5 hover:text-red-400`}
                         >
                            <Trash2 size={12} />
                         </button>
                      </span>
                   ))}
                   {(!Array.isArray(form.excludes) || form.excludes.length === 0) && (
                      <p className="text-xs text-slate-500">No custom exclusions set.</p>
                   )}
                </div>
                <div className="flex gap-2">
                   <input
                      type="text"
                      value={excludeDraft}
                      onChange={(e) => setExcludeDraft(e.target.value)}
                      placeholder="e.g. node_modules or *.tmp"
                      aria-label="Exclusion to add"
                      className="glass-input flex-1 min-w-0 text-sm py-2"
                      onKeyDown={(e) => {
                         if (e.key === 'Enter') {
                            e.preventDefault();
                            addExclude();
                         }
                      }}
                   />
                   <button
                     type="button"
                     onClick={addExclude}
                     disabled={!excludeDraft.trim()}
                     className="glass-button px-4 pointer-coarse:min-h-11 text-sm font-bold disabled:opacity-40"
                   >
                     Add
                   </button>
                </div>
              </div>
              )}

             {usesGit(form.sync_mode) && form.auto_pull_enabled && followsRemote(form.sync_mode) && (
               <div className="space-y-4 animate-in slide-in-from-top-2 duration-300">
                  <label className="space-y-2 block">
                    <span className="text-[10px] font-black uppercase tracking-widest text-slate-400">Webhook Secret Token</span>
                    <div className="relative">
                      <ShieldCheck size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-600" />
                      <input
                        type="text"
                        value={form.webhook_token || ''}
                        onChange={(e) => setForm({ ...form, webhook_token: e.target.value })}
                        placeholder={editingWs ? 'Saved token kept (hidden)' : 'Secret for GitHub or GitLab'}
                        className="glass-input w-full pl-10 pr-28"
                      />
                      <button
                        type="button"
                        onClick={() => setForm({ ...form, webhook_token: generateWebhookToken() })}
                        className="absolute right-1 top-1/2 -translate-y-1/2 rounded-md px-2 py-1 pointer-coarse:min-h-11 text-[10px] font-black uppercase tracking-widest text-indigo-300 hover:bg-white/5"
                      >
                        {editingWs && !form.webhook_token ? 'New token' : 'Regenerate'}
                      </button>
                    </div>
                    {editingWs && !form.webhook_token && (
                      <p className="text-xs text-slate-500">The saved token is never shown again. Leave this empty to keep it, or make a new one and update the hook.</p>
                    )}
                  </label>

                  <div className="space-y-3 rounded-xl border border-white/10 bg-black/20 p-4">
                    <div>
                      <p className="text-[10px] font-black uppercase tracking-widest text-slate-400">Webhook Setup</p>
                      <p className="text-xs text-slate-500">Use these values when creating the repository webhook.</p>
                    </div>

                    <div className="space-y-2">
                      <p className="text-[10px] font-black uppercase tracking-widest text-slate-500">Payload URL</p>
                      <div className="flex items-center gap-2 rounded-lg border border-white/5 bg-black/40 p-2">
                        <div className="min-w-0 flex-1 font-mono text-[10px] text-slate-300 break-all">
                          {draftWebhookUrl}
                        </div>
                        <button
                          type="button"
                          onClick={() => void copyToClipboard(draftWebhookUrl, `draft-url-${draftWorkspaceId}`)}
                          className={`${ICON_BUTTON} rounded-md text-slate-500 hover:bg-white/5 hover:text-white`}
                          aria-label="Copy payload URL"
                        >
                          {copiedId === `draft-url-${draftWorkspaceId}` ? <Check size={14} className="text-emerald-400" /> : <Copy size={14} />}
                        </button>
                      </div>
                    </div>

                    <div className="space-y-2">
                      <p className="text-[10px] font-black uppercase tracking-widest text-slate-500">Secret Token</p>
                      <div className="flex items-center gap-2 rounded-lg border border-white/5 bg-black/40 p-2">
                        <div className="min-w-0 flex-1 font-mono text-[10px] text-slate-300 break-all">
                          {draftWebhookToken || (editingWs ? 'Hidden: the saved token is unchanged.' : 'Generate or enter a token to use as the webhook secret.')}
                        </div>
                        <button
                          type="button"
                          onClick={() => void copyToClipboard(draftWebhookToken || '', `draft-secret-${draftWorkspaceId}`)}
                          className={`${ICON_BUTTON} rounded-md text-slate-500 hover:bg-white/5 hover:text-white disabled:opacity-30`}
                          aria-label="Copy secret token"
                          disabled={!draftWebhookToken}
                        >
                          {copiedId === `draft-secret-${draftWorkspaceId}` ? <Check size={14} className="text-emerald-400" /> : <Copy size={14} />}
                        </button>
                      </div>
                    </div>

                    <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                      <div className="rounded-lg border border-white/5 bg-white/[0.03] p-3">
                        <p className="text-[10px] font-black uppercase tracking-widest text-slate-500">GitHub</p>
                        <p className="mt-1 text-xs text-slate-400">Content type: application/json</p>
                        <p className="text-xs text-slate-400">Event: Just the push event</p>
                        <p className="text-xs text-slate-400">Secret: the token above</p>
                      </div>
                      <div className="rounded-lg border border-white/5 bg-white/[0.03] p-3">
                        <p className="text-[10px] font-black uppercase tracking-widest text-slate-500">GitLab</p>
                        <p className="mt-1 text-xs text-slate-400">Trigger: Push events</p>
                        <p className="text-xs text-slate-400">Secret token: the token above</p>
                        <p className="text-xs text-slate-400">SSL verification: leave enabled</p>
                      </div>
                    </div>

                    <p className="text-xs text-slate-500">
                      Other senders can append <span className="font-mono">?token=&lt;secret&gt;</span> to the URL. Save the workspace before the first delivery.
                    </p>
                  </div>
               </div>
             )}
          </div>

          {isAdmin && (
            <>
              <label className="space-y-2 block">
                <span className="text-[10px] font-black uppercase tracking-widest text-slate-500">Storage Quota (MB)</span>
                <input
                  type="number"
                  min={1}
                  value={form.quota_mb ?? ''}
                  onChange={(e) => {
                    const v = e.target.value;
                    setForm({ ...form, quota_mb: v === '' ? null : Math.max(1, parseInt(v, 10) || 1) });
                  }}
                  placeholder="Unlimited"
                  className="glass-input w-full"
                />
                <p className="text-xs text-slate-500">Leave blank for unlimited. Admins only.</p>
              </label>
              <button
                onClick={() => void purgeEditingWs()}
                disabled={saveMutation.isPending}
                className="glass-button w-full py-2 border-red-500/30 bg-red-500/10 text-red-300 text-xs font-bold min-h-11 sm:min-h-0 disabled:opacity-50 disabled:cursor-not-allowed"
              >
                Remove all files
              </button>
            </>
          )}

          <div className="flex gap-3 pt-2">
            <button
              onClick={() => setIsModalOpen(false)}
              className="glass-button flex-1 py-3"
            >
              Cancel
            </button>
            <button
              onClick={() => {
                if (!form.id || !form.display_name || (editingWs && !form.local_path)) {
                  toast.error(editingWs ? 'Required fields: Name, Path' : 'Required fields: ID, Name');
                  return;
                }
                if (form.scope === 'user' && form.local_path && /^\//.test(form.local_path)) {
                  toast.error('User workspaces must use relative paths (e.g. "my-project"), not absolute paths');
                  return;
                }
                if (usesNextcloud(form.sync_mode) && !form.nextcloud_path?.trim()) {
                  toast.error('Nextcloud storage needs a Nextcloud folder');
                  return;
                }
                if (form.auto_backup_enabled && !usesNextcloud(form.sync_mode) && !form.nextcloud_path?.trim()) {
                  toast.error('Nextcloud backup needs a Nextcloud folder');
                  return;
                }
                saveMutation.mutate(workspacePayload(form, !editingWs));
              }}
              disabled={saveMutation.isPending}
              className="glass-button flex-1 py-3 bg-indigo-600/30 border-indigo-500/30 text-indigo-300 font-bold"
            >
              {saveMutation.isPending ? 'Saving...' : 'Save Workspace'}
            </button>
          </div>
        </div>
      </Modal>

      <StorageQuotasModal
        isOpen={isQuotasOpen}
        onClose={() => setIsQuotasOpen(false)}
        onChanged={() => {
          void queryClient.invalidateQueries({ queryKey: ['workspace-storage-summary'] });
          void queryClient.invalidateQueries({ queryKey: ['workspaces'] });
        }}
      />

      <Modal
        isOpen={Boolean(deleteArtifactPrompt)}
        onClose={() => setDeleteArtifactPrompt(null)}
        title="Workspace has saved artifacts"
        size="md"
      >
        <div className="space-y-5">
          <p className="text-sm text-slate-300">
            {deleteArtifactPrompt?.name} has {deleteArtifactPrompt?.count ?? 0} saved artifact
            {deleteArtifactPrompt?.count === 1 ? '' : 's'}. Deleting the workspace does not have to
            delete them.
          </p>
          <div className="space-y-2">
            <button
              onClick={() => {
                const prompt = deleteArtifactPrompt;
                setDeleteArtifactPrompt(null);
                if (prompt) deleteMutation.mutate({ id: prompt.id, deleteArtifacts: true });
              }}
              className="glass-button w-full py-3 border-red-500/30 bg-red-500/10 text-red-300 font-bold"
            >
              Delete workspace and artifacts
            </button>
            <button
              onClick={() => {
                const prompt = deleteArtifactPrompt;
                setDeleteArtifactPrompt(null);
                if (prompt) deleteMutation.mutate({ id: prompt.id, deleteArtifacts: false });
              }}
              className="glass-button w-full py-3"
            >
              Delete workspace, keep artifacts in library
            </button>
            <button
              onClick={() => setDeleteArtifactPrompt(null)}
              className="glass-button w-full py-3"
            >
              Cancel
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
};

export default Workspaces;
