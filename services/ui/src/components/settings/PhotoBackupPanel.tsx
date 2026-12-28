import { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckCircle2, ChevronDown, CloudUpload, Loader2, PauseCircle, TriangleAlert } from 'lucide-react';
import { useLocation } from 'react-router-dom';
import toast from 'react-hot-toast';
import { errorText } from '../../lib/errorText';
import PhotoBackup, { photoBackupAvailable, type PhotoBackupState } from '../../plugins/photoBackup';
import { Toggle } from '../ui/Toggle';

const KEY = ['photo-backup'] as const;

const WAITING: Record<string, string> = {
  paused: 'Paused until tomorrow.',
  no_wifi: 'Waiting for Wi-Fi.',
  not_charging: 'Waiting for the charger.',
  no_permission: "Jarvis may not see your photos. Allow Photos and videos for Jarvis in Android's settings.",
  signed_out: 'Sign in to Jarvis again to go on.',
};

const PROBLEM: Record<string, string> = {
  no_account: 'Your Nextcloud account is not connected to Jarvis yet. Ask a parent to connect it.',
  not_allowed: 'The family server did not accept this sign-in. Sign out and in again.',
  server: 'The family server could not be reached. Jarvis tries again by itself.',
};

function files(count: number): string {
  return `${count.toLocaleString()} ${count === 1 ? 'file' : 'files'}`;
}

function Status({ state }: { state: PhotoBackupState }) {
  const left = state.left ?? 0;
  const waiting = state.waiting ? WAITING[state.waiting] : '';
  const problem = state.problem ? PROBLEM[state.problem] : '';
  const [Icon, tone, text] = state.running
    ? [Loader2, 'text-purple-300', left ? `Saving. ${files(left)} to go.` : 'Looking for new photos.']
    : left === 0
      ? [CheckCircle2, 'text-emerald-300', 'Everything is saved.']
      : problem && !waiting
        ? [TriangleAlert, 'text-amber-300', `${files(left)} to go. ${problem}`]
        : [state.waiting === 'paused' ? PauseCircle : CloudUpload, 'text-slate-300', `${files(left)} to go. ${waiting || 'It goes on by itself.'}`];
  return (
    <div className="rounded-xl bg-white/5 p-3" role="status" data-testid="photo-backup-status">
      <p className="flex items-start gap-2 text-sm font-medium text-white">
        <Icon size={18} className={`mt-px shrink-0 ${tone} ${state.running ? 'motion-safe:animate-spin' : ''}`} aria-hidden />
        <span className="min-w-0 break-words">{text}</span>
      </p>
      {Boolean(state.saved) && (
        <p className="mt-1 break-words pl-7 text-xs text-slate-400">
          {files(state.saved ?? 0)} in your Nextcloud.
          {state.lastSavedAt ? ` Last one ${new Date(state.lastSavedAt).toLocaleString([], { weekday: 'short', hour: 'numeric', minute: '2-digit' })}.` : ''}
        </p>
      )}
      {Boolean(state.refused) && (
        <p className="mt-1 pl-7 text-xs text-amber-300">{files(state.refused ?? 0)} could not be taken, most likely too large.</p>
      )}
    </div>
  );
}

function Row({ title, text, on, busy, onChange }: { title: string; text?: string; on: boolean; busy: boolean; onChange: (on: boolean) => void }) {
  return (
    <div className="flex min-h-11 items-center justify-between gap-3 py-1">
      <div className="min-w-0">
        <p className="break-words text-sm text-white">{title}</p>
        {text && <p className="text-xs text-slate-400">{text}</p>}
      </div>
      <Toggle checked={on} onChange={onChange} disabled={busy} ariaLabel={title} />
    </div>
  );
}

/**
 * Settings > This device, in the Android app: the phone's photos copied to one's own Nextcloud.
 * Never the family's account: what the family sees is shared photo by photo in Memories.
 */
