import { useEffect, useState } from 'react';
import { useParams, Link } from 'react-router-dom';
import { ChevronLeft, X } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { api, type Workspace } from '../services/api';
import { errorText } from '../lib/errorText';
import WorkspaceReviewView from '../components/workspace/review/WorkspaceReviewView';

export default function WorkspaceReview() {
  const { user } = useAuth();
  const { jobId = '' } = useParams<{ jobId: string }>();
  const [workspace, setWorkspace] = useState<Workspace | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function loadWorkspace() {
      if (!jobId) {
        if (!cancelled) {
          setError('No review was asked for.');
          setLoading(false);
        }
        return;
      }
      try {
        const workspaces = await api.getWorkspaces();
        let foundWorkspace: Workspace | null = null;
        for (const ws of workspaces) {
          if (ws.privacy !== 'dev') continue;
          if (ws.nextcloud_synced === true || String(ws.sync_mode || '').toLowerCase() === 'nextcloud') continue;
          try {
            const links = await api.listCuratorWorkspaceLinks(ws.id);
            if (links.links.some((l) => l.job_id === jobId)) {
              foundWorkspace = ws;
              break;
            }
          } catch {
            // ignore this workspace
          }
        }
        if (!cancelled) {
          if (!foundWorkspace) setError('No workspace found for this review.');
          else setWorkspace(foundWorkspace);
        }
      } catch (err) {
        if (!cancelled) setError(errorText(err, 'Could not load this review.'));
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    void loadWorkspace();
    return () => { cancelled = true; };
  }, [jobId]);

  const isAdmin = user?.is_admin ?? false;

  if (loading) {
    return (
      <div className="h-full flex items-center justify-center bg-slate-950" aria-busy="true" aria-label="Loading review">
        <div className="w-full max-w-5xl px-6 space-y-4 animate-pulse">
          <div className="h-4 w-40 rounded bg-white/10" />
          <div className="h-10 w-2/3 rounded bg-white/10" />
          <div className="grid gap-3 sm:grid-cols-3">
            <div className="h-24 rounded-xl bg-white/5" />
            <div className="h-24 rounded-xl bg-white/5" />
            <div className="h-24 rounded-xl bg-white/5" />
          </div>
          <div className="h-64 rounded-xl bg-white/5" />
        </div>
      </div>
    );
  }

  if (error || !workspace) {
    return (
      <div className="h-full flex items-center justify-center bg-slate-950 p-6">
        <div className="max-w-md w-full text-center rounded-2xl border border-white/10 bg-white/[0.03] p-8">
          <X size={36} className="mx-auto text-rose-300 mb-3" />
          <h1 className="text-xl font-semibold text-white">Cannot open this review</h1>
          <p className="text-sm text-slate-400 mt-2">{error || 'Something went wrong.'}</p>
          <Link to="/workspaces" className="mt-5 inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-white/10 border border-white/15 text-white font-semibold hover:bg-white/15 pointer-coarse:min-h-11">
            <ChevronLeft size={15} /> Back to workspaces
          </Link>
        </div>
      </div>
    );
  }

  const readOnlyReason = !isAdmin
    ? 'You can read this review, but only an admin can approve, send back, disapprove, or change the code.'
    : null;

  return (
    <div className="h-full flex flex-col bg-slate-950 overflow-hidden">
      <div className="shrink-0 flex items-center gap-3 px-4 py-2 border-b border-white/10 bg-black/30" data-testid="review-page-header">
        <Link
          to="/workspaces"
          className="inline-flex items-center gap-1.5 px-2.5 py-2 rounded-lg text-sm text-slate-300 hover:text-white hover:bg-white/10 pointer-coarse:min-h-11"
          aria-label="Back to workspaces"
        >
          <ChevronLeft size={16} />
          <span className="hidden sm:inline">Workspaces</span>
        </Link>
        <span className="text-xs text-slate-500 truncate">{workspace.display_name || workspace.id}</span>
      </div>
      <WorkspaceReviewView
        workspaceId={workspace.id}
        jobId={jobId}
        isAdmin={isAdmin}
        readOnlyReason={readOnlyReason}
      />
    </div>
  );
}
