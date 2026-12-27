import { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Download, Mic, Play, RotateCcw, Square, Trash2, Upload } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../services/api';
import { useAudioRecorder } from '../../hooks/useAudioRecorder';
import { blobToBase64, blobToWav16kMono } from '../../lib/audioWav';
import { errorText } from '../../lib/errorText';
import {
  WAKE_VOICE_STYLES,
  WAKE_VOICE_STYLE_LABELS,
  WAKE_VOICE_TARGETS,
  wakeVoiceSummary,
  type WakeVoiceStyle,
} from '../../lib/wakeVoice';

const WAKE_VOICE_QUERY = ['wake-voice', 'summary'] as const;

/** One stored clip: play (fetched with the API key), download, delete. */
function ClipRow({ clip, onDeleted }: { clip: import('../../lib/wakeVoice').WakeVoiceClip; onDeleted: () => void }) {
  const [url, setUrl] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => () => { if (url) URL.revokeObjectURL(url); }, [url]);
  const load = async () => {
    setBusy(true);
    try {
      const blob = await api.wakeVoiceClipBlob(clip.url);
      if (url) URL.revokeObjectURL(url);
      setUrl(URL.createObjectURL(blob));
    } catch (err) {
      toast.error(`That clip could not be played: ${errorText(err, 'no reason given')}`);
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    if (!window.confirm('Delete this clip?')) return;
    try {
      await api.deleteWakeVoiceClip(clip);
      toast.success('Clip deleted');
      onDeleted();
    } catch (err) {
      toast.error(`That clip was not deleted: ${errorText(err, 'no reason given')}`);
    }
  };
  return (
    <li className="rounded-xl bg-white/5 p-2 text-xs text-slate-300" data-testid="wake-voice-clip-row">
      <div className="flex min-h-11 items-center gap-2">
        <button type="button" onClick={() => void load()} disabled={busy} className="flex min-h-11 min-w-11 items-center justify-center rounded-lg bg-white/10" aria-label="Play clip" data-testid="wake-voice-clip-play">
          <Play size={14} />
        </button>
        <span className="flex-1 min-w-0 break-words [overflow-wrap:anywhere]">
          {clip.seconds.toFixed(1)} s - {new Date(clip.created_at).toLocaleString()}
        </span>
        {url && (
          <a href={url} download={clip.filename} className="flex min-h-11 min-w-11 items-center justify-center rounded-lg bg-white/10" aria-label="Download clip" data-testid="wake-voice-clip-download">
            <Download size={14} />
          </a>
        )}
        <button type="button" onClick={() => void remove()} className="flex min-h-11 min-w-11 items-center justify-center rounded-lg text-rose-300" aria-label="Delete clip" data-testid="wake-voice-clip-delete">
          <Trash2 size={14} />
        </button>
      </div>
      {url && <audio autoPlay controls src={url} className="mt-1 w-full" data-testid="wake-voice-clip-audio" />}
    </li>
  );
}

function takeSeconds(style: WakeVoiceStyle): number {
  return style === 'household' ? 60 : 2.5;
}

function promptFor(style: WakeVoiceStyle): string {
  return style === 'household'
    ? 'Let the room be itself: talking, TV, play, no "Hey Jarvis".'
    : 'Say: Hey Jarvis';
}

/**
 * Settings > Voice > Wake word recordings: a parent or admin records a family
 * member's training clips, one guided take at a time, or a longer household
 * take that the gateway splits into 2 s negatives.
 *
 * The browser converts each take to 16 kHz mono 16-bit WAV before upload, so
 * nothing but the household's own training format reaches the server. The clips
 * never leave this server.
 */
