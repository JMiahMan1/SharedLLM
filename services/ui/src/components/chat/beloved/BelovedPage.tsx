import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeft, BookHeart, Cake, CalendarHeart, Heart, HeartHandshake, Image, Loader2, MessageCircle, Moon, NotebookPen, Phone, Plus, Settings2, Smartphone, Sparkles, Trash2, Video, X } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../../services/api';
import { IMAGE_TYPES, isSealedMessage, type PrivateVault } from '../../../lib/privateChatCrypto';
import { pickerDone, pickerOpening } from '../../../lib/privateChatSession';
import {
  buildGallery,
  galleryMembership,
  inGallery,
  shownPicture,
  type Opened,
  type OpenedEntry,
} from '../privateGalleryModel';
import { currentEdits, withEdits } from '../privateGalleryEdits';
import {
  applyServerBelovedUiState,
  getBelovedTabSpot,
  hasOpenVideoSession,
  resumeVideoSession,
  setBelovedTabSpot,
} from '../../../lib/belovedVideoSession';
import { countdownLabel, dayLabel, dayNumber, durationLabel, elapsed, grouped, localToday, parseDay, upcomingMilestones } from '../../../lib/beloved/dates';
import { dailyContent } from '../../../lib/beloved/content';
import { specialDays } from '../../../lib/beloved/days';
import { isIncomplete, keptChildren, rowFor, unlistedChildren, type ChildRow } from '../../../lib/beloved/children';
import { MAX_CHILDREN } from '../../../lib/beloved/records';
import { planReminders, reminderDetails, setReminderDetails } from '../../../lib/beloved/reminders';
import { nudgeAfter, planPrivateReminders, setNudgeAfter } from '../../../lib/beloved/justus';
import type { ProfileRecord } from '../../../lib/beloved/records';
import { syncReminders, type ReminderState } from '../../../plugins/belovedReminders';
import UserAvatar from '../../UserAvatar';
import { MAX_ATTACHMENT_BYTES } from '../chatModel';
import { errorText } from '../privateChatModel';
import { noSave, usePrivatePicture } from '../usePrivatePicture';
import { Lily, Pomegranate } from './BelovedArt';
import { BelovedStudyBooks } from './BelovedStudyBooks';
import { DatesSection, DaysSection, NotesSection, SupportSection, TodaySection } from './BelovedSections';
import { JustUsSection } from './JustUsSection';
import { Card, Field } from './BelovedUi';
import { FaceProfiles } from './FaceProfiles';
import { useBeloved, useVerse, type BelovedData } from './useBeloved';
import './beloved.css';
import { dailyTip, type BelovedTipTarget } from '../../../lib/beloved/tips';
import type { BelovedPrefs } from '../../../lib/beloved/activity';
import { HeartBackButton, TipCard, TodayStrip } from './BelovedHighlights';
import { BelovedConfirmStrip } from './BelovedConfirm';
import { useBelovedConfirm } from './useBelovedConfirm';

export type Tab = 'home' | 'chat' | 'days' | 'today' | 'notes' | 'dates' | 'justus' | 'support';

const BASE_TABS: ReadonlyArray<{ id: Tab; label: string; icon: typeof Heart }> = [
  { id: 'home', label: 'Us', icon: Heart },
  { id: 'chat', label: 'Chat', icon: MessageCircle },
  { id: 'days', label: 'Days', icon: CalendarHeart },
  { id: 'today', label: 'Today', icon: BookHeart },
  { id: 'notes', label: 'Notes', icon: NotebookPen },
  { id: 'dates', label: 'Dates', icon: HeartHandshake },
  { id: 'justus', label: 'Just us', icon: Moon },
];

/**
 * Beloved: the couple's page inside the private chat ("I am my beloved's, and
 * my beloved is mine", Song of Solomon 6:3). Shown only while the chat is
 * unlocked (it lives inside the unlocked chat, so a lock takes it away), and
 * only to the two spouses. Everything personal on it is sealed on this phone
 * with the chat's key before it is sent; see docs/BELOVED.md.
 */
