import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Heart, Images, Loader2, Lock, Star, Trophy } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { api } from '../services/api';
import type { StarGrant } from '../types/api';
import { mayUsePrivateChat } from '../components/chat/privateChatModel';
import type { PrivateChatInfo } from '../components/chat/privateChatModel';
import { LockScreen } from '../components/chat/PrivateChatThread';
import PrivateGallery from '../components/chat/PrivateGallery';
import FamilyPhotos from '../components/memories/FamilyPhotos';
import { useTalkLongPoll, type LongPollWait } from '../components/chat/useTalkLongPoll';
import { detailList, isHiddenUpdate, sortMessages, type TalkMessage } from '../components/chat/chatModel';
import { chatLeft, chatShown, vaultFor } from '../lib/privateChatSession';

const EMPTY_MESSAGES: TalkMessage[] = [];
const waitPrivate: LongPollWait = (token, lastId, wait, signal) =>
  api.waitPrivateMessages(token, lastId, wait, signal);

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
 * signed-in person's own. Awards come from the stars ledger (who gave stars, why, and when). Shared
 * memories are photos from the private chat gallery share flow (E2E encrypted;
 * opened with the same vault as Beloved/private chat).
 */
export default function Memories() {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const [galleryOpen, setGalleryOpen] = useState(false);

  const awardsQuery = useQuery({
    queryKey: ['geo-awards', 'me'],
    queryFn: () => api.getAwards(),
    staleTime: 60_000,
  });

  const eligible = mayUsePrivateChat(user);
  const status = useQuery({
    queryKey: ['private-chat', 'status'],
    queryFn: () => api.getPrivateChatStatus(),
    enabled: eligible,
    staleTime: 30_000,
  });

  const memoryChat: PrivateChatInfo | null = useMemo(() => {
    const chats = status.data?.chats ?? [];
    return (chats.find((c) => c.beloved === true) as PrivateChatInfo | undefined)
      ?? (chats[0] as PrivateChatInfo | undefined)
      ?? null;
  }, [status.data]);

  const token = memoryChat?.token ?? '';
  const vault = useMemo(() => (token ? vaultFor(token) : null), [token]);
  const subscribe = useCallback((fn: () => void) => (vault ? vault.subscribe(fn) : () => undefined), [vault]);
  const unlocked = useSyncExternalStore(subscribe, () => vault?.unlocked ?? false);
  const autoPrompted = useRef(false);

  useEffect(() => {
    if (!token) return;
    chatShown(token);
    const onVisibility = () => {
      if (document.visibilityState === 'hidden') chatLeft(token);
      else chatShown(token);
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      document.removeEventListener('visibilitychange', onVisibility);
      chatLeft(token);
    };
  }, [token]);

  const myActorIds = useMemo(
    () => new Set([user?.nextcloud_user, user?.username].filter((v): v is string => Boolean(v)).map((v) => v.toLowerCase())),
    [user?.nextcloud_user, user?.username],
  );

  const limit = 200;
  const messagesQuery = useQuery<{ detail?: unknown }, Error, TalkMessage[]>({
    queryKey: ['talk-messages', token, limit],
    queryFn: async () => {
      const response = (await api.getPrivateMessages(token, limit)) as { status?: string; message?: string; detail?: unknown };
      if (response.status === 'FAILURE') {
        throw new Error(response.message || 'Could not load messages');
      }
      return response;
    },
    enabled: Boolean(token) && unlocked && galleryOpen,
    refetchInterval: 15000,
    select: (response) => sortMessages(detailList<TalkMessage>(response, 'messages').filter((m) => !isHiddenUpdate(m))),
  });
  const messages = messagesQuery.data ?? EMPTY_MESSAGES;
  const newestId = messages.reduce((max, m) => Math.max(max, Number(m.id) || 0), 0);
  useTalkLongPoll(
    unlocked && galleryOpen ? token : '',
    newestId,
    () => void queryClient.invalidateQueries({ queryKey: ['talk-messages', token] }),
    undefined,
    waitPrivate,
  );

  const awards = awardsQuery.data?.awards ?? [];
  const starsTotal = typeof awardsQuery.data?.stars === 'number' ? awardsQuery.data.stars : null;

  return (
    <div className="mx-auto flex w-full min-w-0 max-w-5xl flex-col gap-4 px-1 pb-28 sm:px-0" data-testid="memories-page">
      <div className="flex items-center gap-3 px-1">
        <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-rose-500/15 text-rose-300">
          <Heart size={22} aria-hidden />
        </div>
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-white">Memories &amp; awards</h1>
          <p className="text-sm text-slate-400">The family's photos, awards from the stars ledger, and photos you shared together.</p>
        </div>
      </div>

      <FamilyPhotos />

      <div className="grid gap-4 lg:grid-cols-2">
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

        <section className="glass-panel min-w-0 p-4 sm:p-5" aria-labelledby="shared-memories-heading" data-testid="shared-memories">
          <div className="mb-3 flex items-center gap-2">
            <Images size={18} className="text-rose-300" aria-hidden />
            <h2 id="shared-memories-heading" className="text-base font-semibold text-white">Shared memories</h2>
          </div>
          <p className="mb-4 text-xs text-slate-400">
            Photos from the gallery share flow. Shared memories stay private and are unlocked with your private chat.
          </p>

          {!eligible && (
            <p className="rounded-xl border border-white/10 bg-slate-950/40 p-4 text-sm text-slate-300">
              Shared memories are available for family accounts with a private chat.
            </p>
          )}

          {eligible && status.isLoading && (
            <div className="flex items-center gap-2 py-6 text-sm text-slate-400" role="status">
              <Loader2 size={16} className="animate-spin" aria-hidden /> Loading memories...
            </div>
          )}

          {eligible && !status.isLoading && !memoryChat && (
            <p className="rounded-xl border border-white/10 bg-slate-950/40 p-4 text-sm text-slate-300">
              No shared gallery yet. Photos you share to the gallery in a private chat will appear here as memories.
            </p>
          )}

          {eligible && memoryChat && vault && !unlocked && (
            <div className="rounded-xl border border-white/10 bg-slate-950/40 p-2">
              <p className="mb-2 flex items-center gap-2 px-2 pt-2 text-sm text-slate-200">
                <Lock size={15} className="text-rose-300" aria-hidden /> Unlock to see your shared memories.
              </p>
              <LockScreen
                token={memoryChat.token}
                info={memoryChat}
                vault={vault}
                partner={memoryChat.partner_name}
                autoPromptedRef={autoPrompted}
              />
            </div>
          )}

          {eligible && memoryChat && vault && unlocked && (
            <div className="space-y-3">
              <div className="rounded-xl border border-rose-400/15 bg-rose-500/5 p-4">
                <p className="text-sm font-medium text-slate-100">Your shared gallery is ready</p>
                <p className="mt-1 text-xs text-slate-400">
                  Open the gallery to browse photos and videos you shared together.
                </p>
                <button
                  type="button"
                  onClick={() => setGalleryOpen(true)}
                  data-testid="open-memories-gallery"
                  className="mt-3 inline-flex min-h-11 items-center gap-2 rounded-xl bg-rose-600 px-4 text-sm font-semibold text-white hover:bg-rose-500"
                >
                  <Images size={16} aria-hidden /> Open memories
                </button>
              </div>
            </div>
          )}
        </section>
      </div>

      {galleryOpen && memoryChat && vault && unlocked && (
        <PrivateGallery
          token={memoryChat.token}
          vault={vault}
          messages={messages}
          myActorIds={myActorIds}
          onClose={() => setGalleryOpen(false)}
          onChanged={() => {
            void queryClient.invalidateQueries({ queryKey: ['talk-messages', memoryChat.token] });
            void queryClient.invalidateQueries({ queryKey: ['private-gallery', memoryChat.token] });
            void queryClient.invalidateQueries({ queryKey: ['private-gallery-entries', memoryChat.token] });
          }}
          onDelete={async (messageId, blobs) => {
            await api.deletePrivateMessage(memoryChat.token, messageId);
            if (blobs?.length) {
              await Promise.all(blobs.map((id) => api.deletePrivateBlob(memoryChat.token, id).catch(() => undefined)));
            }
            void queryClient.invalidateQueries({ queryKey: ['talk-messages', memoryChat.token] });
          }}
          belovedAllowed={Boolean(memoryChat.beloved)}
        />
      )}
    </div>
  );
}