export default function PhotoBackupPanel() {
  const available = photoBackupAvailable();
  const queryClient = useQueryClient();
  const { hash } = useLocation();
  const section = useRef<HTMLElement | null>(null);
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const { data: state } = useQuery({
    queryKey: KEY,
    queryFn: () => PhotoBackup.getState(),
    enabled: available,
    refetchInterval: (query) => (query.state.data?.running ? 2000 : 15_000),
  });
  const albums = useQuery({ queryKey: ['photo-backup-albums'], queryFn: () => PhotoBackup.listAlbums(), enabled: available && Boolean(state?.enabled) });
  const shown = Boolean(state);
  useEffect(() => {
    if (!shown || hash !== '#photo-backup') return;
    const el = section.current;
    if (!el) return;
    // Scroll the panel into the viewport inside the app shell's scrolling
    // <main>. <main> carries scroll-smooth, so `behavior: 'instant'` defeats
    // the CSS smooth scrolling and the panel is in place before the first
    // assertion. Moving <main>'s scrollTop directly as well covers the case
    // where scrollIntoView's nearest-scrollable-ancestor walk picks a
    // different container than the visible scroll region.
    // The panels above this one load their data asynchronously and grow
    // after this effect has run, which pushes the panel below the fold; the
    // deep link would then point at something nobody can see. So keep the
    // panel in view while the page is still settling, but stop for good once
    // the layout has been stable for a moment: a later refetch must never
    // yank a reader who has scrolled on back to this panel.
    let userScrolled = false;
    let settleTimer: ReturnType<typeof setTimeout> | undefined;
    let hardCapTimer: ReturnType<typeof setTimeout> | undefined;
    let observer: ResizeObserver | undefined;

    const cleanup = () => {
      clearTimeout(settleTimer);
      clearTimeout(hardCapTimer);
      observer?.disconnect();
      window.removeEventListener('wheel', onUserScroll);
      window.removeEventListener('touchstart', onUserScroll);
      window.removeEventListener('keydown', onUserScroll);
    };

    const onUserScroll = () => {
      userScrolled = true;
      cleanup();
    };

    const scrollInto = () => {
      const { top } = el.getBoundingClientRect();
      if (top >= 0 && top < window.innerHeight) return; // already in view
      el.scrollIntoView({ block: 'start', behavior: 'instant' });
    };

    const scheduleSettle = () => {
      clearTimeout(settleTimer);
      settleTimer = setTimeout(cleanup, 350);
    };

    scrollInto();
    scheduleSettle();
    hardCapTimer = setTimeout(cleanup, 2000);

    window.addEventListener('wheel', onUserScroll, { passive: true });
    window.addEventListener('touchstart', onUserScroll, { passive: true });
    window.addEventListener('keydown', onUserScroll);

    if (typeof ResizeObserver !== 'undefined') {
      const content = document.querySelector('main')?.firstElementChild;
      if (content) {
        observer = new ResizeObserver(() => {
          if (userScrolled) return;
          const { top } = el.getBoundingClientRect();
          if (top < 0 || top >= window.innerHeight) {
            scrollInto();
          }
          scheduleSettle();
        });
        observer.observe(content);
      }
    }

    return cleanup;
  }, [shown, hash]);

  if (!available || !state) return null;

  const change = async (what: () => Promise<PhotoBackupState>) => {
    setBusy(true);
    try {
      queryClient.setQueryData(KEY, await what());
      setAsking(false);
    } catch (error) {
      toast.error(errorText(error, 'That did not work'));
    } finally {
      setBusy(false);
    }
  };
  const backUpNow = async () => {
    try {
      await PhotoBackup.backUpNow();
      queryClient.setQueryData(KEY, { ...state, running: true, waiting: '' });
    } catch (error) {
      toast.error(errorText(error, 'The backup did not start'));
    }
  };
  const chosen = new Set(state.albums);
  const pick = (name: string, on: boolean) => {
    const next = on ? [...chosen, name] : [...chosen].filter((one) => one !== name);
    void change(() => PhotoBackup.choose({ albums: next }));
  };
  const button = 'min-h-11 rounded-xl px-4 text-sm font-semibold disabled:opacity-50';

  return (
    <section ref={section} id="photo-backup" className="glass-panel scroll-mt-4 space-y-3 rounded-2xl p-4" aria-labelledby="photo-backup-heading" data-testid="photo-backup-panel">
      <div className="flex items-start justify-between gap-3 px-1">
        <div className="min-w-0">
          <h2 id="photo-backup-heading" className="flex items-center gap-2 text-sm font-semibold uppercase tracking-wider text-slate-400">
            <CloudUpload size={16} className="shrink-0 text-purple-400" aria-hidden /> Photo backup
          </h2>
          <p className="mt-1 text-xs text-slate-400">
            Copies this phone's photos to your own Nextcloud. Only you see them until you share one in Memories. Nothing is ever deleted from the phone.
          </p>
        </div>
        <Toggle checked={state.enabled} disabled={busy} ariaLabel="Photo backup" testId="photo-backup-toggle"
          onChange={(on) => (on ? setAsking(true) : void change(() => PhotoBackup.switchOff()))} />
      </div>

      {state.otherPerson && (
        <p className="rounded-xl bg-white/5 p-3 text-xs text-slate-300">
          Somebody else backs up their photos from this device. If you switch yours on, theirs stops here.
        </p>
      )}

      {asking && !state.enabled && (
        <div ref={(node) => node?.scrollIntoView?.({ block: 'center' })} className="space-y-2 rounded-xl bg-white/5 p-3" data-testid="photo-backup-first">
          <p className="text-sm font-medium text-white">What should be saved?</p>
          <div className="flex flex-wrap gap-2">
            <button type="button" disabled={busy} onClick={() => void change(() => PhotoBackup.switchOn({ olderToo: true }))} className={`${button} bg-purple-600 text-white`}>
              Everything on this phone
            </button>
            <button type="button" disabled={busy} onClick={() => void change(() => PhotoBackup.switchOn({ olderToo: false }))} className={`${button} bg-white/10 text-white`}>
              Only new photos
            </button>
            <button type="button" disabled={busy} onClick={() => setAsking(false)} className={`${button} text-slate-300`}>Cancel</button>
          </div>
        </div>
      )}

      {state.enabled && (
        <>
          <Status state={state} />
          {state.onlySelected && (
            <div className="space-y-2 rounded-xl bg-amber-500/10 p-3" data-testid="photo-backup-partial">
              <p className="text-xs text-amber-200">Android shows Jarvis only the photos you picked, so new ones are missed.</p>
              <button type="button" disabled={busy} onClick={() => void change(() => PhotoBackup.switchOn({}))} className={`${button} bg-white/10 text-white`}>Allow all photos</button>
            </div>
          )}
          <div className="flex flex-wrap gap-2">
            <button type="button" disabled={busy || state.running} onClick={() => void backUpNow()} className={`${button} bg-white/10 text-white`} data-testid="photo-backup-now">Back up now</button>
            <button type="button" disabled={busy} onClick={() => void change(() => PhotoBackup.pause({ hours: state.waiting === 'paused' ? 0 : 24 }))} className={`${button} text-slate-300`}>
              {state.waiting === 'paused' ? 'Go on' : 'Pause for a day'}
            </button>
          </div>
          <div className="px-1">
            <Row title="Only on Wi-Fi" on={state.wifiOnly !== false} busy={busy} onChange={(on) => void change(() => PhotoBackup.choose({ wifiOnly: on }))} />
            <Row title="Only while charging" on={state.chargingOnly === true} busy={busy} onChange={(on) => void change(() => PhotoBackup.choose({ chargingOnly: on }))} />
            <Row title="Videos too" on={state.videosToo === true} busy={busy} onChange={(on) => void change(() => PhotoBackup.choose({ videosToo: on }))} />
            <Row title="Older photos too" text="Everything already on this phone, not only new ones" on={state.olderToo !== false} busy={busy} onChange={(on) => void change(() => PhotoBackup.choose({ olderToo: on }))} />
          </div>
          {Boolean(albums.data?.albums.length) && (
            <details className="group rounded-xl bg-white/5 px-3" data-testid="photo-backup-albums">
              <summary className="flex min-h-11 cursor-pointer list-none items-center justify-between gap-3 text-sm font-medium text-white">
                <span>Albums: {chosen.size} chosen</span>
                <ChevronDown size={18} className="shrink-0 text-slate-400 transition-transform group-open:rotate-180" aria-hidden />
              </summary>
              <div className="pb-2">
                {albums.data?.albums.map((album) => (
                  <Row key={album.name} title={album.name} text={files(album.count)} on={chosen.has(album.name)} busy={busy} onChange={(on) => pick(album.name, on)} />
                ))}
              </div>
            </details>
          )}
        </>
      )}
    </section>
  );
}