export default function BelovedPage({
  token,
  vault,
  onClose,
  onAddToHome,
  onCall,
  initialTab,
  initialTabSeq,
  renderChat,
}: {
  token: string;
  vault: PrivateVault;
  onClose: () => void;
  /** Only in the Android app: a home-screen icon with your spouse's picture that opens straight here. */
  onAddToHome?: () => void;
  /** Start an end-to-end-verified audio or video call with your spouse. */
  onCall?: (video: boolean) => void;
  /** The section a notice or an address asked for (a love note opens Notes). */
  initialTab?: Tab | null;
  /**
   * Increases with every ask. Two notes notifications name the same section,
   * so the section alone cannot tell the second one apart from the first: a
   * person who read the notes, went back to Us, and got another note must be
   * walked to Notes again, and only this tells us it is a new ask.
   */
  initialTabSeq?: number;
  /** When provided, the Chat tab renders this (the couple's encrypted chat). */
  renderChat?: () => ReactNode;
}) {
  const data = useBeloved(token, vault);
  const { confirm, show: showConfirm } = useBelovedConfirm();
  const [tab, setTab] = useState<Tab>(() => {
    if (initialTab) return initialTab;
    if (hasOpenVideoSession(token)) return 'chat';
    return (getBelovedTabSpot(token) as Tab | null) ?? 'home';
  });
  const uiStateQuery = useQuery({
    queryKey: ['beloved-ui-state', token],
    queryFn: async () => {
      const fetchState = (api as unknown as { getBelovedUiState?: typeof api.getBelovedUiState }).getBelovedUiState;
      return typeof fetchState === 'function' ? fetchState.call(api, token) : null;
    },
    staleTime: 0,
    retry: false,
  });
  const serverPlaceReady = uiStateQuery.isFetched;
  useEffect(() => {
    if (!serverPlaceReady) return;
    setBelovedTabSpot(token, tab);
  }, [token, tab, serverPlaceReady]);
  useEffect(() => {
    const state = uiStateQuery.data;
    if (!state) return;
    applyServerBelovedUiState(token, state);
    resumeVideoSession(token);
    if (!initialTab) {
      const spot = getBelovedTabSpot(token) as Tab | null;
      const nextTab = spot ?? (hasOpenVideoSession(token) || state.gallery_open || state.active_job ? 'chat' : null);
      if (nextTab) queueMicrotask(() => setTab(nextTab));
    }
  }, [uiStateQuery.data, token, initialTab]);
  const [daysSubView, setDaysSubView] = useState<'days' | 'milestones'>('days');
  const supportQuery = useQuery({
    queryKey: ['beloved-cycle-support', token],
    queryFn: () => api.getBelovedCycleSupport(token),
    staleTime: 60_000,
    retry: false,
  });
  const showSupport = Boolean(supportQuery.data?.available);
  const tabs = useMemo(
    () => (showSupport ? [...BASE_TABS, { id: 'support' as Tab, label: 'Support', icon: HeartHandshake }] : [...BASE_TABS]),
    [showSupport],
  );

  // A tap that names a section while Beloved is already open walks to it: the
  // person asked for Notes, not for the page they were already on.
  useEffect(() => {
    if (!initialTab) return;
    // The section came from the address, which is outside React's state.
    queueMicrotask(() => setTab(initialTab));
  }, [initialTab, initialTabSeq]);
  const [editing, setEditing] = useState(false);
  const [reminders, setReminders] = useState<ReminderState | null>(null);
  const [scheduledCount, setScheduledCount] = useState(0);
  const [nudge, setNudge] = useState(nudgeAfter);
  const today = localToday();
  const todayKey = `${today.y}-${today.m}-${today.d}`;
  const days = useMemo(() => {
    const [y, m, d] = todayKey.split('-').map(Number);
    return specialDays(data.view, data.couple, { y, m, d });
  }, [data.view, data.couple, todayKey]);

  // Reminders are scheduled on this phone from what it just decrypted (the server cannot read the dates).
  useEffect(() => {
    if (data.loading) return;
    let live = true;
    // One list for the phone (each sync replaces the last): "Just us" first, always generic, then the special days.
    const now = Date.now();
    const special = planReminders(days, now, reminderDetails(), `/family?chat=${encodeURIComponent(token)}&beloved=days`);
    const list = [
      ...planPrivateReminders(data.view, now, localToday(), nudge, `/family?chat=${encodeURIComponent(token)}&beloved=justus`),
      ...special,
    ];
    void syncReminders(list).then((state) => {
      if (live) {
        setReminders(state);
        setScheduledCount(special.length);
      }
    });
    return () => {
      live = false;
    };
  }, [days, data.loading, data.view, nudge, token]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || editing) return;
      // Escape closes what is on top (the gallery, a slideshow, a message's sheet), not the page under it.
      if (document.querySelectorAll('[role="dialog"]').length > 1) return;
      onClose();
    };
    // Heard first, while whatever is on top is still there to be counted.
    document.addEventListener('keydown', onKey, true);
    return () => document.removeEventListener('keydown', onKey, true);
  }, [editing, onClose]);

  const notFound = (data.error as { response?: { status?: number } } | null)?.response?.status === 404;

  const goTab = (next: Tab) => {
    if (next === 'chat' && !renderChat) { onClose(); return; }
    if (next === 'days') setDaysSubView('days');
    setTab(next);
  };

  const content = notFound ? (
    <p className="rounded-2xl border border-white/10 bg-white/5 p-4 text-center text-sm text-slate-300" role="alert">
      Not available.
    </p>
  ) : data.error ? (
    <p className="rounded-2xl border border-amber-400/20 bg-amber-500/10 p-4 text-sm text-[var(--site-accent-text)]" role="alert">
      {errorText(data.error, 'Could not open Beloved; try again.')}
    </p>
  ) : data.loading ? (
    <p className="flex items-center justify-center gap-2 py-16 text-sm text-slate-400">
      <Loader2 size={16} className="animate-spin" /> Opening...
    </p>
  ) : tab === 'home' ? (
    <HomeSection
      data={data}
      token={token}
      vault={vault}
      onEdit={() => setEditing(true)}
      onConfirm={showConfirm}
      onTab={(next) => goTab(next)}
      onOpenMilestones={() => { setDaysSubView('milestones'); setTab('days'); }}
      upcoming={days}
      onOpenChat={renderChat ? () => setTab('chat') : undefined}
    />
  ) : tab === 'days' ? (
    <DaysSection data={data} days={days} reminders={reminders} token={token} initialView={daysSubView} onConfirm={showConfirm} />
  ) : tab === 'today' ? (
    <TodaySection data={data} today={today} onConfirm={showConfirm} />
  ) : tab === 'notes' ? (
    <NotesSection data={data} onConfirm={showConfirm} />
  ) : tab === 'dates' ? (
    <DatesSection data={data} onConfirm={showConfirm} />
  ) : tab === 'support' ? (
    <SupportSection token={token} spouseName={data.spouse?.display_name ?? 'your spouse'} />
  ) : (
    <JustUsSection
      data={data}
      today={today}
      nudge={nudge}
      reminders={reminders}
      onConfirm={showConfirm}
      onNudge={(after) => { setNudgeAfter(after); setNudge(after); }}
    />
  );

  return (
    <div
      className="fixed inset-0 z-[85] flex flex-col bg-[var(--ht-bg)]"
      role="dialog"
      aria-modal="true"
      aria-label="Beloved"
      data-testid="beloved"
      data-beloved="true"
      {...noSave}
    >
      <div className="flex shrink-0 items-center border-b border-rose-300/10 px-1 pb-1 sm:gap-2 sm:px-2 pt-[max(0.5rem,var(--safe-top))]">
        <button type="button" onClick={onClose} aria-label="Back" data-testid="beloved-back"
          className="flex h-11 min-w-11 shrink-0 items-center justify-center gap-1 rounded-xl px-2 text-[var(--site-text)] hover:bg-white/10">
          <ArrowLeft size={20} />
          <span className="hidden text-sm font-semibold sm:inline">Back</span>
        </button>
        <h2 className="flex min-w-0 flex-1 items-center gap-1.5 font-serif text-lg font-semibold text-[var(--site-text)]">
          <Lily size={18} className="hidden shrink-0 text-rose-300 min-[360px]:block" /> Beloved
        </h2>
        {onCall && (
          <>
            <button
              type="button"
              onClick={() => onCall(false)}
              aria-label="Call spouse"
              title="Call"
              data-testid="chat-call"
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-rose-200 hover:bg-white/10"
            >
              <Phone size={18} />
            </button>
            <button
              type="button"
              onClick={() => onCall(true)}
              aria-label="Video call spouse"
              title="Video call"
              data-testid="chat-video-call"
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-rose-200 hover:bg-white/10"
            >
              <Video size={18} />
            </button>
          </>
        )}
        {onAddToHome && (
          <button
            type="button"
            onClick={onAddToHome}
            aria-label="Add Beloved to home screen"
            title="Add Beloved to home screen"
            data-testid="beloved-home-shortcut"
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-rose-200 hover:bg-white/10"
          >
            <Smartphone size={18} />
          </button>
        )}
        <button
          type="button"
          onClick={() => setEditing(true)}
          disabled={data.loading || Boolean(data.error)}
          aria-label="Our details"
          title="Our details"
          data-testid="beloved-settings-open"
          className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-rose-200 hover:bg-white/10 disabled:opacity-40"
        >
          <Settings2 size={18} />
        </button>
      </div>

      <div className="flex min-h-0 flex-1 overflow-hidden">
        <nav
          className="hidden shrink-0 border-r border-rose-300/10 bg-[var(--ht-surface)] px-2 py-3 md:flex md:w-56 md:flex-col md:gap-1 lg:flex lg:w-56 lg:flex-col lg:gap-1"
          aria-label="Beloved sections"
          data-testid="beloved-rail"
        >
          {tabs.map(({ id, label, icon: Icon }) => {
            const on = tab === id;
            return (
              <button
                key={id}
                type="button"
                onClick={() => goTab(id)}
                aria-current={on ? 'page' : undefined}
                data-testid={`beloved-rail-${id}`}
                className={`flex min-h-11 w-full items-center gap-3 rounded-2xl px-3 py-2 text-sm font-semibold transition-colors ${
                  on ? 'bg-rose-500/20 text-[var(--site-text)] ring-1 ring-rose-300/25' : 'text-[var(--site-text-muted)] hover:bg-white/5 hover:text-[var(--site-text)]'
                }`}
              >
                <Icon size={18} aria-hidden className={on ? 'text-rose-300' : 'text-[var(--site-text-muted)]'} />
                <span className="min-w-0 break-words text-left">{label}</span>
              </button>
            );
          })}
        </nav>

        <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">
          {tab === 'chat' && renderChat ? (
            <div
              className="mx-auto flex min-h-0 w-full max-w-2xl flex-1 flex-col overflow-hidden px-1 md:max-w-3xl lg:max-w-4xl sm:px-4"
              data-testid="beloved-chat"
            >
              {renderChat()}
            </div>
          ) : (
            <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-3 pb-[max(1.25rem,var(--safe-bottom))] pt-3 sm:px-4">
              <div className="mx-auto w-full max-w-2xl md:max-w-3xl lg:max-w-5xl xl:max-w-6xl">
                {content}
              </div>
            </div>
          )}
          <BelovedConfirmStrip confirm={confirm} />
        </div>
      </div>

      {editing && <ProfileSheet data={data} token={token} vault={vault} reminders={reminders} scheduledCount={scheduledCount} onClose={() => setEditing(false)} />}

      <nav
        className={`flex shrink-0 overflow-x-auto border-t border-rose-300/10 bg-[var(--ht-surface)] px-1 pt-1.5 [scrollbar-width:none] pb-[max(0.375rem,var(--safe-bottom))] backdrop-blur md:hidden lg:hidden`}
        aria-label="Beloved sections"
      >
        {tabs.map(({ id, label, icon: Icon }) => {
          const on = tab === id;
          return (
            <button
              key={id}
              type="button"
              onClick={() => goTab(id)}
              aria-current={on ? 'page' : undefined}
              data-testid={`beloved-tab-${id}`}
              className={`flex min-h-12 min-w-max flex-1 basis-0 flex-col items-center justify-center gap-1 rounded-2xl px-0.5 py-1 text-xs font-semibold transition-colors ${
                on ? 'bg-rose-500/20 text-[var(--site-text)]' : 'text-[var(--site-text-muted)] hover:bg-white/5 hover:text-[var(--site-text)]'
              }`}
            >
              <Icon size={20} aria-hidden className={on ? 'text-rose-300' : undefined} />
              <span className="whitespace-nowrap">{label}</span>
            </button>
          );
        })}
      </nav>
    </div>
  );
}

