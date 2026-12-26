/** Songs of a workspace: what the gateway's music studio answers, and how the page words it. */
export type SongChange = 'style' | 'section' | 'longer' | 'add' | 'separate' | 'accompany' | 'sheets';

/** One line of a podcast as it was recorded: spoken by somebody, or music. */
export interface TalkLine {
  speaker?: string;
  text?: string;
  how?: string;
  music?: string;
  from_s?: number;
  to_s?: number;
  under?: boolean;
  start_s?: number;
  end_s?: number;
  words?: number;
  heard?: number;
  missing?: string[];
}

export interface SongDetails {
  duration_s?: number;
  bpm?: number;
  key?: string;
  seed?: number;
  lyrics?: string;
  source?: string;
  change?: SongChange;
  track?: string;
  /** How many of the words can be made out when listening to it. */
  words_heard?: { words: number; heard: number; missing?: string[] };
  voices?: Record<string, string>;
  lines?: TalkLine[];
  takes?: number;
  /** Where the single lines are kept; without them a podcast can only be recorded as a whole. */
  parts?: { path: string };
  warnings?: string[] | null;
}

export interface WorkspaceSong {
  kind: string;
  path: string;
  prompt?: string;
  model?: string;
  bytes?: number;
  made_at?: string;
  details?: SongDetails;
}

export interface SongOrder {
  id: string;
  status: string;
  path: string;
  position?: number | null;
  section?: string | null;
  error?: string;
  note?: string;
}

/** What was heard in the song, and how well the written notes fit it. */
export interface SheetDetails {
  source?: string;
  key?: string;
  bpm?: number;
  duration_s?: number;
  chords?: string[];
  tune_on_pitch_percent?: number | null;
  beats_with_the_written_chord_percent?: number;
  warnings?: string[];
  files?: string[];
  /** Changed by hand since it was written from the recording. */
  edited?: boolean;
}

export interface SongSheet {
  path: string;
  made_at?: string;
  details: SheetDetails;
}

export interface WorkspaceSongs {
  songs: WorkspaceSong[];
  sheets?: SongSheet[];
  making: SongOrder[];
}

export interface SongRequest {
  prompt: string;
  lyrics: string;
  seconds: number;
  name: string;
  key?: string;
  bpm?: number;
  seed?: number;
  versions?: number;
}

export interface SongChangeRequest {
  path: string;
  change: SongChange;
  prompt?: string;
  lyrics?: string;
  track?: string;
  from_s?: number;
  to_s?: number;
  seconds?: number;
  at?: 'start' | 'end';
  closeness?: number;
  name?: string;
}

export interface MixTrack {
  path: string;
  start_s: number;
  from_s: number;
  to_s?: number;
  gain_db: number;
  pan: number;
  fade_in_s: number;
  fade_out_s: number;
  tempo: number;
  semitones: number;
  bass_db: number;
  treble_db: number;
  room: number;
}

export type MixFormat = 'wav' | 'flac' | 'mp3';

export const TRACKS: { id: string; label: string }[] = [
  { id: 'vocals', label: 'Lead voice' },
  { id: 'backing_vocals', label: 'Harmony voices' },
  { id: 'guitar', label: 'Guitar' },
  { id: 'keyboard', label: 'Piano and keys' },
  { id: 'strings', label: 'Strings' },
  { id: 'bass', label: 'Bass' },
  { id: 'drums', label: 'Drums' },
  { id: 'percussion', label: 'Percussion' },
  { id: 'woodwinds', label: 'Flute and woodwinds' },
  { id: 'brass', label: 'Brass' },
  { id: 'synth', label: 'Synthesizer' },
  { id: 'fx', label: 'Effects' },
];

/** What a finished song can be taken apart into. */
export const PARTS: { id: string; label: string }[] = [
  { id: 'vocals', label: 'The voices' },
  { id: 'instruments', label: 'Everything but the voices' },
  { id: 'guitar', label: 'Guitar' },
  { id: 'keyboard', label: 'Piano' },
  { id: 'bass', label: 'Bass' },
  { id: 'drums', label: 'Drums' },
];

export const CHANGES: { id: SongChange; label: string; help: string; action: string }[] = [
  { id: 'section', label: 'Redo a part', help: 'Mark a part in the song. Only that part is played and sung again.', action: 'Redo this part' },
  { id: 'style', label: 'Other style', help: 'The same song with other instruments, another voice or another mood.', action: 'Change the style' },
  { id: 'longer', label: 'Longer', help: 'The song goes on, or gets a longer beginning.', action: 'Make it longer' },
  { id: 'add', label: 'Add instrument', help: 'One more instrument or voice that goes with the song, as its own file for the mixing desk.', action: 'Play it' },
  { id: 'separate', label: 'Take apart', help: 'Only the voices, only the band or only one instrument, each as its own file.', action: 'Take it out' },
  { id: 'accompany', label: 'Add a band', help: 'For a single voice or instrument: the rest of the band around it.', action: 'Add the band' },
  { id: 'sheets', label: 'Chords and notes', help: 'Listens to the song and writes its chords, its tune and its words, to print or to open in a music program.', action: 'Write chords and notes' },
];

