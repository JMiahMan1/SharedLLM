import { useCallback, useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import { Loader2, Tv, X, Cast } from 'lucide-react';
import toast from 'react-hot-toast';
import { useOptionalWebPlayer } from '../../../context/webPlayerContext';
import { apiClient } from '../../../services/api';
import { useReducedMotion } from 'framer-motion';

interface TVScreen {
  id: string;
  name: string;
  platform: string;
  state: string;
  display: 'web' | 'video' | 'none';
  methods: string[];
  method_labels: string[];
  source: string;
}

export default function KaraokeCastSheet({
  open,
  onClose,
  queueId,
  trackUri,
}: {
  open: boolean;
  onClose: () => void;
  queueId: string;
  trackUri: string;
}) {
  const player = useOptionalWebPlayer();
  const reduceMotion = useReducedMotion();
  const [screens, setScreens] = useState<TVScreen[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [casting, setCasting] = useState<string | null>(null);
  const requestSeq = useRef(0);

  const loadScreens = useCallback(async () => {
    const seq = ++requestSeq.current;
    setLoading(true);
    setError(null);
    try {
      const resp = await apiClient.get('/api/karaoke/tvs', { params: { refresh: 'true' }, timeout: 20_000 });
      if (seq !== requestSeq.current) return;
      const result = resp.data;
      if (result?.success && result?.tvs) {
        setScreens(result.tvs);
      } else {
        setError(result?.error || 'Failed to load TV screens');
      }
    } catch (err) {
      if (seq !== requestSeq.current) return;
      setError('Could not discover TV screens');
      console.error('[KaraokeCastSheet] Load screens error:', err);
    } finally {
      if (seq === requestSeq.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    queueMicrotask(() => {
      void loadScreens();
    });
  }, [open, loadScreens]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.stopPropagation();
        onClose();
      }
    };
    document.addEventListener('keydown', onKey, true);
    return () => document.removeEventListener('keydown', onKey, true);
  }, [open, onClose]);

  const castToScreen = async (screen: TVScreen) => {
    if (!queueId) return;
    setCasting(screen.id);
    try {
      await apiClient.post('/api/karaoke/cast', {
        screen_id: screen.id,
        queue_id: queueId,
        track_uri: trackUri,
      }, { timeout: 90_000 });
      toast.success(`Karaoke cast to ${screen.name}`);
      onClose();
    } catch (err) {
      toast.error(`Failed to cast to ${screen.name}`);
      console.error('[KaraokeCastSheet] Cast error:', err);
    } finally {
      setCasting(null);
    }
  };

  const webScreens = screens.filter(s => s.display === 'web');
  const videoScreens = screens.filter(s => s.display === 'video');

  if (!open || !player) return null;

  return (
    <AnimatePresence>
      <motion.div
        className="fixed inset-0 z-[70] flex items-end justify-center bg-black/60 sm:items-center sm:p-6"
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        exit={{ opacity: 0 }}
        transition={{ duration: reduceMotion ? 0 : 0.18 }}
        onClick={onClose}
      >
        <motion.div
          role="dialog"
          aria-modal="true"
          aria-label="Cast Karaoke"
          data-testid="karaoke-cast-sheet"
          data-reduced-motion={reduceMotion ? 'true' : 'false'}
          onClick={(event) => event.stopPropagation()}
          initial={{ y: reduceMotion ? 0 : 48, opacity: reduceMotion ? 0 : 1 }}
          animate={{ y: 0, opacity: 1 }}
          exit={{ y: reduceMotion ? 0 : 48, opacity: 0 }}
          transition={reduceMotion ? { duration: 0 } : { type: 'spring', stiffness: 400, damping: 40 }}
          className="flex max-h-[88dvh] w-full max-w-lg flex-col overflow-hidden rounded-t-3xl border border-white/10 bg-slate-900/95 shadow-2xl shadow-black/60 backdrop-blur-xl safe-area-bottom sm:max-w-xl sm:rounded-3xl"
        >
          <header className="flex items-center justify-between border-b border-white/10 px-4 py-2">
            <div className="flex items-center gap-2">
              <Tv size={17} className="text-sky-400" aria-hidden />
              <h2 className="text-base font-semibold text-white">Cast Karaoke</h2>
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close karaoke cast"
              className="flex min-h-11 min-w-11 items-center justify-center rounded-xl text-slate-400 hover:bg-white/10 hover:text-white"
            >
              <X size={19} />
            </button>
          </header>

          <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">
            {loading && screens.length === 0 ? (
              <div className="flex items-center justify-center gap-2 py-8 text-sm text-slate-400" role="status">
                <Loader2 size={16} className="animate-spin" aria-hidden />Discovering TV screens...
              </div>
            ) : null}

            {error ? (
              <p className="mb-3 rounded-xl border border-[var(--color-border-mid)] bg-[var(--site-card-bg)] px-3 py-2 text-xs text-[var(--site-text)]">
                {error}
              </p>
            ) : null}

            {screens.length === 0 && !loading ? (
              <div className="py-8 text-center">
                <Tv className="text-4xl text-slate-500 mx-auto mb-3" aria-hidden />
                <p className="text-white mb-1">No TV screens found</p>
                <p className="text-sm text-slate-400 max-w-md mx-auto">
                  Make sure your TVs are powered on and connected to the network.
                  Chromecast, LG webOS, Samsung Tizen, Android TV, and Roku devices are supported.
                </p>
              </div>
            ) : (
              <>
                {webScreens.length > 0 && (
                  <section aria-label="Live page TVs">
                    <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-[0.16em] text-slate-500">Live Page (Best Quality)</h3>
                    <div className="space-y-2">
                      {webScreens.map((screen) => (
                        <div
                          key={screen.id}
                          className="flex items-center gap-3 rounded-xl border border-white/10 bg-white/5 p-3"
                        >
                          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-white/5 text-slate-300">
                            <Tv size={19} aria-hidden />
                          </span>
                          <div className="min-w-0 flex-1">
                            <p className="truncate text-sm font-medium text-white">{screen.name}</p>
                            <p className="truncate text-xs text-slate-400">
                              {screen.method_labels.join(', ')} - {screen.platform}
                            </p>
                          </div>
                          <span className="h-2 w-2 shrink-0 rounded-full bg-emerald-400" aria-hidden />
                          <button
                            type="button"
                            onClick={() => castToScreen(screen)}
                            disabled={casting !== null}
                            aria-label={casting === screen.id ? `Casting to ${screen.name}...` : `Cast karaoke to ${screen.name}`}
                            className={`flex min-h-11 items-center gap-1 rounded-lg px-2.5 text-xs font-semibold transition ${
                              casting === screen.id
                                ? 'bg-sky-500/20 text-sky-400'
                                : 'bg-[var(--site-accent-soft)] text-[var(--media-accent,var(--site-accent-text))] hover:bg-[var(--site-accent-hover)]'
                            } disabled:opacity-40`}
                          >
                            {casting === screen.id ? (
                              <Loader2 size={13} className="animate-spin" aria-hidden />
                            ) : (
                              <Cast size={13} aria-hidden />
                            )}
                            {casting === screen.id ? 'Casting...' : 'Cast Here'}
                          </button>
                        </div>
                      ))}
                    </div>
                  </section>
                )}

                {videoScreens.length > 0 && (
                  <section aria-label="Video Stream TVs">
                    <h3 className="mb-2 mt-4 text-[11px] font-semibold uppercase tracking-[0.16em] text-slate-500">Video Stream (Roku, DLNA)</h3>
                    <div className="space-y-2">
                      {videoScreens.map((screen) => (
                        <div
                          key={screen.id}
                          className="flex items-center gap-3 rounded-xl border border-white/10 bg-white/5 p-3"
                        >
                          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-white/5 text-slate-300">
                            <Tv size={19} aria-hidden />
                          </span>
                          <div className="min-w-0 flex-1">
                            <p className="truncate text-sm font-medium text-white">{screen.name}</p>
                            <p className="truncate text-xs text-slate-400">
                              {screen.method_labels.join(', ')} - {screen.platform}
                            </p>
                          </div>
                          <span className="h-2 w-2 shrink-0 rounded-full bg-[var(--media-accent)]" aria-hidden />
                          <button
                            type="button"
                            onClick={() => castToScreen(screen)}
                            disabled={casting !== null}
                            aria-label={casting === screen.id ? `Casting to ${screen.name}...` : `Cast karaoke to ${screen.name}`}
                            className={`flex min-h-11 items-center gap-1 rounded-lg px-2.5 text-xs font-semibold transition ${
                              casting === screen.id
                                ? 'bg-sky-500/20 text-sky-400'
                                : 'bg-[var(--media-accent)]/20 text-[var(--media-accent)] hover:bg-[var(--media-accent)]/30'
                            } disabled:opacity-40`}
                          >
                            {casting === screen.id ? (
                              <Loader2 size={13} className="animate-spin" aria-hidden />
                            ) : (
                              <Cast size={13} aria-hidden />
                            )}
                            {casting === screen.id ? 'Casting...' : 'Cast Video'}
                          </button>
                        </div>
                      ))}
                    </div>
                  </section>
                )}
              </>
            )}

            {screens.length > 0 && (
              <p className="mt-4 text-center text-[11px] text-slate-500">
                Live page TVs show the interactive karaoke UI. Video stream TVs show a rendered video of the lyrics.
              </p>
            )}
          </div>
        </motion.div>
      </motion.div>
    </AnimatePresence>
  );
}