function Cover({ token, vault, cover }: { token: string; vault: PrivateVault; cover?: ProfileRecord['cover'] }) {
  if (!cover) {
    return (
      <div className="flex h-28 items-center justify-center gap-4 rounded-3xl border border-rose-300/10 bg-[var(--site-accent-soft)] text-[var(--site-text-muted)] sm:h-44">
        <Lily size={30} />
        <Pomegranate size={30} />
        <Lily size={30} />
      </div>
    );
  }
  return <CoverPhoto token={token} vault={vault} blob={cover.blob} mime={cover.mime} />;
}

function CoverPhoto({ token, vault, blob, mime }: { token: string; vault: PrivateVault; blob: string; mime: string }) {
  const { url, failed } = usePrivatePicture(token, blob, mime, vault);
  return (
    <div className="relative h-32 overflow-hidden rounded-3xl border border-rose-300/10 bg-black/30 sm:h-56">
      {url ? (
        <img src={url} alt="Our cover photo" {...noSave} data-testid="beloved-cover"
          className="pointer-events-none h-full w-full select-none object-cover [-webkit-touch-callout:none]" />
      ) : (
        <span className="flex h-full items-center justify-center text-xs text-slate-400">
          {failed ? 'The cover photo could not be opened.' : <Loader2 size={18} className="animate-spin" />}
        </span>
      )}
      <span className="pointer-events-none absolute inset-x-0 bottom-0 h-16 bg-gradient-to-t from-black/60 to-transparent" />
    </div>
  );
}

const WARM_TINTS = ['#8b3a5a', '#a45a3a', '#7a4a5a', '#9a5a4a'];

function warmTint(name: string, index: number): string {
  let hash = 0;
  for (let i = 0; i < name.length; i += 1) hash = (hash * 31 + name.charCodeAt(i)) >>> 0;
  return WARM_TINTS[(hash + index) % WARM_TINTS.length];
}

function HoldHeartButton({
  onSend,
  sending,
  sent,
}: {
  onSend: () => void;
  sending: boolean;
  sent: boolean;
}) {
  const [holding, setHolding] = useState(false);
  const [bursts, setBursts] = useState<number[]>([]);
  const holdRef = useRef(false);
  const sentByPointer = useRef(false);
  const timerRef = useRef<number | null>(null);

  const trigger = () => {
    if (sending) return;
    onSend();
    // gentle vibration where supported
    try { navigator.vibrate?.(18); } catch { /* not supported */ }
    const id = Date.now();
    setBursts((b) => [...b, id]);
    window.setTimeout(() => setBursts((b) => b.filter((x) => x !== id)), 1400);
  };

  const onPointerDown = (e: React.PointerEvent<HTMLButtonElement>) => {
    if (sending) return;
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    holdRef.current = true;
    sentByPointer.current = false;
    setHolding(true);
    // A hold sends on release; a quick tap also sends on release.
    timerRef.current = window.setTimeout(() => {
      // still holding - the glow is fully grown; keep waiting for release
    }, 450);
  };

  const finishHold = (commit: boolean) => {
    if (timerRef.current !== null) { window.clearTimeout(timerRef.current); timerRef.current = null; }
    if (!holdRef.current) return;
    holdRef.current = false;
    setHolding(false);
    if (commit && !sentByPointer.current) {
      sentByPointer.current = true;
      trigger();
    }
  };

  return (
    <div className="relative">
      {/* floating hearts */}
      <div className="pointer-events-none absolute inset-x-0 -top-2 bottom-0 overflow-visible" aria-hidden>
        {bursts.map((id) => (
          <span key={id} className="absolute left-1/2 top-0 -translate-x-1/2">
            <span className="block motion-safe:animate-[beloved-float-up_1.3s_ease-out_forwards] motion-reduce:opacity-0">
              <Heart size={18} className="fill-rose-300 text-rose-300" />
            </span>
            <span className="absolute -left-6 top-1 block motion-safe:animate-[beloved-float-up_1.1s_0.05s_ease-out_forwards] motion-reduce:opacity-0">
              <Heart size={12} className="fill-amber-500 text-[var(--site-accent-text)]" />
            </span>
            <span className="absolute left-6 top-2 block motion-safe:animate-[beloved-float-up_1.2s_0.1s_ease-out_forwards] motion-reduce:opacity-0">
              <Heart size={14} className="fill-rose-200 text-rose-200" />
            </span>
          </span>
        ))}
      </div>
      <button
        type="button"
        onPointerDown={onPointerDown}
        onPointerUp={() => finishHold(true)}
        onPointerLeave={() => finishHold(false)}
        onPointerCancel={() => finishHold(false)}
        onClick={(e) => {
          // Keyboard activation comes as click with detail 0; the pointer path
          // already sent on release. The pointer's own click may never arrive
          // (the button disables while sending), so never let it gate the keyboard.
          if (e.detail === 0) trigger();
          sentByPointer.current = false;
        }}
        // No keydown handler: a native button already sends click (detail 0)
        // for Enter and Space, and handling both fired the heart twice.
        // Never disabled while sending: a focused button that disables loses
        // focus, stranding keyboard users; trigger() ignores presses instead.
        aria-disabled={sending || undefined}
        data-testid="beloved-heart"
        aria-label="Thinking of you"
        aria-pressed={sent}
        className={`relative flex min-h-14 w-full items-center justify-center gap-2 overflow-hidden rounded-2xl px-4 text-base font-semibold text-[var(--site-on-accent)] shadow-lg transition-[transform,box-shadow,filter] duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-200 ${
          sending ? 'opacity-70' : ''
        } ${holding ? 'scale-[1.03] shadow-[0_0_0_6px_var(--site-accent-soft)] brightness-110' : ''} ${sent ? 'brightness-110' : ''} bg-[var(--site-accent)]`}
      >
        <span className={`absolute inset-0 bg-[radial-gradient(circle_at_center,rgba(255,230,210,0.35),transparent_60%)] transition-opacity duration-200 ${holding || sent ? 'opacity-100' : 'opacity-0'}`} aria-hidden />
        <Heart
          size={22}
          className={`relative fill-current transition-transform duration-200 ${holding ? 'scale-125' : ''} ${sent ? 'motion-safe:animate-[nudge-beat_1.1s_ease-in-out_infinite]' : ''}`}
          aria-hidden
        />
        <span className="relative">{sent ? 'Sent with love' : holding ? 'Hold to send your love...' : 'Thinking of you'}</span>
      </button>
      <p className="mt-1.5 text-center text-xs text-[var(--site-text-muted)]">Tap, or press and hold for a little glow.</p>
    </div>
  );
}