export const MAX_SECONDS = 240;

export function songName(path: string): string {
  const file = path.split('/').pop() ?? path;
  const name = file.replace(/\.[^.]+$/, '').replace(/[-_]+/g, ' ');
  return name.charAt(0).toUpperCase() + name.slice(1);
}

export function clock(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
}

/** One line under a song: how long, how fast, which key. */
export function songLine(song: WorkspaceSong): string {
  const about = song.details ?? {};
  return [
    about.duration_s ? clock(about.duration_s) : '',
    about.key ?? '',
    about.bpm ? `${about.bpm} beats a minute` : '',
    about.words_heard?.words ? `${about.words_heard.heard} of ${about.words_heard.words} words heard` : '',
    song.path.split('.').pop()?.toUpperCase() ?? '',
  ].filter(Boolean).join(' | ');
}

export function orderLine(order: SongOrder): string {
  if (order.status === 'error') return order.error || 'This song could not be made';
  if (order.note) return order.note;
  if (order.status === 'running') return 'Being made now';
  const ahead = (order.position ?? 1) - 1;
  return ahead > 0 ? `Waiting, ${ahead} before it` : 'Up next';
}

/** How far the written notes can be trusted, in plain words. */
export function sheetFit(about: SheetDetails): string {
  const chords = about.beats_with_the_written_chord_percent;
  const tune = about.tune_on_pitch_percent;
  const found = [
    chords === undefined ? '' : `the chords fit ${chords} % of the beats`,
    tune === undefined || tune === null ? '' : `the tune fits ${tune} % of the singing`,
  ].filter(Boolean).join(' and ');
  return `${found ? `Checked against the recording: ${found}. ` : ''}Harmony voices and picking patterns are not written down.`;
}

export function freshTrack(path: string): MixTrack {
  return { path, start_s: 0, from_s: 0, gain_db: 0, pan: 0, fade_in_s: 0, fade_out_s: 0, tempo: 1, semitones: 0, bass_db: 0, treble_db: 0, room: 0 };
}

/** The highest point of each of `bars` pieces of the sound, 0..1. */
export function peaks(samples: Float32Array, bars: number): number[] {
  const size = Math.max(1, Math.floor(samples.length / bars));
  const found = Array.from({ length: bars }, (_, bar) => {
    let top = 0;
    // Every 16th sample is enough to draw with, and a phone has to do this for minutes of sound.
    for (let at = bar * size; at < Math.min(samples.length, (bar + 1) * size); at += 16) top = Math.max(top, Math.abs(samples[at]));
    return top;
  });
  const loudest = Math.max(...found, 0.001);
  return found.map((value) => value / loudest);
}

export interface TalkVoice {
  id: number;
  name: string;
  how: string;
}

export interface TalkRequest {
  name: string;
  text: string;
  voices: Record<string, string>;
  takes: number;
  /** The podcast to change: only lines that are new or different are spoken. */
  path?: string;
  /** Lines, from 1, to speak once more although nothing changed. */
  again?: number[];
}

/** Descriptions the voice model turns into a person. */
export const VOICES: { label: string; how: string }[] = [
  { label: 'Warm man, calm', how: 'A warm, calm man in his forties with a low, relaxed voice, talking the way friends talk on a porch.' },
  { label: 'Warm woman, thoughtful', how: 'A warm, thoughtful woman in her thirties with a natural, slightly husky voice, unhurried and sincere.' },
  { label: 'Lively young man', how: 'A lively, friendly man in his twenties, quick and curious, with a smile in his voice.' },
  { label: 'Lively young woman', how: 'A bright, cheerful woman in her twenties, expressive and quick to laugh.' },
  { label: 'Older man, storyteller', how: 'An old man with a deep, weathered voice, a patient storyteller who takes his time.' },
  { label: 'Older woman, kind', how: 'A kind old woman with a soft, gentle voice, slow and full of affection.' },
];

const MUSIC_LINE = /^\s*\[\s*music\s*:.*\]\s*$/i;

/** Why this conversation cannot be recorded yet, or nothing. */
export function talkProblem(voices: TalkVoice[], text: string): string {
  const names = voices.map((voice) => voice.name.trim().toLowerCase());
  if (names.some((name) => !name)) return 'Everybody needs a name.';
  if (new Set(names).size < names.length) return 'Two people have the same name.';
  if (voices.some((voice) => !voice.how.trim())) return 'Say how each voice sounds.';
  const first = text.split('\n').find((line) => line.trim() && !MUSIC_LINE.test(line));
  if (!first) return 'Write what they say.';
  const who = first.split(':')[0].replace(/\([^()]*\)|\*/g, '').trim().toLowerCase();
  return first.includes(':') && names.includes(who) ? '' : `The first line must begin with a name, like "${voices[0].name.trim()}: Welcome."`;
}
