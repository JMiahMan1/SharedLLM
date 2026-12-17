import { useEffect, useState } from 'react';
import { X, KeyRound, Plus, Trash2, Eye, EyeOff, Save, Loader2, Lock, ShieldCheck } from 'lucide-react';
import toast from 'react-hot-toast';
import { api, type Workspace } from '../../services/api';

interface WorkspaceSecretsProps {
  workspace: Workspace;
  onClose: () => void;
  onUpdated?: (updated: Partial<Workspace>) => void;
}

interface SecretRow {
  key: string;
  value: string;
}

type WorkspaceEnvUpdate = Partial<Workspace> & {
  env?: Record<string, string>;
  env_delete?: string[];
};

/**
 * Per-workspace Secrets & Environment editor.
 *
 * Secrets are stored encrypted at rest on the server and injected into every
 * command run in the workspace's sandbox. Existing values are never returned to
 * the browser (only their key names), so the UI can add new secrets and delete
 * existing ones; editing an existing value is done by deleting + re-adding.
 */
export function WorkspaceSecrets({ workspace, onClose, onUpdated }: WorkspaceSecretsProps) {
  const existingKeys: string[] = (workspace as Workspace & { env_keys?: string[] }).env_keys ?? [];
  const [deleted, setDeleted] = useState<string[]>([]);
  const [additions, setAdditions] = useState<SecretRow[]>([]);
  const [newKey, setNewKey] = useState('');
  const [newValue, setNewValue] = useState('');
  const [reveal, setReveal] = useState<Record<string, boolean>>({});
  const [privacy, setPrivacy] = useState<'private' | 'dev'>(workspace.privacy === 'dev' ? 'dev' : 'private');
  const [curatorWorktree, setCuratorWorktree] = useState<string>(workspace.curator_worktree ?? '');
  const [saving, setSaving] = useState(false);
  const isNextcloud = String(workspace.sync_mode || '').toLowerCase() === 'nextcloud';

  const visibleExisting = existingKeys.filter((k) => !deleted.includes(k));

  const addRow = () => {
    const k = newKey.trim();
    if (!k) return;
    setAdditions((prev) => [...prev, { key: k, value: newValue }]);
    setNewKey('');
    setNewValue('');
  };

  const removeAddition = (idx: number) => setAdditions((prev) => prev.filter((_, i) => i !== idx));
  const toggleDelete = (k: string) =>
    setDeleted((prev) => (prev.includes(k) ? prev.filter((x) => x !== k) : [...prev, k]));

  const save = async () => {
    setSaving(true);
    try {
      const env: Record<string, string> = {};
      for (const s of additions) {
        const k = s.key.trim();
        if (k) env[k] = s.value;
      }
      const payload: WorkspaceEnvUpdate = { env, env_delete: deleted };
      const privacyChanged = privacy !== (workspace.privacy === 'dev' ? 'dev' : 'private');
      const wtChanged = curatorWorktree.trim() !== (workspace.curator_worktree ?? '');
      if (privacyChanged) payload.privacy = privacy;
      if (wtChanged) payload.curator_worktree = curatorWorktree.trim() || null;
      await api.updateWorkspace(workspace.id, payload);
      onUpdated?.({
        privacy,
        curator_worktree: curatorWorktree.trim() || null,
      });
      toast.success('Workspace privacy & secrets updated');
      onClose();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      toast.error('Failed to save secrets: ' + msg);
    } finally {
      setSaving(false);
    }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-[60] flex items-end sm:items-center justify-center bg-black/60 backdrop-blur-sm sm:p-4"
      role="dialog"
      aria-modal="true"
      aria-label="Secrets and Environment"
      onClick={onClose}
    >
      <div
        className="w-full max-w-lg max-h-[85dvh] overflow-y-auto bg-[#0d1222] border border-white/10 rounded-t-2xl sm:rounded-xl shadow-2xl safe-area-bottom"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between px-4 py-3 border-b border-white/10">
          <div className="flex items-center gap-2 text-white font-semibold">
            <KeyRound size={18} className="text-indigo-400" /> Secrets &amp; Environment
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close secrets dialog"
            className="flex items-center justify-center p-1.5 pointer-coarse:min-h-11 pointer-coarse:min-w-11 text-slate-400 hover:text-white hover:bg-white/10 rounded-lg"
          >
            <X size={18} />
          </button>
        </div>

        <div className="p-4 space-y-4 text-sm">
          {/* Privacy & Alpaca Curator Zero-Secret Auth-Broker */}
          <div className="rounded-xl border border-white/10 bg-black/30 p-3 space-y-2.5" data-testid="ws-privacy-panel">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 font-semibold text-white text-xs">
                {privacy === 'dev' ? (
                  <ShieldCheck size={15} className="text-emerald-400" />
                ) : (
                  <Lock size={15} className="text-amber-400" />
                )}
                <span>Privacy &amp; Alpaca Curator</span>
              </div>
              <span
                className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider ${
                  privacy === 'dev'
                    ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'
                    : 'bg-amber-500/15 text-amber-300 border border-amber-500/30'
                }`}
              >
                {privacy === 'dev' ? 'Dev · Curator Enabled' : 'Private · Local Only'}
              </span>
            </div>
            <div className="grid grid-cols-2 gap-1.5" role="radiogroup" aria-label="Workspace privacy">
              <button
                type="button"
                role="radio"
                aria-checked={privacy === 'private'}
                onClick={() => setPrivacy('private')}
                data-testid="ws-privacy-private"
                className={`min-h-10 rounded-lg border px-2.5 py-1.5 text-left text-xs transition-colors ${
                  privacy === 'private'
                    ? 'border-amber-400/50 bg-amber-500/15 text-amber-100'
                    : 'border-white/10 bg-white/5 text-slate-400 hover:text-white'
                }`}
              >
                <div className="font-semibold">Private (Local)</div>
                <div className="text-[10px] text-slate-400">100% local models only</div>
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={privacy === 'dev'}
                disabled={isNextcloud}
                onClick={() => !isNextcloud && setPrivacy('dev')}
                data-testid="ws-privacy-dev"
                className={`min-h-10 rounded-lg border px-2.5 py-1.5 text-left text-xs transition-colors ${
                  isNextcloud
                    ? 'cursor-not-allowed border-white/5 bg-white/[0.02] text-slate-600'
                    : privacy === 'dev'
                      ? 'border-emerald-400/50 bg-emerald-500/15 text-emerald-100'
                      : 'border-white/10 bg-white/5 text-slate-400 hover:text-white'
                }`}
              >
                <div className="font-semibold">Dev (Allow Curator)</div>
                <div className="text-[10px] text-slate-400">
                  {isNextcloud ? 'Disabled for Nextcloud sync' : 'Zero-secret Auth-Broker'}
                </div>
              </button>
            </div>
            {privacy === 'dev' && !isNextcloud && (
              <div className="space-y-1">
                <label className="block text-[11px] text-slate-400" htmlFor="ws-curator-worktree">
                  Curator worktree folder (optional; defaults to workspace ID)
                </label>
                <input
                  id="ws-curator-worktree"
                  type="text"
                  value={curatorWorktree}
                  onChange={(e) => setCuratorWorktree(e.target.value)}
                  placeholder={workspace.id}
                  className="w-full rounded-lg border border-white/10 bg-black/50 px-2.5 py-1.5 font-mono text-xs text-white placeholder-slate-600 outline-none focus:border-emerald-500"
                />
              </div>
            )}
            <p className="text-[11px] text-slate-400 leading-snug">
              Zero-Secret Auth-Broker: even in <strong className="text-slate-200">Dev</strong> mode,
              Curator never sees your <code className="text-slate-300">.env</code> or secrets below — tests
              and feature-branch pushes run server-side with automatic secret scrubbing.
            </p>
          </div>

          <p className="text-slate-400 text-xs">
            Per-workspace environment variables and secrets. These are encrypted at rest and
            injected into every command run in this workspace&apos;s sandbox, overriding the
            defaults from your connected integrations (GitHub, GitLab, Nextcloud, Home Assistant,
            ...).
          </p>

          {visibleExisting.length > 0 && (
            <div>
              <div className="text-slate-300 mb-1">Existing secrets</div>
              <div className="space-y-1">
                {visibleExisting.map((k) => (
                  <div key={k} className="flex items-center justify-between bg-white/5 rounded px-2 py-1.5">
                    <span className="font-mono text-slate-200 truncate">{k}</span>
                    <button
                      type="button"
                      onClick={() => toggleDelete(k)}
                      aria-label={`Delete ${k}`}
                      className="flex items-center justify-center text-slate-400 hover:text-red-400 p-1 pointer-coarse:min-h-11 pointer-coarse:min-w-11 rounded"
                      title="Delete on save"
                    >
                      <Trash2 size={15} />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {deleted.length > 0 && (
            <div className="text-xs text-amber-400">
              {deleted.length} existing secret(s) will be removed on save.
            </div>
          )}

          <div>
            <div className="text-slate-300 mb-1">Add a secret</div>
            <div className="flex flex-col sm:flex-row sm:items-center gap-2">
              <input
                value={newKey}
                onChange={(e) => setNewKey(e.target.value)}
                aria-label="Secret key"
                placeholder="KEY"
                className="flex-1 min-w-0 bg-white/5 border border-white/10 rounded px-2 py-1.5 font-mono text-slate-200 outline-none focus:border-indigo-400"
              />
              <div className="flex-1 min-w-0 relative">
                <input
                  type={reveal['new'] ? 'text' : 'password'} // password-toggle: its own eye button below
                  value={newValue}
                  onChange={(e) => setNewValue(e.target.value)}
                  aria-label="Secret value"
                  placeholder="value"
                  className="w-full bg-white/5 border border-white/10 rounded px-2 py-1.5 pr-9 font-mono text-slate-200 outline-none focus:border-indigo-400"
                />
                <button
                  type="button"
                  aria-label={reveal['new'] ? 'Hide secret value' : 'Show secret value'}
                  aria-pressed={Boolean(reveal['new'])}
                  onClick={() => setReveal((p) => ({ ...p, new: !p.new }))}
                  className="absolute right-1 top-1/2 -translate-y-1/2 flex items-center justify-center h-8 w-8 pointer-coarse:h-10 pointer-coarse:w-10 text-slate-400 hover:text-white rounded"
                >
                  {reveal['new'] ? <EyeOff size={14} /> : <Eye size={14} />}
                </button>
              </div>
              <button
                type="button"
                onClick={addRow}
                aria-label="Add secret"
                className="flex items-center justify-center p-1.5 pointer-coarse:min-h-11 pointer-coarse:min-w-11 text-slate-400 hover:text-white hover:bg-white/10 rounded border border-white/10 sm:border-transparent"
                title="Add"
              >
                <Plus size={16} />
              </button>
            </div>
          </div>

          {additions.length > 0 && (
            <div className="space-y-1">
              <div className="text-slate-300">Pending additions</div>
              {additions.map((s, i) => (
                <div key={i} className="flex items-center justify-between bg-white/5 rounded px-2 py-1.5">
                  <span className="font-mono text-slate-200">{s.key}</span>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setReveal((p) => ({ ...p, [`a${i}`]: !p[`a${i}`] }))}
                      className="text-slate-400 hover:text-white"
                    >
                      {reveal[`a${i}`] ? <EyeOff size={14} /> : <Eye size={14} />}
                    </button>
                    <span className="font-mono text-slate-500 text-xs">
                      {reveal[`a${i}`] ? s.value : '********'}
                    </span>
                    <button onClick={() => removeAddition(i)} className="text-slate-400 hover:text-red-400 p-1">
                      <Trash2 size={15} />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="flex items-center justify-end gap-2 px-4 py-3 border-t border-white/10">
          <button onClick={onClose} className="px-3 py-1.5 rounded text-slate-300 hover:bg-white/10">
            Cancel
          </button>
          <button
            onClick={save}
            disabled={saving}
            className="px-3 py-1.5 rounded bg-indigo-500 hover:bg-indigo-400 text-white flex items-center gap-1.5 disabled:opacity-50"
          >
            {saving ? <Loader2 size={15} className="animate-spin" /> : <Save size={15} />} Save
          </button>
        </div>
      </div>
    </div>
  );
}