function HomeSection({
  data,
  token,
  vault,
  onEdit,
  onTab,
  onOpenMilestones,
  upcoming,
  onOpenChat,
  onConfirm,
}: {
  data: BelovedData;
  token: string;
  vault: PrivateVault;
  onEdit: () => void;
  onTab: (tab: Tab) => void;
  onOpenMilestones: () => void;
  upcoming: ReturnType<typeof specialDays>;
  onOpenChat?: () => void;
  onConfirm?: (c: { text: string; tone?: 'love' | 'quiet' }) => void;
}) {
  const profile = data.view.profile?.record;
  const today = localToday();
  const wedding = parseDay(profile?.wedding);
  const span = wedding ? elapsed(wedding, today) : null;
  const next = wedding ? upcomingMilestones(wedding, today, 1)[0] : undefined;
  const content = dailyContent(today);
  const verse = useVerse(content.devotion.ref);
  const [sending, setSending] = useState(false);
  const [sent, setSent] = useState(false);
  const me = data.couple.find((p) => p.me);
  const spouse = data.spouse;
  const spouseName = spouse?.display_name ?? 'your spouse';
  const latestNote = data.view.notes.find((n) => !n.own);
  const fromSpouse = data.view.hearts.filter((h) => !h.own);
  const nextDay = upcoming.find((d) => d.kind !== 'milestone') ?? upcoming[0];
  const tip = dailyTip(today);
  const [tipDismissed, setTipDismissed] = useState<boolean>(() => {
    try { return localStorage.getItem('beloved-tip-dismissed-v1') === '1'; } catch { return false; }
  });
  // What is inside each section, so the main screen answers "where is it?".
  const quick = [
    { tab: 'today' as const, label: 'Today', unit: 'devotion', none: 'Read together', count: data.view.devotions.length },
    { tab: 'notes' as const, label: 'Notes', unit: 'note', none: 'Write the first one', count: data.view.notes.length + data.view.prayers.length },
    { tab: 'dates' as const, label: 'Dates', unit: 'idea', none: 'Find an idea', count: data.view.ideas.length },
    { tab: 'days' as const, label: 'Special Days', unit: 'day', none: 'Add your first', count: upcoming.filter((d) => d.kind !== 'milestone').length },
    { tab: 'justus' as const, label: 'Just Us', unit: 'plan', none: 'Plan an evening', count: data.view.plans.length },
  ];

  // A tip is a fixed pointer to a feature, never to any sealed content.
  const openTip = (target: BelovedTipTarget) => {
    switch (target) {
      case 'plan': onTab('justus'); break;
      case 'prayer':
      case 'note': onTab('notes'); break;
      case 'idea': onTab('dates'); break;
      case 'question':
      case 'devotion': onTab('today'); break;
      case 'day': onTab('days'); break;
      case 'milestones': onOpenMilestones(); break;
      case 'children':
      case 'cover': onEdit(); break;
      case 'heart': void heart(); break;
    }
  };

  const heart = async () => {
    if (sending) return;
    setSending(true);
    try {
      const { notified } = await data.save('heart', { b: 'heart' }, { notify: true });
      setSent(true);
      window.setTimeout(() => setSent(false), 1800);
      onConfirm?.({ text: notified ? `${spouseName} will feel it` : 'Heart sent', tone: 'love' });
    } catch (error) {
      toast.error(errorText(error, 'Could not send the heart'));
    } finally {
      setSending(false);
    }
  };

  const dismissTip = () => {
    setTipDismissed(true);
    try { localStorage.setItem('beloved-tip-dismissed-v1', '1'); } catch { /* private mode */ }
  };

  return (
    <div className="space-y-4" data-testid="beloved-home">
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,0.95fr)] lg:items-start">
        <div className="space-y-4">
          <div className="overflow-hidden rounded-3xl border border-rose-300/15 bg-[var(--ht-surface)]">
            <Cover token={token} vault={vault} cover={profile?.cover} />
            <div className="-mt-10 flex items-end justify-center gap-3 px-3">
              {me && <UserAvatar username={me.username} avatar={me.avatar} name={me.display_name} size={84} tint={warmTint(me.display_name || me.username, 0)} className="ring-4 ring-[var(--ht-surface)]" />}
              <Heart size={28} className="mb-7 shrink-0 fill-rose-400 text-rose-300 motion-safe:animate-[nudge-beat_1.6s_ease-in-out_infinite]" aria-hidden />
              {spouse && <UserAvatar username={spouse.username} avatar={spouse.avatar} name={spouse.display_name} size={84} tint={warmTint(spouse.display_name || spouse.username, 1)} className="ring-4 ring-[var(--ht-surface)]" />}
            </div>
            <div className="px-4 pb-4 pt-2 text-center">
              <p className="break-words font-serif text-2xl font-semibold text-[var(--site-text)]" data-testid="beloved-names">
                {profile?.title || [me?.display_name, spouse?.display_name].filter(Boolean).join(' & ')}
              </p>
              {span ? (
                <div className="mt-2" data-testid="beloved-counter">
                  <p className="text-4xl font-bold tabular-nums text-[var(--site-text)]">{grouped(span.days)}</p>
                  <p className="mt-0.5 text-sm text-[var(--site-text-muted)]">days married | {durationLabel(span)}</p>
                </div>
              ) : wedding ? (
                <p className="mt-2 text-sm text-[var(--site-text)]" data-testid="beloved-counter">
                  Our wedding day: {countdownLabel(dayNumber(wedding) - dayNumber(today))}
                </p>
              ) : (
                <button type="button" onClick={onEdit} data-testid="beloved-add-wedding"
                  className="mt-3 min-h-11 rounded-full border border-rose-300/30 bg-rose-500/10 px-4 text-sm font-semibold text-[var(--site-text)]">
                  Add your wedding date
                </button>
              )}
              <p className="mt-2 text-xs italic text-[var(--site-text-muted)]">I am my beloved's, and my beloved is mine. Song of Solomon 6:3</p>
            </div>
          </div>

          <HoldHeartButton onSend={() => void heart()} sending={sending} sent={sent} />

          {onOpenChat && (
            <button
              type="button"
              onClick={onOpenChat}
              data-testid="beloved-open-chat"
              className="flex min-h-11 w-full items-center justify-center gap-2 rounded-2xl border border-rose-300/20 bg-white/[0.04] px-4 text-sm font-semibold text-[var(--site-text)] hover:bg-white/[0.08]"
            >
              <MessageCircle size={16} aria-hidden />
              Open our chat
            </button>
          )}
          {fromSpouse.length > 0 && (
            <p className="text-center text-xs text-[var(--site-text-muted)]" data-testid="beloved-hearts-received">
              {spouseName} has sent you {fromSpouse.length} {fromSpouse.length === 1 ? 'heart' : 'hearts'}
            </p>
          )}
          {(fromSpouse.length > 0 || latestNote) && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-rose-300/15 bg-rose-500/[0.07] p-3" data-testid="beloved-heart-back-card">
              <p className="min-w-0 flex-1 break-words text-sm text-[var(--site-text)]">
                {fromSpouse.length > 0 ? `A heart from ${spouseName}` : `${spouseName} wrote you a note`}
              </p>
              <HeartBackButton onSend={() => void heart()} busy={sending} />
            </div>
          )}
        </div>

        <div className="space-y-4">
          <Card onClick={() => onTab('today')} testId="beloved-verse">
            <span className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-[var(--site-accent-text)]">
              <Sparkles size={13} aria-hidden /> Today's one lovely thing
            </span>
            <span className="mt-2 block font-serif text-[16px] leading-relaxed text-[var(--site-text)]">
              {verse.loading ? 'Loading...' : verse.failed ? 'Open the Bible to read it today.' : verse.text}
            </span>
            <span className="mt-2 block text-xs font-semibold text-rose-200">{content.devotion.ref}</span>
          </Card>

          <div className="grid gap-3 sm:grid-cols-2">
            {next && (
              <Card onClick={() => onTab('days')} testId="beloved-next-milestone">
                <span className="text-xs font-semibold uppercase tracking-wide text-[var(--site-accent-text)]">Next milestone</span>
                <span className="mt-1 block font-semibold text-[var(--site-text)]">{next.label}</span>
                <span className="block text-sm text-[var(--site-text-muted)]">{countdownLabel(next.inDays)} | {dayLabel(next.date)}</span>
              </Card>
            )}
            {nextDay && (
              <Card onClick={() => onTab('days')} testId="beloved-next-day">
                <span className="text-xs font-semibold uppercase tracking-wide text-[var(--site-accent-text)]">Coming up</span>
                <span className="mt-1 block break-words font-semibold text-[var(--site-text)]">{nextDay.name}</span>
                <span className="block text-sm text-[var(--site-text-muted)]">{countdownLabel(nextDay.inDays)} | {dayLabel(nextDay.date)}</span>
              </Card>
            )}
          </div>

          {latestNote && (
            <Card onClick={() => onTab('notes')} testId="beloved-latest-note">
              <span className="text-xs font-semibold uppercase tracking-wide text-[var(--site-accent-text)]">A note from {latestNote.byName}</span>
              <span data-preview className="mt-1 line-clamp-6 whitespace-pre-wrap break-words text-sm text-[var(--site-text)]">
                {latestNote.record.b === 'note' ? latestNote.record.text : ''}
              </span>
            </Card>
          )}

          {!tipDismissed && (
            <div className="space-y-2" data-testid="beloved-tip-area">
              <TipCard tip={tip} onOpen={openTip} />
              <button type="button" onClick={dismissTip} data-testid="beloved-tip-dismiss"
                className="min-h-11 rounded-xl px-2 text-xs font-medium text-[var(--site-text-muted)] underline decoration-rose-300/30 underline-offset-2 hover:text-[var(--site-text)]">
                Hide tips for good
              </button>
            </div>
          )}
        </div>
      </div>

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5" data-testid="beloved-quick-sections">
        {quick.map(({ tab, label, count, unit, none }) => (
          <button
            key={tab}
            type="button"
            onClick={() => onTab(tab)}
            data-testid={`beloved-quick-${tab}`}
            className="min-h-16 rounded-2xl border border-rose-300/15 bg-rose-500/[0.07] px-3 py-2 text-left transition hover:border-rose-300/35 active:bg-rose-500/15"
          >
            <span className="block text-sm font-semibold text-[var(--site-text)]">{label}</span>
            <span className="mt-0.5 block text-xs text-[var(--site-text-muted)]" data-testid={`beloved-quick-${tab}-count`}>
              {count ? `${count} ${unit}${count === 1 ? '' : 's'}` : none}
            </span>
          </button>
        ))}
      </div>
      <FaceProfiles data={data} token={token} vault={vault} />
      <TodayStrip activity={data.activity} me={data.me} spouse={spouse?.username ?? ''} spouseName={spouseName} />
    </div>
  );
}

