import { useQuery } from '@tanstack/react-query';
import { Heart, Loader2, Star, Trophy } from 'lucide-react';
import { api } from '../services/api';
import type { StarGrant } from '../types/api';
import { useSearchParams } from 'react-router-dom';
import AlbumPage from '../components/memories/AlbumPage';
import Albums from '../components/memories/Albums';
import FamilyPhotos from '../components/memories/FamilyPhotos';
import MemoryStories from '../components/memories/MemoryStories';
import PictureFrames from '../components/memories/PictureFrames';

function formatWhen(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return '';
  const date = new Date(seconds * 1000);
  return date.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}

function reasonLabel(reason: string): string {
  const labels: Record<string, string> = {
    bonus: 'Bonus',
    achievement: 'Achievement',
    game: 'Game',
    chore: 'Chore',
    manual: 'Award',
    allowance: 'Allowance',
  };
  return labels[reason] || reason;
}

function AwardCard({ award }: { award: StarGrant }) {
  const positive = award.stars >= 0;
  return (
    <li className="flex items-start gap-3 rounded-xl border border-white/10 bg-slate-900/60 p-3" data-testid="award-item">
      <div className={`mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-full ${positive ? 'bg-amber-500/15 text-amber-300' : 'bg-slate-700/60 text-slate-300'}`}>
        {positive ? <Star size={16} className="fill-current" aria-hidden /> : <Star size={16} aria-hidden />}
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline justify-between gap-2">
          <p className="text-sm font-medium text-slate-100">
            {positive ? `+${award.stars}` : award.stars} star{Math.abs(award.stars) === 1 ? '' : 's'}
            <span className="ml-2 text-xs font-normal text-slate-400">{reasonLabel(award.reason)}</span>
          </p>
          <span className="shrink-0 text-[11px] text-slate-500">{formatWhen(award.at)}</span>
        </div>
        {award.note ? <p className="mt-0.5 text-xs text-slate-300">{award.note}</p> : null}
        <p className="mt-0.5 text-[11px] text-slate-500">From {award.granted_by || 'family'}</p>
      </div>
    </li>
  );
}

/**
 * Family memories & awards.
 *
 * Family photos come from the household's shared Nextcloud account and the
 * signed-in person's own. Awards come from the stars ledger (who gave stars, why, and when).
 *
 * Nothing of Beloved or the private chat belongs here: the couple's pictures and memories
 * live in Beloved only. The two may share components, never data.
 */
export default function Memories() {
  const [address] = useSearchParams();
  const album = Number(address.get('album')) || 0;
  const awardsQuery = useQuery({
    queryKey: ['geo-awards', 'me'],
    queryFn: () => api.getAwards(),
    staleTime: 60_000,
  });

  const awards = awardsQuery.data?.awards ?? [];
  const starsTotal = typeof awardsQuery.data?.stars === 'number' ? awardsQuery.data.stars : null;

  if (album) return <div className="mx-auto w-full min-w-0 max-w-5xl px-1 pb-28 sm:px-0" data-testid="memories-page"><AlbumPage key={album} id={album} /></div>;
  return (
    <div className="mx-auto flex w-full min-w-0 max-w-5xl flex-col gap-4 px-1 pb-28 sm:px-0" data-testid="memories-page">
      <div className="flex items-center gap-3 px-1">
        <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-rose-500/15 text-rose-300">
          <Heart size={22} aria-hidden />
        </div>
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-white">Memories &amp; awards</h1>
          <p className="text-sm text-slate-400">The family's photos, and awards from the stars ledger.</p>
        </div>
      </div>

      <MemoryStories />
      <Albums />
      <FamilyPhotos />
      <PictureFrames />

      <section className="glass-panel min-w-0 p-4 sm:p-5" aria-labelledby="family-awards-heading" data-testid="family-awards">
        <div className="mb-3 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <Trophy size={18} className="text-amber-300" aria-hidden />
            <h2 id="family-awards-heading" className="text-base font-semibold text-white">Family awards</h2>
          </div>
          {starsTotal !== null && (
            <span className="rounded-full border border-amber-400/20 bg-amber-500/10 px-2.5 py-1 text-xs font-medium text-amber-200" data-testid="awards-stars-total">
              {starsTotal} star{starsTotal === 1 ? '' : 's'}
            </span>
          )}
        </div>
        <p className="mb-3 text-xs text-slate-400">Awards from the stars ledger - every star given, and why.</p>

        {awardsQuery.isLoading && (
          <div className="flex items-center gap-2 py-6 text-sm text-slate-400" role="status">
            <Loader2 size={16} className="animate-spin" aria-hidden /> Loading awards...
          </div>
        )}
        {awardsQuery.isError && (
          <p className="rounded-xl border border-rose-400/20 bg-rose-500/10 p-3 text-sm text-rose-100" role="alert">
            Awards are unavailable right now.
          </p>
        )}
        {!awardsQuery.isLoading && !awardsQuery.isError && awards.length === 0 && (
          <div className="rounded-xl border border-white/10 bg-slate-950/40 p-4 text-sm text-slate-300">
            <p className="font-medium text-slate-100">No awards yet</p>
            <p className="mt-1 text-xs text-slate-400">Stars given to this person will show up here as family awards.</p>
          </div>
        )}
        {awards.length > 0 && (
          <ul className="space-y-2" data-testid="awards-list">
            {awards.map((award, index) => (
              <AwardCard key={`${award.at}-${award.reason}-${index}`} award={award} />
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