export default function WakeVoiceRecorderPanel() {
  const queryClient = useQueryClient();
  const family = useQuery({ queryKey: ['family'], queryFn: () => api.getFamily(), staleTime: 60_000, retry: false });
  const summaryQuery = useQuery({
    queryKey: WAKE_VOICE_QUERY,
    queryFn: () => api.getWakeVoiceSummary(),
    staleTime: 15_000,
    retry: false,
  });
  const summary = summaryQuery.data ?? wakeVoiceSummary({});
  const people = useMemo(
    () => (family.data ?? []).filter((member) => member && member.username),
    [family.data],
  );
  const [person, setPerson] = useState('');
  const [style, setStyle] = useState<WakeVoiceStyle>('normal');
  const selectedPerson = person || people[0]?.username || '';
  const [take, setTake] = useState<{ url: string; audio_b64: string; bytes: number } | null>(null);
  const [converting, setConverting] = useState(false);
  const [saving, setSaving] = useState(false);
  const takeUrl = useRef<string | null>(null);

  useEffect(
    () => () => {
      if (takeUrl.current) URL.revokeObjectURL(takeUrl.current);
    },
    [],
  );

  const clearTake = () => {
    if (takeUrl.current) URL.revokeObjectURL(takeUrl.current);
    takeUrl.current = null;
    setTake(null);
  };

  const recorder = useAudioRecorder({
    onError: (reason) => {
      toast.error(
        reason === 'denied'
          ? 'The microphone was refused. Allow it, then try again.'
          : reason === 'empty'
            ? 'That take was empty. Try again a little closer to the phone.'
            : 'This browser cannot record audio.',
      );
    },
    onRecorded: async (blob) => {
      setConverting(true);
      try {
        const wav = await blobToWav16kMono(blob);
        const audio_b64 = await blobToBase64(wav);
        if (takeUrl.current) URL.revokeObjectURL(takeUrl.current);
        const url = URL.createObjectURL(wav);
        takeUrl.current = url;
        setTake({ url, audio_b64, bytes: wav.size });
      } catch (err) {
        toast.error(`That take could not be converted: ${errorText(err, 'the browser could not read it')}`);
      } finally {
        setConverting(false);
      }
    },
  });

  const clipPerson = style === 'household' ? 'household' : selectedPerson;
  const clipsQuery = useQuery({
    queryKey: ['wake-voice', 'clips', clipPerson, style],
    queryFn: () => api.listWakeVoiceClips(clipPerson, style),
    enabled: Boolean(clipPerson),
    staleTime: 10_000,
    retry: false,
  });
  const counts = summary.counts[clipPerson] ?? {};
  const householdSeconds = summary.seconds.household ?? 0;

  const keep = async () => {
    if (!take || (!selectedPerson && style !== 'household')) return;
    setSaving(true);
    try {
      await api.addWakeVoiceRecording({
        person: style === 'household' ? 'household' : selectedPerson,
        style,
        audio_b64: take.audio_b64,
        room: '',
        device: 'browser',
      });
      clearTake();
      await queryClient.invalidateQueries({ queryKey: WAKE_VOICE_QUERY });
      await queryClient.invalidateQueries({ queryKey: ['wake-voice', 'clips', clipPerson, style] });
      toast.success(style === 'household' ? 'Household take kept' : 'Recording kept');
    } catch (err) {
      toast.error(`That take was not saved: ${errorText(err, 'no reason given')}`);
    } finally {
      setSaving(false);
    }
  };

  const removePerson = async () => {
    const who = style === 'household' ? 'household' : selectedPerson;
    if (!who) return;
    if (!window.confirm(style === 'household'
      ? 'Delete every household sound clip?'
      : `Delete every wake-word recording for ${who}?`)) return;
    try {
      const removed = await api.deleteWakeVoicePerson(who);
      await queryClient.invalidateQueries({ queryKey: WAKE_VOICE_QUERY });
      toast.success(`${removed} clip${removed === 1 ? '' : 's'} deleted`);
    } catch (err) {
      toast.error(`Nothing was deleted: ${errorText(err, 'no reason given')}`);
    }
  };

  const label = WAKE_VOICE_STYLE_LABELS[style];
  const target = style === 'household' ? WAKE_VOICE_TARGETS.household : WAKE_VOICE_TARGETS[style];
  const done = style === 'household' ? Math.round(householdSeconds) : (counts[style] ?? 0);
  const householdMode = style === 'household';

  return (
    <section className="glass-panel space-y-3 rounded-2xl p-4" aria-labelledby="wake-voice-recorder-heading" data-testid="wake-voice-recorder">
      <div className="px-1">
        <h2 id="wake-voice-recorder-heading" className="flex items-center gap-2 text-sm font-semibold uppercase tracking-wider text-slate-400">
          <Mic size={16} className="text-purple-400" />
          Wake word recordings
        </h2>
        <p className="mt-1 text-xs text-slate-500">
          Short training clips for one family member at a time. They stay on this household server and are never
          sent to an online service, logged, or used in feeds.
        </p>
      </div>

      <div className="grid gap-2 sm:grid-cols-2">
        <label className="text-xs text-slate-400">
          Person
          <select
            className="glass-input mt-1 min-h-11 w-full px-3 text-base"
            value={selectedPerson}
            onChange={(event) => {
              setPerson(event.target.value);
              clearTake();
            }}
            disabled={householdMode || !people.length}
            data-testid="wake-voice-person"
          >
            {!people.length && <option value="">No family members loaded</option>}
            {people.map((member) => (
              <option key={member.username} value={member.username}>
                {member.display_name || member.username}{member.is_minor ? ' (child)' : ''}
              </option>
            ))}
          </select>
        </label>
        <label className="text-xs text-slate-400">
          Style
          <select
            className="glass-input mt-1 min-h-11 w-full px-3 text-base"
            value={style}
            onChange={(event) => {
              setStyle(event.target.value as WakeVoiceStyle);
              clearTake();
            }}
            data-testid="wake-voice-style"
          >
            {WAKE_VOICE_STYLES.map((value) => (
              <option key={value} value={value}>{WAKE_VOICE_STYLE_LABELS[value].title}</option>
            ))}
          </select>
        </label>
      </div>

      <p className="rounded-xl bg-white/5 p-3 text-xs text-slate-300" data-testid="wake-voice-hint">
        {label.hint}
      </p>

      <div className="flex flex-wrap items-center gap-2 text-xs" data-testid="wake-voice-count">
        <span className="rounded-full bg-purple-500/20 px-3 py-1 font-medium text-purple-200">
          {householdMode ? `${done} s of ${target} s` : `${done} / ${target}`}
        </span>
        <span className="text-slate-500">{label.title}</span>
        {householdMode && <span className="text-slate-500">Each take is split into 2 s clips.</span>}
      </div>

      {!take && (
        <div className="space-y-2">
          <p className="text-center text-base font-medium text-white" data-testid="wake-voice-prompt">{promptFor(style)}</p>
          <button
            type="button"
            onClick={() => void recorder.start(takeSeconds(style))}
            disabled={recorder.recording || converting || (!selectedPerson && !householdMode)}
            className="flex min-h-14 w-full items-center justify-center gap-2 rounded-2xl bg-purple-600 text-base font-semibold text-white disabled:opacity-50"
            data-testid="wake-voice-record"
          >
            {recorder.recording ? <Square size={20} /> : <Mic size={22} />}
            {recorder.recording
              ? `Recording... ${recorder.secondsLeft}s`
              : householdMode ? 'Record household sounds' : 'Record'}
          </button>
          {recorder.recording && (
            <button
              type="button"
              onClick={recorder.stop}
              className="min-h-11 w-full rounded-xl bg-white/10 text-sm text-white"
              data-testid="wake-voice-stop"
            >
              Stop now
            </button>
          )}
          {converting && <p className="text-center text-xs text-slate-400">Converting to 16 kHz WAV...</p>}
        </div>
      )}

      {take && (
        <div className="space-y-2" data-testid="wake-voice-take">
          <audio controls src={take.url} className="w-full" data-testid="wake-voice-playback" />
          <p className="text-center text-xs text-slate-500">{(take.bytes / 1024).toFixed(0)} KB - 16 kHz mono WAV</p>
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              onClick={() => void keep()}
              disabled={saving}
              className="flex min-h-11 items-center justify-center gap-2 rounded-xl bg-emerald-600 text-sm font-medium text-white disabled:opacity-50"
              data-testid="wake-voice-keep"
            >
              <Upload size={16} /> {saving ? 'Saving...' : 'Keep'}
            </button>
            <button
              type="button"
              onClick={() => {
                clearTake();
                void recorder.start(takeSeconds(style));
              }}
              className="flex min-h-11 items-center justify-center gap-2 rounded-xl bg-white/10 text-sm text-white"
              data-testid="wake-voice-retake"
            >
              <RotateCcw size={16} /> Retake
            </button>
          </div>
          <button
            type="button"
            onClick={clearTake}
            className="min-h-11 w-full rounded-xl text-xs text-slate-400"
            data-testid="wake-voice-discard"
          >
            Discard this take
          </button>
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/10 pt-2 text-xs text-slate-500">
        <span className="flex items-center gap-1"><Play size={12} /> {Object.values(counts).reduce((a, b) => a + b, 0)} clips for {householdMode ? 'the household' : selectedPerson || 'this person'}</span>
        <button
          type="button"
          onClick={() => void removePerson()}
          className="flex min-h-11 items-center gap-1 rounded-lg px-2 text-rose-300 hover:bg-rose-500/10"
          data-testid="wake-voice-delete-person"
        >
          <Trash2 size={14} /> Delete all
        </button>
      </div>

      {Boolean(clipsQuery.data?.length) && (
        <div className="space-y-2 border-t border-white/10 pt-2">
          <p className="px-1 text-xs font-medium uppercase tracking-wider text-slate-500">Recent clips</p>
          <ul className="space-y-1" data-testid="wake-voice-clip-list">
            {clipsQuery.data!.slice(0, 20).map((clip) => (
              <ClipRow
                key={`${clip.person}-${clip.label}-${clip.style}-${clip.filename}`}
                clip={clip}
                onDeleted={() => {
                  void queryClient.invalidateQueries({ queryKey: WAKE_VOICE_QUERY });
                  void queryClient.invalidateQueries({ queryKey: ['wake-voice', 'clips', clipPerson, style] });
                }}
              />
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