/** One photo offered as a cover source; the bytes load only when chosen. */
interface CoverChoice {
  key: string;
  name: string;
  mime: string;
  /** Sealed blob in the private vault; the preview decrypts on demand. */
  blob?: string;
  /** A source photo from the couple's Memories timeline. */
  memory?: { source: string; id: number };
  load: () => Promise<Uint8Array<ArrayBuffer>>;
}

/** The gateway answers at most this many messages a page; the cover reads one page. */
const COVER_GALLERY_HISTORY = 200;

function coverDetailMessages(response: unknown): TalkMessage[] {
  const detail = (response as { detail?: { messages?: unknown } } | undefined)?.detail;
  return Array.isArray(detail?.messages) ? (detail.messages as TalkMessage[]) : [];
}

/** A private-vault photo tile for the cover picker; decrypts while mounted. */
function CoverVaultTile({ token, vault, choice }: { token: string; vault: PrivateVault; choice: CoverChoice }) {
  const { url, failed } = usePrivatePicture(token, choice.blob ?? '', choice.mime, vault);
  if (failed || !url) {
    return <span className="flex h-full w-full items-center justify-center text-[10px] text-slate-500">{failed ? 'Unavailable' : <Loader2 size={14} className="animate-spin" />}</span>;
  }
  return <img src={url} alt="" {...noSave} className="h-full w-full select-none object-cover [-webkit-touch-callout:none]" />;
}

/** A Memories photo tile for the cover picker; fetches its own small preview. */
function CoverMemoryTile({ choice }: { choice: CoverChoice }) {
  const [url, setUrl] = useState('');
  const [failed, setFailed] = useState(false);
  const memory = choice.memory;
  useEffect(() => {
    if (!memory) return;
    let live = true;
    let made = '';
    void (async () => {
      try {
        const blob = await api.getMemoryPhoto(memory.source as never, memory.id, { size: 256 });
        if (!live) return;
        made = URL.createObjectURL(blob);
        setUrl(made);
      } catch {
        if (live) setFailed(true);
      }
    })();
    return () => {
      live = false;
      if (made) URL.revokeObjectURL(made);
    };
  }, [memory]);
  if (failed || !url) {
    return <span className="flex h-full w-full items-center justify-center text-[10px] text-slate-500">{failed ? 'Unavailable' : <Loader2 size={14} className="animate-spin" />}</span>;
  }
  return <img src={url} alt="" {...noSave} className="h-full w-full select-none object-cover [-webkit-touch-callout:none]" />;
}

