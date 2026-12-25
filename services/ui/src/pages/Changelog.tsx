import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useInfiniteQuery } from '@tanstack/react-query';
import { ChevronDown, Loader2, Rocket, Sparkles, TriangleAlert } from 'lucide-react';
import { api } from '../services/api';
import { errorText } from '../lib/errorText';
import { FOCUS_PARAM } from '../lib/noticeLink';
import PageHeader from '../components/ui/PageHeader';
import { CardSkeletons, ErrorRetry } from '../components/ui/StateViews';
import type { ChangelogChange, ChangelogDeploy } from '../types/api';

/** What a service is to the family, rather than what it is called on the server. */
const AREAS: Record<string, string> = {
  '*': 'Everywhere',
  ui: 'App',
  gateway: 'Jarvis',
  homehub: 'Smart home',
  execution: 'Assistant',
  identity: 'Accounts',
  telemetry: 'Notifications',
  geo: 'Map',
  control_plane: 'Devices',
  rag: 'Knowledge',
};

function area(service: string): string {
  const name = AREAS[service] ?? service.replace(/[_-]/g, ' ');
  return name.charAt(0).toUpperCase() + name.slice(1);
}

function when(value: string): string {
  return new Date(value).toLocaleString([], { weekday: 'long', month: 'long', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

function Areas({ services }: { services: string[] }) {
  return (
    <span className="flex flex-wrap gap-1.5">
      {[...new Set(services.map(area))].map((name) => (
        <span key={name} className="rounded-full border border-white/10 bg-white/5 px-2 py-0.5 text-[11px] text-slate-300">{name}</span>
      ))}
    </span>
  );
}

function Change({ change, startOpen }: { change: ChangelogChange; startOpen: boolean }) {
  const [open, setOpen] = useState(startOpen);
  const more = change.details.length > 0;
  const head = (
    <>
      <span className="min-w-0 flex-1 space-y-1.5">
        <span className="block break-words text-sm font-medium leading-snug text-slate-100">{change.title}</span>
        <Areas services={change.services} />
      </span>
      {more && <ChevronDown size={16} aria-hidden className={`mt-1 shrink-0 text-slate-400 transition-transform ${open ? 'rotate-180' : ''}`} />}
    </>
  );
  return (
    <li className="border-t border-white/5 first:border-t-0">
      {more ? (
        <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="flex min-h-11 w-full items-start gap-3 py-3 text-left">
          {head}
        </button>
      ) : <div className="flex min-h-11 items-start gap-3 py-3">{head}</div>}
      {more && open && (
        <div className="space-y-2 pb-4 text-sm leading-relaxed text-slate-300" data-testid="change-details">
          {change.details.map((text) => <p key={text} className="break-words">{text}</p>)}
          {change.pr !== null && <p className="text-xs text-slate-400">Change {change.pr}, version {change.sha}</p>}
        </div>
      )}
    </li>
  );
}

/** A day with more changes than this shows the rest on request. */
const SHOWN = 6;

function Deploy({ deploy, focused }: { deploy: ChangelogDeploy; focused: boolean }) {
  const failed = deploy.outcome !== 'ok';
  const [all, setAll] = useState(false);
  const shown = all ? deploy.changes : deploy.changes.slice(0, SHOWN);
  return (
    <article data-focus-id={deploy.id} data-testid="changelog-deploy" className="glass-panel rounded-2xl border border-white/10 p-4 sm:p-5">
      <h2 className="flex items-start gap-2 text-sm font-bold text-white">
        {failed
          ? <TriangleAlert size={16} aria-hidden className="mt-0.5 shrink-0 text-amber-300" />
          : <Rocket size={16} aria-hidden className="mt-0.5 shrink-0 text-purple-300" />}
        <span className="min-w-0">
          {failed && <span className="block text-amber-300">{deploy.outcome === 'failed' ? 'Deploy failed' : 'Deploy stopped'}</span>}
          <time dateTime={deploy.at}>{when(deploy.at)}</time>
        </span>
      </h2>
      {deploy.changes.length > 0 ? (
        <>
          <ul className="mt-2">
            {shown.map((change) => <Change key={change.sha + change.title} change={change} startOpen={focused} />)}
          </ul>
          {shown.length < deploy.changes.length && (
            <button type="button" onClick={() => setAll(true)} className="min-h-11 text-sm font-semibold text-purple-300">
              Show all {deploy.changes.length} changes
            </button>
          )}
        </>
      ) : (
        <div className="mt-2 space-y-2 text-sm leading-relaxed text-slate-300">
          <p className="break-words">{deploy.reason || 'Restarted on the version it already had; nothing new.'}</p>
          <Areas services={deploy.services} />
        </div>
      )}
    </article>
  );
}

/** What each deploy and update changed, newest first. A deploy's notice opens it here. */
export default function Changelog() {
  const [params] = useSearchParams();
  // The focus is dropped from the address once shown, so it is read only once.
  const [focus] = useState(() => params.get(FOCUS_PARAM));
  const query = useInfiniteQuery({
    queryKey: ['changelog'],
    queryFn: ({ pageParam }) => api.getChangelog(pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => (page.more ? page.deploys.at(-1)?.id : undefined),
  });
  const deploys = query.data?.pages.flatMap((page) => page.deploys) ?? [];

  return (
    <div className="mx-auto w-full min-w-0 max-w-3xl space-y-3 pb-12 sm:space-y-4" data-testid="changelog-page">
      <PageHeader icon={Sparkles} title="What's new" subtitle="Every update to Jarvis and what it changed. Tap one for the details." />
      {query.isLoading && <CardSkeletons count={3} label="Loading the updates" className="space-y-3" height="h-24" />}
      {query.isError && !query.data && (
        <ErrorRetry title="The updates could not be loaded" detail={errorText(query.error)} onRetry={() => void query.refetch()} />
      )}
      {query.isSuccess && deploys.length === 0 && (
        <p className="glass-panel rounded-2xl border border-white/10 p-5 text-sm text-slate-300">Nothing here yet. The next update adds the first entry.</p>
      )}
      {deploys.map((deploy) => <Deploy key={deploy.id} deploy={deploy} focused={deploy.id === focus} />)}
      {query.hasNextPage && (
        <button
          type="button"
          disabled={query.isFetchingNextPage}
          onClick={() => void query.fetchNextPage()}
          className="glass-button mx-auto flex min-h-11 items-center gap-2 px-5 text-sm font-semibold disabled:opacity-50"
        >
          {query.isFetchingNextPage && <Loader2 size={16} className="animate-spin" aria-hidden />} Show older updates
        </button>
      )}
    </div>
  );
}
