import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { api, type Workspace } from '../services/api';
import WorkspaceCuratorPanel from '../components/workspace/WorkspaceCuratorPanel';
import { errorText } from '../lib/errorText';
import { Loader2, X, ChevronLeft } from 'lucide-react';
import { Link } from 'react-router-dom';

export default function WorkspaceReview() {
  const { user } = useAuth();
  const { jobId } = useParams<{ jobId: string }>();
  const [workspace, setWorkspace] = useState<Workspace | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function loadWorkspace() {
      if (!jobId) {
        if (!cancelled) {
          setError('No job ID provided');
          setLoading(false);
        }
        return;
      }

      try {
        // First, find which workspace this job is linked to
        const workspaces = await api.getWorkspaces();
        let foundWorkspace: Workspace | null = null;

        for (const ws of workspaces) {
          if (ws.privacy !== 'dev') continue;
          if (ws.nextcloud_synced === true || String(ws.sync_mode || '').toLowerCase() === 'nextcloud') continue;

          try {
            const links = await api.listCuratorWorkspaceLinks(ws.id);
            if (links.links.some(l => l.job_id === jobId)) {
              foundWorkspace = ws;
              break;
            }
          } catch {
            // ignore errors for this workspace
          }
        }

        if (!cancelled) {
          if (!foundWorkspace) {
            setError('No workspace found linked to this Curator job');
          } else {
            setWorkspace(foundWorkspace);
          }
        }
      } catch (err) {
        if (!cancelled) {
          setError(errorText(err, 'Could not load workspace'));
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }

    loadWorkspace();

    return () => {
      cancelled = true;
    };
  }, [jobId]);

  const isAdmin = user?.is_admin ?? false;

  if (loading) {
    return (
      <div className="flex h-dvh items-center justify-center bg-slate-950">
        <div className="flex flex-col items-center gap-4">
          <Loader2 size={32} className="animate-spin text-indigo-500" />
          <div className="text-slate-400">Loading review...</div>
        </div>
      </div>
    );
  }

  if (error || !workspace) {
    return (
      <div className="flex h-dvh items-center justify-center bg-slate-950">
        <div className="text-center p-8">
          <X size={48} className="mx-auto text-red-500/50 mb-4" />
          <h2 className="text-xl font-bold text-white mb-2">Cannot open review</h2>
          <p className="text-slate-400 mb-6">{error || 'Unknown error'}</p>
          <Link to="/workspaces" className="inline-flex items-center gap-2 px-4 py-2 bg-indigo-600/20 border border-indigo-500/30 text-indigo-300 rounded-xl hover:bg-indigo-600/30">
            <ChevronLeft size={16} /> Back to Workspaces
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="h-dvh flex flex-col bg-slate-950">
      {/* Full-screen header */}
      <div className="flex items-center justify-between p-4 border-b border-white/10 bg-black/30">
        <div className="flex items-center gap-3">
          <Link
            to="/workspaces"
            className="p-2 rounded-lg hover:bg-white/10 text-slate-400 hover:text-slate-200"
            aria-label="Back to workspaces"
          >
            <ChevronLeft size={20} />
          </Link>
          <div>
            <h1 className="text-lg font-bold text-white">Code Review</h1>
            <p className="text-xs text-slate-500">Job: <span className="font-mono text-slate-300">{jobId}</span></p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-xs text-slate-500">{workspace.display_name || workspace.id}</span>
        </div>
      </div>

      {/* Review panel - full screen */}
      <div className="flex-1 overflow-hidden">
        <WorkspaceCuratorPanel
          workspace={workspace}
          isAdmin={isAdmin}
          initialTab="review"
        />
      </div>
    </div>
  );
}