/** The couple's shared details: wedding and first date, birthdays, the cover photo, and this phone's reminders. */
function ProfileSheet({
  data,
  token,
  vault,
  reminders,
  scheduledCount,
  onClose,
}: {
  data: BelovedData;
  token: string;
  vault: PrivateVault;
  reminders: ReminderState | null;
  scheduledCount: number;
  onClose: () => void;
}) {
  const current = data.view.profile;
  const record = current?.record;
  const [wedding, setWedding] = useState(record?.wedding ?? '');
  const [firstDate, setFirstDate] = useState(record?.firstDate ?? '');
  const [title, setTitle] = useState(record?.title ?? '');
  const [birthdays, setBirthdays] = useState<Record<string, string>>(record?.birthdays ?? {});
  const [children, setChildren] = useState<ChildRow[]>(() => (record?.children ?? []).map((c) => ({ ...c })));
  const unlisted = unlistedChildren(data.family, children);
  const editChild = (index: number, change: Partial<ChildRow>) =>
    setChildren((rows) => rows.map((row, i) => (i === index ? { ...row, ...change } : row)));
  const [cover, setCover] = useState(record?.cover);
  const [coverTab, setCoverTab] = useState<'gallery' | 'memories' | null>(null);
  const [coverChoices, setCoverChoices] = useState<CoverChoice[]>([]);
  const [coverChoicesBusy, setCoverChoicesBusy] = useState(false);
  const [details, setDetails] = useState(reminderDetails());
  // Show the server's preferences with our own edits layered on top, so a
  // refetch can never overwrite a toggle the spouse has just changed here.
  const [prefsDraft, setPrefsDraft] = useState<Partial<BelovedPrefs>>({});
  const prefs: BelovedPrefs = { ...data.prefs, ...prefsDraft };
  const [busy, setBusy] = useState(false);
  const [testSending, setTestSending] = useState(false);
  const [testSent, setTestSent] = useState(false);
  const fileRef = useRef<HTMLInputElement | null>(null);

  const changePrefs = (next: Partial<BelovedPrefs>) => {
    setPrefsDraft((p) => ({ ...p, ...next }));
    void data.setPrefs(next).catch((error) => toast.error(errorText(error, 'Could not save your settings')));
  };

  const pickCover = async (file: File) => {
    if (!IMAGE_TYPES.has(file.type)) {
      toast.error('Choose a photo');
      return;
    }
    if (file.size > MAX_ATTACHMENT_BYTES) {
      toast.error('Photos are limited to 25 MB');
      return;
    }
    setBusy(true);
    try {
      const bytes = new Uint8Array(await file.arrayBuffer());
      await setCoverFromBytes(bytes, file.type);
    } catch (error) {
      toast.error(errorText(error, 'Could not add the photo'));
    } finally {
      setBusy(false);
    }
  };

  /** Seal the chosen bytes as a fresh cover blob; the input is zeroed after sealing. */
  const setCoverFromBytes = async (bytes: Uint8Array<ArrayBuffer>, mime: string) => {
    let sealed: Uint8Array<ArrayBuffer>;
    try {
      sealed = await vault.encrypt(bytes);
    } finally {
      bytes.fill(0);
    }
    const { id } = await api.uploadPrivateBlob(token, sealed);
    setCover({ blob: id, mime });
  };

  const chooseCover = async (choice: CoverChoice) => {
    if (busy) return;
    setBusy(true);
    try {
      const bytes = await choice.load();
      await setCoverFromBytes(bytes, choice.mime);
      setCoverTab(null);
      setCoverChoices([]);
    } catch (error) {
      toast.error(errorText(error, 'Could not use that photo'));
    } finally {
      setBusy(false);
    }
  };

  const openCoverTab = async (tab: 'gallery' | 'memories') => {
    if (coverTab === tab) {
      setCoverTab(null);
      setCoverChoices([]);
      return;
    }
    setCoverTab(tab);
    setCoverChoices([]);
    setCoverChoicesBusy(true);
    try {
      if (tab === 'gallery') {
        // Same source as the private gallery: chat pictures plus added entries.
        const [historyResult, entriesResult] = await Promise.allSettled([
          api.getPrivateMessages(token, COVER_GALLERY_HISTORY),
          api.getPrivateGallery(token),
        ]);
        if (historyResult.status === 'rejected' && entriesResult.status === 'rejected') throw historyResult.reason;
        const messages = historyResult.status === 'fulfilled' ? coverDetailMessages(historyResult.value) : [];
        const openedMessages: Record<string, Opened> = {};
        await Promise.all(
          messages.map(async (message) => {
            if (typeof message.id !== 'number' || !isSealedMessage(message.message)) return;
            openedMessages[String(message.id)] = (await vault.open(message.message).catch(() => null)) ?? 'unreadable';
          }),
        );
        const openedEntries: OpenedEntry[] = [];
        if (entriesResult.status === 'fulfilled') {
          for (const entry of entriesResult.value.entries) {
            const payload = await vault.open(entry.sealed).catch(() => null);
            openedEntries.push({
              id: entry.id,
              at: entry.at,
              own: entry.own,
              byName: entry.by_name,
              ...(entry.generated ? { generated: true } : {}),
              payload: payload && typeof payload === 'object' ? (payload as OpenedEntry['payload']) : 'unreadable',
            });
          }
        }
        const everything = buildGallery(messages, openedMessages, new Set<string>(), openedEntries);
        const membership = galleryMembership(messages, openedMessages, openedEntries);
        const items = withEdits(inGallery(everything, membership.members), currentEdits(openedEntries));
        const found: CoverChoice[] = [];
        for (const item of items) {
          if (item.video || item.audio) continue;
          const picture = shownPicture(item);
          const blob = picture.blob;
          found.push({
            key: `gallery:${item.entryId ?? String(item.messageId)}`,
            name: item.name || 'Photo',
            mime: picture.mime,
            blob,
            load: async () => vault.decrypt(await api.getPrivateBlob(token, blob)),
          });
        }
        setCoverChoices(found);
      } else {
        const page = await api.getMemoryPhotos({ limit: 60 });
        const found: CoverChoice[] = page.photos
          .filter((photo) => !photo.video)
          .map((photo) => ({
            key: `memory:${photo.source}:${photo.id}`,
            name: photo.name || 'Memory photo',
            mime: 'image/jpeg',
            memory: { source: photo.source, id: photo.id },
            load: async () => {
              const blob = await api.getMemoryPhoto(photo.source, photo.id, { size: 768 });
              return new Uint8Array(await blob.arrayBuffer());
            },
          }));
        setCoverChoices(found);
      }
    } catch (error) {
      toast.error(errorText(error, 'Could not open the photos'));
      setCoverTab(null);
    } finally {
      setCoverChoicesBusy(false);
    }
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    try {
      const next: ProfileRecord = { b: 'profile' };
      if (parseDay(wedding)) next.wedding = wedding;
      if (parseDay(firstDate)) next.firstDate = firstDate;
      if (title.trim()) next.title = title.trim().slice(0, 120);
      const days = Object.fromEntries(Object.entries(birthdays).filter(([, v]) => parseDay(v)));
      if (Object.keys(days).length) next.birthdays = days;
      const kids = keptChildren(children);
      if (kids.length) next.children = kids;
      if (cover) next.cover = cover;
      await data.save('profile', next, current ? { id: current.id } : {});
      // The old cover's ciphertext is no longer needed by anyone.
      if (record?.cover && record.cover.blob !== cover?.blob) void api.deletePrivateBlob(token, record.cover.blob).catch(() => {});
      setReminderDetails(details);
      onClose();
    } catch (error) {
      toast.error(errorText(error, 'Could not save'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-[90] flex items-end justify-center bg-black/60 sm:items-center sm:p-4" role="dialog" aria-modal="true" aria-label="Our details" data-testid="beloved-settings">
      <form
        onSubmit={(event) => void submit(event)}
        className="flex max-h-[92dvh] w-full max-w-lg flex-col overflow-hidden rounded-t-3xl border border-rose-300/15 bg-[var(--ht-surface)] sm:rounded-3xl"
      >
        <div className="flex shrink-0 items-center gap-2 border-b border-white/5 px-3 py-2">
          <h3 className="min-w-0 flex-1 font-serif text-base font-semibold text-[var(--site-text)]">Our details</h3>
          <button type="button" onClick={onClose} aria-label="Close" className="flex h-11 w-11 items-center justify-center rounded-xl text-slate-300 hover:bg-white/10">
            <X size={18} />
          </button>
        </div>
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4">
          <p className="text-xs text-slate-400">Only the two of you can read these. They are encrypted on this phone before they are saved.</p>
          <Field label="Wedding date">
            <input type="date" value={wedding} onChange={(e) => setWedding(e.target.value)} data-testid="beloved-wedding" className="glass-input min-h-11 w-full text-base sm:text-sm" />
          </Field>
          <Field label="Our first date">
            <input type="date" value={firstDate} onChange={(e) => setFirstDate(e.target.value)} data-testid="beloved-first-date" className="glass-input min-h-11 w-full text-base sm:text-sm" />
          </Field>
          {data.couple.map((person) => (
            <Field key={person.username} label={`${person.display_name}'s birthday`}>
              <input
                type="date"
                value={birthdays[person.username] ?? ''}
                onChange={(e) => setBirthdays((b) => ({ ...b, [person.username]: e.target.value }))}
                data-testid={`beloved-birthday-${person.username}`}
                className="glass-input min-h-11 w-full text-base sm:text-sm"
              />
            </Field>
          ))}
          <fieldset className="space-y-2 rounded-xl border border-white/10 p-3" data-testid="beloved-children">
            <legend className="flex items-center gap-1.5 px-1 text-xs font-semibold text-slate-300">
              <Cake size={13} aria-hidden /> Our children's birthdays
            </legend>
            {children.map((row, index) => (
              <div key={index} className="space-y-1" data-testid="beloved-child">
                {/* A name, a date and a remove button do not fit one phone row: the
                    date input's own width plus the button left the row wider than the
                    sheet, and focusing a field scrolled that hidden overflow sideways
                    (everything after it then measured off the card). On a phone the
                    name takes its own row and the date shares the next; from `sm` up
                    it is the single row it always was. */}
                <div className="flex min-w-0 flex-wrap items-center gap-2">
                  <input
                    type="text"
                    value={row.name}
                    maxLength={60}
                    onChange={(e) => editChild(index, { name: e.target.value })}
                    placeholder="Name"
                    aria-label={`Child ${index + 1} name`}
                    data-testid="beloved-child-name"
                    className="glass-input min-h-11 min-w-0 flex-1 basis-full text-base sm:basis-0 sm:text-sm"
                  />
                  <input
                    type="date"
                    value={row.birthday}
                    onChange={(e) => editChild(index, { birthday: e.target.value })}
                    aria-label={`${row.name.trim() || `Child ${index + 1}`}'s birthday`}
                    data-testid="beloved-child-birthday"
                    className="glass-input min-h-11 min-w-0 flex-1 text-base sm:w-[9.5rem] sm:flex-none sm:shrink-0 sm:text-sm"
                  />
                  <button
                    type="button"
                    onClick={() => setChildren((rows) => rows.filter((_, i) => i !== index))}
                    aria-label={`Remove ${row.name.trim() || 'this child'}`}
                    data-testid="beloved-child-remove"
                    className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-slate-400 hover:bg-white/10"
                  >
                    <Trash2 size={15} />
                  </button>
                </div>
                {isIncomplete(row) && (
                  <p className="text-xs text-[var(--site-accent-text)]" data-testid="beloved-child-incomplete">
                    {row.name.trim() ? 'Add the birthday to keep this one.' : 'Add a name to keep this one.'}
                  </p>
                )}
              </div>
            ))}
            {children.length < MAX_CHILDREN && (
              <div className="flex flex-wrap gap-1.5">
                {unlisted.map((child) => (
                  <button
                    key={child.username}
                    type="button"
                    onClick={() => setChildren((rows) => [...rows, rowFor(child)])}
                    data-testid="beloved-child-from-family"
                    className="flex min-h-11 items-center gap-1 rounded-full border border-rose-300/25 bg-rose-500/10 px-3 text-sm text-rose-100"
                  >
                    <Plus size={14} aria-hidden /> {child.display_name}
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => setChildren((rows) => [...rows, { name: '', birthday: '' }])}
                  data-testid="beloved-child-add"
                  className="flex min-h-11 items-center gap-1 rounded-full border border-white/10 bg-white/[0.04] px-3 text-sm text-slate-200"
                >
                  <Plus size={14} aria-hidden /> {unlisted.length ? 'Someone else' : 'Add a child'}
                </button>
              </div>
            )}
            {unlisted.length > 0 && (
              <p className="text-xs text-slate-400">Birthdays Jarvis already knows are filled in for you.</p>
            )}
          </fieldset>
          <Field label="What we call ourselves (optional)">
            <input type="text" value={title} maxLength={120} onChange={(e) => setTitle(e.target.value)} placeholder="The two of us" data-testid="beloved-title" className="glass-input min-h-11 w-full text-base sm:text-sm" />
          </Field>
          <div>
            <span className="mb-1 block text-xs font-semibold text-slate-300">Cover photo</span>
            <input
              ref={fileRef}
              type="file"
              accept={[...IMAGE_TYPES].join(',')}
              className="hidden"
              data-testid="beloved-cover-input"
              onChange={(event) => {
                pickerDone(token);
                const file = event.target.files?.[0];
                event.target.value = '';
                if (file) void pickCover(file);
              }}
            />
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => void openCoverTab('gallery')}
                disabled={busy}
                data-testid="beloved-cover-source-gallery"
                className="flex min-h-11 items-center gap-1.5 rounded-xl bg-white/[0.07] px-3 text-sm font-semibold text-slate-100 disabled:opacity-50"
              >
                <Image size={16} aria-hidden /> Our gallery
              </button>
              <button
                type="button"
                onClick={() => void openCoverTab('memories')}
                disabled={busy}
                data-testid="beloved-cover-source-memories"
                className="flex min-h-11 items-center gap-1.5 rounded-xl bg-white/[0.07] px-3 text-sm font-semibold text-slate-100 disabled:opacity-50"
              >
                <CalendarHeart size={16} aria-hidden /> Memories
              </button>
              <button
                type="button"
                onClick={() => {
                  pickerOpening(token);
                  fileRef.current?.click();
                }}
                disabled={busy}
                data-testid="beloved-cover-source-phone"
                className="flex min-h-11 items-center gap-1.5 rounded-xl bg-white/[0.07] px-3 text-sm font-semibold text-slate-100 disabled:opacity-50"
              >
                <Smartphone size={16} aria-hidden /> This phone
              </button>
              {cover && (
                <button type="button" onClick={() => setCover(undefined)} className="flex min-h-11 items-center gap-1.5 rounded-xl px-3 text-sm text-rose-200 hover:bg-white/5">
                  <Trash2 size={15} aria-hidden /> Remove
                </button>
              )}
            </div>
            {coverTab && (
              <div className="mt-2 rounded-xl border border-white/10 p-2" data-testid="beloved-cover-strip">
                <div className="mb-1 flex items-center gap-2 px-1">
                  <span className="text-xs font-semibold text-slate-300">{coverTab === 'gallery' ? 'From our gallery' : 'From Memories'}</span>
                  {coverChoicesBusy && <Loader2 size={13} className="animate-spin text-slate-400" />}
                  <button type="button" onClick={() => { setCoverTab(null); setCoverChoices([]); }} className="ml-auto rounded-lg p-1.5 text-slate-400 hover:bg-white/10" aria-label="Close photo choices">
                    <X size={14} />
                  </button>
                </div>
                {coverChoices.length === 0 && !coverChoicesBusy && <p className="px-1 py-2 text-xs text-slate-500">No photos found there yet.</p>}
                <div className="flex max-h-56 flex-wrap gap-2 overflow-y-auto p-1">
                  {coverChoices.map((choice) => (
                    <button
                      key={choice.key}
                      type="button"
                      onClick={() => void chooseCover(choice)}
                      disabled={busy}
                      data-testid="beloved-cover-choice"
                      title={choice.name}
                      className="h-20 w-20 shrink-0 overflow-hidden rounded-lg border border-white/10 bg-black/30 hover:border-rose-300/40 disabled:opacity-50"
                    >
                      {choice.blob ? (
                        <CoverVaultTile token={token} vault={vault} choice={choice} />
                      ) : choice.memory ? (
                        <CoverMemoryTile choice={choice} />
                      ) : null}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {cover && <p className="mt-1 text-xs text-emerald-200" data-testid="beloved-cover-ready">Photo encrypted and ready.</p>}
          </div>
          <fieldset className="space-y-2 rounded-xl border border-white/10 p-3" data-testid="beloved-prefs">
            <legend className="px-1 text-xs font-semibold text-slate-300">Sharing and encouragement</legend>
            <label className="flex min-h-11 items-start gap-3 text-sm text-slate-200">
              <input type="checkbox" checked={prefs.share_activity} onChange={(e) => changePrefs({ share_activity: e.target.checked })}
                className="mt-0.5 h-5 w-5 shrink-0" data-testid="beloved-share-activity" />
              <span className="min-w-0 break-words">
                Share when I look at our photos or read notes
                <span className="mt-0.5 block text-xs text-slate-400">Off: no reading signals are sent at all.</span>
              </span>
            </label>
            <label className="flex min-h-11 items-start gap-3 text-sm text-slate-200">
              <input type="checkbox" checked={prefs.devotion_reminders} onChange={(e) => changePrefs({ devotion_reminders: e.target.checked })}
                className="mt-0.5 h-5 w-5 shrink-0" data-testid="beloved-devotion-reminders" />
              <span className="min-w-0 break-words">Daily Verse &amp; Bible Study</span>
            </label>
            <label className="flex min-h-11 flex-wrap items-center gap-2 text-sm text-slate-200">
              <span className="min-w-0 flex-1">Verse &amp; Bible Study hour</span>
              <select value={prefs.devotion_hour} onChange={(e) => changePrefs({ devotion_hour: Number(e.target.value) })}
                data-testid="beloved-devotion-hour" className="glass-input min-h-11 text-base sm:text-sm">
                {Array.from({ length: 15 }, (_, i) => 7 + i).map((h) => (
                  <option key={h} value={h}>{h}:00</option>
                ))}
              </select>
            </label>
            <label className="flex min-h-11 items-start gap-3 text-sm text-slate-200">
              <input type="checkbox" checked={prefs.encouragements} onChange={(e) => changePrefs({ encouragements: e.target.checked })}
                className="mt-0.5 h-5 w-5 shrink-0" data-testid="beloved-encouragements" />
              <span className="min-w-0 break-words">Daily encouragement</span>
            </label>
            <label className="flex min-h-11 flex-wrap items-center gap-2 text-sm text-slate-200">
              <span className="min-w-0 flex-1">Encouragement hour</span>
              <select value={prefs.encourage_hour} onChange={(e) => changePrefs({ encourage_hour: Number(e.target.value) })}
                data-testid="beloved-encourage-hour" className="glass-input min-h-11 text-base sm:text-sm">
                {Array.from({ length: 15 }, (_, i) => 7 + i).map((h) => (
                  <option key={h} value={h}>{h}:00</option>
                ))}
              </select>
            </label>
            <label className="flex min-h-11 items-start gap-3 text-sm text-slate-200">
              <input type="checkbox" checked={prefs.feature_reminders} onChange={(e) => changePrefs({ feature_reminders: e.target.checked })}
                className="mt-0.5 h-5 w-5 shrink-0" data-testid="beloved-feature-reminders" />
              <span className="min-w-0 break-words">Feature reminders</span>
            </label>
            <div className="pt-1">
              <button
                type="button"
                data-testid="beloved-test-notice"
                disabled={testSending}
                onClick={() => {
                  setTestSending(true);
                  setTestSent(false);
                  void api.belovedTestNotice(token)
                    .then((res) => {
                      if (res.delivered) setTestSent(true);
                      else toast.error('Could not send a test notification');
                    })
                    .catch((error) => toast.error(errorText(error, 'Could not send a test notification')))
                    .finally(() => setTestSending(false));
                }}
                className="flex min-h-11 items-center gap-2 rounded-xl bg-white/[0.07] px-3 text-sm font-semibold text-slate-100 disabled:opacity-50"
              >
                {testSending ? <Loader2 size={15} className="animate-spin" aria-hidden /> : <Smartphone size={15} aria-hidden />}
                Send test notification to my phone
              </button>
              {testSent && <p className="mt-2 text-xs text-emerald-200" data-testid="beloved-test-notice-sent">Test notification sent - check your phone.</p>}
            </div>
          </fieldset>
          <BelovedStudyBooks token={token} />
          <label className="flex min-h-11 items-start gap-3 rounded-xl border border-white/10 p-3 text-sm text-slate-200">
            <input type="checkbox" checked={details} onChange={(e) => setDetails(e.target.checked)} className="mt-0.5 h-5 w-5 shrink-0" data-testid="beloved-reminder-details" />
            <span>
              Show what the day is in reminders on this phone
              <span className="mt-0.5 block text-xs text-slate-400">
                Off: reminders only say something special is coming. On: they name the day, but never on the lock screen.
              </span>
            </span>
          </label>
          <p className="text-xs text-slate-400" data-testid="beloved-reminder-state">
            {reminders === 'on'
              ? `Reminders for your special days are set on this phone.${scheduledCount > 0 ? ` ${scheduledCount} upcoming special-day reminder${scheduledCount === 1 ? '' : 's'} scheduled.` : ''}`
              : reminders === 'unsupported'
                ? 'Update the Jarvis app to get reminders for your special days.'
                : 'Reminders for your special days come on the Jarvis Android app.'}
          </p>
        </div>
        <div className="shrink-0 border-t border-white/5 p-3 pb-[max(0.75rem,var(--safe-bottom))]">
          <button type="submit" disabled={busy} data-testid="beloved-settings-save"
            className="flex min-h-12 w-full items-center justify-center gap-2 rounded-xl bg-[var(--site-accent)] text-sm font-semibold text-[var(--site-on-accent)] disabled:opacity-50">
            {busy && <Loader2 size={15} className="animate-spin" />} Save
          </button>
        </div>
      </form>
    </div>
  );
}
