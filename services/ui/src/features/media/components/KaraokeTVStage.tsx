import { useCallback, useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Music, Mic, ListMusic, SkipBack, SkipForward, Play, Pause, Shuffle, Repeat, Repeat1 } from 'lucide-react';
import { apiClient } from '../../../services/api';
import { proxiedImage } from '../../../lib/mediaImage';
import { useMediaToken } from '../../../lib/mediaToken';

interface Track {
  uri: string;
  name: string;
  artist: string;
  album: string;
  duration: number;
  image: string | null;
  favorite: boolean;
}

interface LyricsLine {
  time: number;
  text: string;
}

interface KaraokeState {
  queue: Track[];
  currentIndex: number;
  currentTrack: Track | null;
  isPlaying: boolean;
  position: number;
  duration: number;
  volume: number;
  muted: boolean;
  shuffle: boolean;
  repeat: 'off' | 'all' | 'one';
  lyrics: LyricsLine[];
  lyricsSynced: boolean;
}

function parseQueueParams(searchParams: URLSearchParams): { queueId: string; trackUri: string } {
  return {
    queueId: searchParams.get('queue') || '',
    trackUri: searchParams.get('track') || '',
  };
}

export default function KaraokeTVStage() {
  const [searchParams] = useSearchParams();
  const { queueId, trackUri } = parseQueueParams(searchParams);
  const [state, setState] = useState<KaraokeState>({
    queue: [],
    currentIndex: -1,
    currentTrack: null,
    isPlaying: false,
    position: 0,
    duration: 0,
    volume: 1,
    muted: false,
    shuffle: false,
    repeat: 'off',
    lyrics: [],
    lyricsSynced: false,
  });
  const [loading, setLoading] = useState(() => Boolean(queueId));
  const [error, setError] = useState<string | null>(() => (queueId ? null : 'No queue ID provided'));
  const stateRef = useRef(state);
  useEffect(() => {
    stateRef.current = state;
  }, [state]);

  useMediaToken();

  const loadLyrics = useCallback(async (uri: string) => {
    setState(prev => ({ ...prev, lyrics: [], lyricsSynced: false }));
    try {
      const resp = await apiClient.post('/api/karaoke/lyrics', { track_uri: uri }, { timeout: 10_000 });
      const result = resp.data;
      if (result?.lyrics?.length) {
        setState(prev => ({
          ...prev,
          lyrics: result.lyrics,
          lyricsSynced: result.synced || false,
        }));
      }
    } catch (err) {
      console.warn('[KaraokeTVStage] Lyrics not available:', err);
    }
  }, []);

  // Load queue and current track
  useEffect(() => {
    if (!queueId) return;

    let cancelled = false;

    async function loadQueue() {
      try {
        const resp = await apiClient.post('/api/karaoke/queue', { queue_id: queueId }, { timeout: 15_000 });
        if (cancelled) return;
        const result = resp.data;

        // Parse queue items from MA response
        interface RawQueueItem {
          queue_item_id?: string;
          name?: string;
          duration?: number;
          media_item?: {
            uri?: string;
            name?: string;
            artists?: Array<{ name?: string }>;
            artist?: string;
            album?: { name?: string };
            duration?: number;
            image?: { path?: string } | string | null;
            favorite?: boolean;
          };
        }
        const items: RawQueueItem[] = result?.result || result?.items || [];
        const tracks: Track[] = items.map((item) => {
          const media = item.media_item ?? {};
          const rawImg = media.image;
          return {
            uri: media.uri || item.queue_item_id || '',
            name: media.name || item.name || 'Unknown Track',
            artist: media.artists?.[0]?.name || media.artist || 'Unknown Artist',
            album: media.album?.name || '',
            duration: media.duration || item.duration || 0,
            image: typeof rawImg === 'string' ? rawImg : rawImg?.path || null,
            favorite: media.favorite || false,
          };
        });

        // Find current track index
        let currentIndex = -1;
        if (trackUri) {
          currentIndex = tracks.findIndex(t => t.uri === trackUri);
        }
        if (currentIndex === -1 && tracks.length > 0) {
          currentIndex = 0; // Default to first track
        }

        setState(prev => ({
          ...prev,
          queue: tracks,
          currentIndex,
          currentTrack: currentIndex >= 0 ? tracks[currentIndex] : null,
        }));

        // Load lyrics for current track
        if (currentIndex >= 0) {
          await loadLyrics(tracks[currentIndex].uri);
        }
      } catch (err) {
        if (!cancelled) {
          setError('Failed to load queue');
          console.error('[KaraokeTVStage] Load queue error:', err);
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    loadQueue();
    return () => { cancelled = true; };
  }, [queueId, trackUri, loadLyrics]);

  const currentTrack = state.currentTrack;
  const progress = state.duration > 0 ? (state.position / state.duration) * 100 : 0;

  const formatTime = (seconds: number) => {
    const mins = Math.floor(seconds / 60);
    const secs = Math.floor(seconds % 60);
    return `${mins}:${secs.toString().padStart(2, '0')}`;
  };

  const getCurrentLyric = () => {
    if (!state.lyricsSynced || state.lyrics.length === 0) return null;
    return state.lyrics
      .filter(line => line.time <= state.position)
      .pop() || null;
  };

  const getNextLyrics = (count: number = 3) => {
    if (!state.lyricsSynced || state.lyrics.length === 0) return [];
    const currentIdx = state.lyrics.findIndex(line => line.time > state.position);
    if (currentIdx === -1) return [];
    return state.lyrics.slice(currentIdx, currentIdx + count);
  };

  const handlePlayPause = async () => {
    if (!queueId || !currentTrack) return;
    try {
      await apiClient.post('/execute/mass/command', {
        command: state.isPlaying ? 'player_queues/pause' : 'player_queues/play',
        args: { queue_id: queueId },
      }, { timeout: 10_000 });
      setState(prev => ({ ...prev, isPlaying: !prev.isPlaying }));
    } catch (err) {
      console.error('[KaraokeTVStage] Play/pause error:', err);
    }
  };

  const handleNext = async () => {
    if (!queueId) return;
    try {
      await apiClient.post('/execute/mass/command', {
        command: 'player_queues/next',
        args: { queue_id: queueId },
      }, { timeout: 10_000 });
    } catch (err) {
      console.error('[KaraokeTVStage] Next error:', err);
    }
  };

  const handlePrevious = async () => {
    if (!queueId) return;
    try {
      await apiClient.post('/execute/mass/command', {
        command: 'player_queues/previous',
        args: { queue_id: queueId },
      }, { timeout: 10_000 });
    } catch (err) {
      console.error('[KaraokeTVStage] Previous error:', err);
    }
  };

  const handleShuffle = async () => {
    if (!queueId) return;
    try {
      await apiClient.post('/execute/mass/command', {
        command: 'player_queues/shuffle',
        args: { queue_id: queueId, enabled: !state.shuffle },
      }, { timeout: 10_000 });
      setState(prev => ({ ...prev, shuffle: !prev.shuffle }));
    } catch (err) {
      console.error('[KaraokeTVStage] Shuffle error:', err);
    }
  };

  const handleRepeat = async () => {
    if (!queueId) return;
    const nextRepeat = state.repeat === 'off' ? 'all' : state.repeat === 'all' ? 'one' : 'off';
    try {
      await apiClient.post('/execute/mass/command', {
        command: 'player_queues/repeat',
        args: { queue_id: queueId, mode: nextRepeat },
      }, { timeout: 10_000 });
      setState(prev => ({ ...prev, repeat: nextRepeat }));
    } catch (err) {
      console.error('[KaraokeTVStage] Repeat error:', err);
    }
  };

  const handleTrackSelect = async (index: number) => {
    if (!queueId || index < 0 || index >= state.queue.length) return;
    try {
      await apiClient.post('/execute/mass/command', {
        command: 'player_queues/play_item',
        args: { queue_id: queueId, index },
      }, { timeout: 10_000 });
      setState(prev => ({ ...prev, currentIndex: index, currentTrack: prev.queue[index] }));
      await loadLyrics(state.queue[index].uri);
    } catch (err) {
      console.error('[KaraokeTVStage] Track select error:', err);
    }
  };

  // Poll for playback state
  useEffect(() => {
    if (!queueId) return;
    let cancelled = false;

    async function poll() {
      try {
        const resp = await apiClient.post('/execute/mass/command', {
          command: 'player_queues/get',
          args: { queue_id: queueId },
        }, { timeout: 10_000 });
        if (cancelled) return;
        const result = resp.data;

        const queue = result?.result || result;
        const currentIdx = queue?.current_index ?? 0;
        const isPlaying = queue?.state === 'playing';
        const position = queue?.elapsed_seconds || 0;
        const duration = queue?.duration || 0;
        const volume = queue?.volume_level ?? 1;
        const muted = queue?.muted || false;
        const shuffle = queue?.shuffle ?? false;
        const repeat = queue?.repeat || 'off';

        // Capture previous state for track change detection
        const prevQueue = stateRef.current.queue;
        const prevCurrentTrack = stateRef.current.currentTrack;

        setState(prev => ({
          ...prev,
          currentIndex: currentIdx,
          currentTrack: currentIdx >= 0 && currentIdx < prev.queue.length ? prev.queue[currentIdx] : prev.currentTrack,
          isPlaying,
          position,
          duration,
          volume,
          muted,
          shuffle,
          repeat,
        }));

        // Load lyrics if track changed
        if (currentIdx >= 0 && currentIdx < prevQueue.length && prevCurrentTrack?.uri !== prevQueue[currentIdx].uri) {
          await loadLyrics(prevQueue[currentIdx].uri);
        }
      } catch (err) {
        console.warn('[KaraokeTVStage] Poll error:', err);
      }
    }

    poll();
    const interval = setInterval(poll, 3000);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [queueId, loadLyrics]);

  if (loading) {
    return (
      <div className="fixed inset-0 bg-black flex items-center justify-center" role="status" aria-label="Loading karaoke">
        <div className="flex flex-col items-center gap-4 text-white">
          <Music className="animate-spin text-6xl text-sky-400" />
          <p className="text-xl font-medium">Loading karaoke...</p>
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="fixed inset-0 bg-black flex items-center justify-center p-8" role="alert">
        <div className="text-center text-white max-w-md">
          <Music className="text-6xl text-rose-400 mx-auto mb-4" />
          <h1 className="text-2xl font-bold mb-2">Karaoke Unavailable</h1>
          <p className="text-slate-300">{error}</p>
          <p className="text-xs text-slate-500 mt-4">Make sure Music Assistant is configured and a queue is selected.</p>
        </div>
      </div>
    );
  }

  if (!currentTrack) {
    return (
      <div className="fixed inset-0 bg-black flex items-center justify-center p-8" role="status">
        <div className="text-center text-white">
          <Music className="text-6xl text-slate-500 mx-auto mb-4" />
          <h1 className="text-2xl font-bold mb-2">No Track Selected</h1>
          <p className="text-slate-300">Start playing music from the Media page, then cast karaoke to this screen.</p>
        </div>
      </div>
    );
  }

  const currentLyric = getCurrentLyric();
  const nextLyrics = getNextLyrics();

  return (
    <div className="fixed inset-0 bg-black overflow-hidden" role="application" aria-label="Karaoke TV Stage">
      {/* Background with album art */}
      <div className="absolute inset-0" aria-hidden="true">
        {currentTrack.image ? (
          <>
            {proxiedImage(currentTrack.image, 1920) && (
              <img
                src={proxiedImage(currentTrack.image, 1920)!}
                alt=""
                className="w-full h-full object-cover opacity-30"
              />
            )}
          </>
        ) : (
          <div className="w-full h-full bg-gradient-to-br from-slate-900 via-[var(--media-accent)]/20 to-slate-900" />
        )}
        <div className="absolute inset-0 bg-gradient-to-t from-black/80 via-black/40 to-transparent" />
      </div>

      {/* Main content */}
      <div className="relative flex h-full flex-col">
        {/* Top: Queue indicator */}
        <div className="flex items-center justify-between px-8 py-4 pointer-events-none">
          <div className="flex items-center gap-2 text-white/80">
            <ListMusic className="text-2xl" aria-hidden />
            <span className="text-lg font-medium">
              Karaoke Queue - {state.queue.length} track{state.queue.length !== 1 ? 's' : ''}
            </span>
            {state.shuffle && (
              <span aria-label="Shuffle on">
                <Shuffle className="text-sky-400" />
              </span>
            )}
            {state.repeat !== 'off' && (
              <span aria-label={`Repeat ${state.repeat}`}>
                {state.repeat === 'one' ? <Repeat1 className="text-xl" /> : <Repeat className="text-xl" />}
              </span>
            )}
          </div>
          <div className="flex items-center gap-4 text-white/60 text-sm">
            <span>Vol: {Math.round(state.volume * 100)}%</span>
            {state.muted && <span className="text-rose-400">Muted</span>}
          </div>
        </div>

        {/* Center: Lyrics display */}
        <div className="flex-1 flex flex-col items-center justify-center px-8 pointer-events-none">
          {/* Current track info */}
          <div className="mb-8 text-center max-w-4xl">
            {currentTrack.image && proxiedImage(currentTrack.image, 400) ? (
              <img
                src={proxiedImage(currentTrack.image, 400)!}
                alt=""
                className="mx-auto w-64 h-64 rounded-xl shadow-2xl shadow-black/50 object-cover mb-4"
              />
            ) : (
              <div className="mx-auto w-64 h-64 rounded-xl shadow-2xl shadow-black/50 flex items-center justify-center mb-4 bg-gradient-to-br from-[var(--media-accent)]/30 to-slate-700">
                <Music className="text-6xl text-white/50" />
              </div>
            )}
            <h1 className="text-4xl md:text-6xl font-bold text-white mb-2 truncate">{currentTrack.name}</h1>
            <p className="text-xl md:text-2xl text-sky-300 mb-1">{currentTrack.artist}</p>
            {currentTrack.album && (
              <p className="text-lg text-white/60">{currentTrack.album}</p>
            )}
          </div>

          {/* Lyrics area */}
          <div className="flex-1 flex flex-col items-center justify-center min-h-[30vh] max-w-5xl">
            {state.lyricsSynced && state.lyrics.length > 0 ? (
              <>
                {/* Previous lyric (faded) */}
                {currentLyric && (
                  <p className="text-2xl md:text-3xl text-white/40 text-center mb-2 transition-opacity duration-300">
                    {currentLyric.text}
                  </p>
                )}

                {/* Current lyric (highlighted) - this would be the active line in synced lyrics */}
                <div className="text-3xl md:text-4xl lg:text-5xl font-bold text-white text-center mb-4 min-h-[1.5em] transition-all duration-300">
                  {currentLyric ? currentLyric.text : '♪ Instrumental ♪'}
                </div>

                {/* Upcoming lyrics */}
                <div className="flex flex-col items-center gap-1 text-white/50 text-lg">
                  {nextLyrics.map((line, i) => (
                    <p key={i} className="text-center transition-opacity duration-300" style={{ opacity: 1 - i * 0.2 }}>
                      {line.text}
                    </p>
                  ))}
                  {nextLyrics.length === 0 && (
                    <p className="text-center text-white/30 italic">♪ ♪ ♪</p>
                  )}
                </div>
              </>
            ) : state.lyrics.length > 0 ? (
              <div className="w-full max-w-3xl overflow-y-auto px-2 text-center" data-testid="karaoke-unsynced-lyrics">
                <p className="mb-4 text-sm font-medium uppercase tracking-wide text-sky-300/80">Lyrics</p>
                <div className="space-y-3">
                  {state.lyrics.map((line, i) => (
                    <p key={i} className="text-xl md:text-2xl text-white/85 leading-relaxed">
                      {line.text}
                    </p>
                  ))}
                </div>
              </div>
            ) : (
              // No synced lyrics available
              <div className="text-center text-white/60 space-y-4">
                <Mic className="text-6xl mx-auto mb-4 text-sky-400/50" />
                <p className="text-xl font-medium">Lyrics not available for this track</p>
                <p className="text-slate-400 max-w-md mx-auto">
                  Music Assistant doesn't provide lyrics metadata yet.
                  Connect an external lyrics provider in settings to enable karaoke lyrics.
                </p>
                <div className="mt-8 flex items-center justify-center gap-4 text-sm text-white/40">
                  <span>Position: {formatTime(state.position)} / {formatTime(state.duration)}</span>
                  <div className="w-64 h-2 bg-white/10 rounded-full overflow-hidden">
                    <div
                      className="h-full bg-sky-400 transition-all duration-300"
                      style={{ width: `${progress}%` }}
                    />
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>

        {/* Bottom: Transport controls */}
        <div className="flex items-center justify-center gap-6 px-8 py-8 pointer-events-auto" style={{ bottom: 0 }}>
          <button
            onClick={handleShuffle}
            aria-label={state.shuffle ? 'Shuffle on' : 'Shuffle off'}
            aria-pressed={state.shuffle}
            className={`flex items-center justify-center w-14 h-14 rounded-full transition-colors ${
              state.shuffle ? 'bg-sky-500/30 text-sky-400' : 'bg-white/10 text-white/60 hover:bg-white/20'
            }`}
          >
            <Shuffle size={22} />
          </button>

          <button
            onClick={handlePrevious}
            aria-label="Previous track"
            className="flex items-center justify-center w-14 h-14 rounded-full bg-white/10 text-white hover:bg-white/20 transition-colors"
          >
            <SkipBack size={26} />
          </button>

          <button
            onClick={handlePlayPause}
            aria-label={state.isPlaying ? 'Pause' : 'Play'}
            className="flex items-center justify-center w-20 h-20 rounded-full bg-white text-black shadow-2xl shadow-black/50 hover:scale-105 active:scale-95 transition-transform"
          >
            {state.isPlaying ? <Pause size={32} className="fill-current" /> : <Play size={32} className="ml-1 fill-current" />}
          </button>

          <button
            onClick={handleNext}
            aria-label="Next track"
            className="flex items-center justify-center w-14 h-14 rounded-full bg-white/10 text-white hover:bg-white/20 transition-colors"
          >
            <SkipForward size={26} />
          </button>

          <button
            onClick={handleRepeat}
            aria-label={`Repeat ${state.repeat}`}
            aria-pressed={state.repeat !== 'off'}
            className={`flex items-center justify-center w-14 h-14 rounded-full transition-colors ${
              state.repeat !== 'off' ? 'bg-sky-500/30 text-sky-400' : 'bg-white/10 text-white/60 hover:bg-white/20'
            }`}
          >
            {state.repeat === 'one' ? <Repeat1 size={22} /> : <Repeat size={22} />}
          </button>
        </div>

        {/* Queue sidebar (on wide screens) */}
        {state.queue.length > 1 && (
          <div className="absolute right-0 top-0 bottom-0 w-80 md:w-96 bg-black/90 backdrop-blur-xl border-l border-white/10 overflow-y-auto p-4 pointer-events-auto" aria-label="Queue">
            <h3 className="text-lg font-semibold text-white mb-4 flex items-center gap-2">
              <ListMusic size={20} /> Up Next
            </h3>
            <div className="space-y-2">
              {state.queue.map((track, index) => (
                <button
                  key={track.uri}
                  onClick={() => handleTrackSelect(index)}
                  className={`w-full flex items-center gap-3 p-3 rounded-xl text-left transition-colors ${
                    index === state.currentIndex
                      ? 'bg-sky-500/20 border border-sky-500/30'
                      : 'bg-white/5 hover:bg-white/10'
                  }`}
                  aria-current={index === state.currentIndex ? 'true' : 'false'}
                >
                  {track.image && proxiedImage(track.image, 64) ? (
                    <img
                      src={proxiedImage(track.image, 64)!}
                      alt=""
                      className="w-12 h-12 rounded-lg object-cover flex-shrink-0"
                    />
                  ) : (
                    <div className="w-12 h-12 rounded-lg bg-gradient-to-br from-[var(--media-accent)]/30 to-slate-700 flex items-center justify-center flex-shrink-0">
                      <Music size={20} className="text-white/50" />
                    </div>
                  )}
                  <div className="min-w-0 flex-1">
                    <p className="truncate font-medium text-white">{track.name}</p>
                    <p className="truncate text-sm text-white/60">{track.artist}</p>
                  </div>
                  {index === state.currentIndex && (
                    <span className="flex items-center gap-1 text-sky-400 text-sm font-medium">
                      <Music size={14} /> Now Playing
                    </span>
                  )}
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}