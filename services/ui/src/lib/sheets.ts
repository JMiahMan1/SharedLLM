/** Sheet music as the music studio keeps it (song.json), and what a person changes in it. */
export interface ScoreNote {
  /** Sixteenths from the beginning of the song. */
  start: number;
  stop: number;
  /** Middle C is 60. */
  pitch: number;
  text?: string | null;
  word?: number | null;
}

export interface Score {
  title: string;
  key: string;
  bpm: number;
  /** The twelve notes as this key names them. */
  names: string[];
  /** Where each bar begins, in sixteenths; the last one is the end. */
  starts: number[];
  /** Per bar: beat, root and kind of each chord that begins in it. */
  changes: [number, number, string][][];
  /** By place of the bar, from 0. */
  sections: Record<string, string>;
  notes: ScoreNote[];
}

export interface SheetChanges {
  title?: string;
  bpm?: number;
  transpose?: number;
  bars?: Record<string, string>;
  sections?: Record<string, string>;
  notes?: ScoreNote[];
  undo?: boolean;
}

export const LOWEST = 24;
export const HIGHEST = 108;

export function chordsOf(score: Score, bar: number): string {
  return score.changes[bar].map(([, root, kind]) => score.names[root] + kind).join(' ');
}

export function pitchName(score: Pick<Score, 'names'>, pitch: number): string {
  return `${score.names[pitch % 12]}${Math.floor(pitch / 12) - 1}`;
}

export function notesOfBar(score: Pick<Score, 'starts'>, notes: ScoreNote[], bar: number): { note: ScoreNote; at: number }[] {
  return notes.map((note, at) => ({ note, at })).filter(({ note }) => note.start >= score.starts[bar] && note.start < score.starts[bar + 1]);
}

/** Four sixteenths are a beat. */
export function noteLength(sixteenths: number): string {
  const whole = Math.floor(sixteenths / 4);
  const part = ['', '1/4', '1/2', '3/4'][sixteenths % 4];
  return `${[whole || '', part].filter(Boolean).join(' ')} ${sixteenths > 4 ? 'beats' : 'beat'}`;
}

export type NoteChange = 'higher' | 'lower' | 'longer' | 'shorter' | 'earlier' | 'later';

/** The notes with one of them changed, or null when there is no room for it. Two notes are never sung at once. */
export function changeNote(notes: ScoreNote[], at: number, change: NoteChange, end: number): ScoreNote[] | null {
  const note = { ...notes[at] };
  if (change === 'higher') note.pitch += 1;
  if (change === 'lower') note.pitch -= 1;
  if (change === 'longer' || change === 'later') note.stop += 1;
  if (change === 'shorter' || change === 'earlier') note.stop -= 1;
  if (change === 'earlier') note.start -= 1;
  if (change === 'later') note.start += 1;
  const from = at > 0 ? notes[at - 1].stop : 0;
  const to = at + 1 < notes.length ? notes[at + 1].start : end;
  if (note.pitch < LOWEST || note.pitch > HIGHEST || note.start < from || note.stop > to || note.stop <= note.start) return null;
  return notes.map((one, place) => (place === at ? note : one));
}

/** The first free place in the bar, for one more note; null when the bar is full. */
export function addNote(score: Pick<Score, 'starts'>, notes: ScoreNote[], bar: number): ScoreNote[] | null {
  const end = score.starts[bar + 1];
  let start = score.starts[bar];
  let gap: [number, number] | null = null;
  for (const note of [...notes, { start: end, stop: end, pitch: 0 }]) {
    if (note.stop <= start) continue;
    if (note.start - start >= 1 && start < end) gap = [start, Math.min(note.start, end)];
    if (note.start >= end) break;
    start = Math.max(start, note.stop);
  }
  if (!gap) return null;
  const from = gap[0];
  const near = notes.filter((note) => note.start < from).at(-1) ?? notes[0];
  const fresh: ScoreNote = { start: from, stop: Math.min(from + 4, gap[1]), pitch: near?.pitch ?? 60, text: '', word: null };
  return [...notes, fresh].sort((a, b) => a.start - b.start);
}

/** What is sent: only what is different from the score. */
export function sheetChanges(score: Score, now: { title: string; bpm: number | null; transpose: number; chords: Record<number, string>; sections: Record<number, string>; notes: ScoreNote[] }): SheetChanges {
  const different = (after: Record<number, string>, before: (bar: number) => string) => Object.fromEntries(
    Object.entries(after).filter(([bar, text]) => text.trim() !== before(Number(bar))).map(([bar, text]) => [String(Number(bar) + 1), text.trim()]));
  const bars = different(now.chords, (bar) => chordsOf(score, bar));
  const sections = different(now.sections, (bar) => score.sections[bar] ?? '');
  return {
    ...(now.title.trim() && now.title.trim() !== score.title ? { title: now.title.trim() } : {}),
    ...(now.bpm && now.bpm !== score.bpm ? { bpm: now.bpm } : {}),
    ...(now.transpose ? { transpose: now.transpose } : {}),
    ...(Object.keys(bars).length ? { bars } : {}),
    ...(Object.keys(sections).length ? { sections } : {}),
    ...(now.notes !== score.notes ? { notes: now.notes.map(({ start, stop, pitch, text, word }) => ({ start, stop, pitch, text: text?.trim() || null, word: word ?? null })) } : {}),
  };
}

const ROOTS: Record<string, number> = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 };

/** The notes of a chord name around middle C, enough to hear whether it fits. */
export function chordTones(name: string): number[] {
  const found = /^([A-G])([#b]?)(.*)$/.exec(name.trim());
  if (!found) return [];
  const [, letter, sign, kind] = found;
  const root = 48 + ((ROOTS[letter] + (sign === '#' ? 1 : sign === 'b' ? 11 : 0)) % 12);
  const third = kind.startsWith('sus2') ? 2 : kind.startsWith('sus') ? 5 : (kind.startsWith('m') && !kind.startsWith('maj')) || kind.startsWith('dim') ? 3 : 4;
  const fifth = kind.startsWith('dim') ? 6 : kind.startsWith('aug') ? 8 : 7;
  const top = kind.includes('maj7') ? [11] : kind.includes('7') || kind === '9' ? [10] : kind.includes('6') ? [9] : [];
  return [root, root + third, root + fifth, ...top.map((step) => root + step)];
}

/** Plays a bar: its chords softly and its tune. Answers with what stops it. */
export function playBar(score: Score, notes: ScoreNote[], bar: number, chords: string, bpm: number, onEnd: () => void): () => void {
  const sound = new AudioContext();
  const begin = score.starts[bar];
  const sixteenth = 15 / bpm;
  const tone = (pitch: number, from: number, to: number, loud: number, shape: OscillatorType) => {
    const voice = sound.createOscillator();
    const volume = sound.createGain();
    const start = sound.currentTime + 0.05 + (from - begin) * sixteenth;
    const stop = sound.currentTime + 0.05 + (to - begin) * sixteenth;
    voice.type = shape;
    voice.frequency.value = 440 * 2 ** ((pitch - 69) / 12);
    volume.gain.setValueAtTime(0, start);
    volume.gain.linearRampToValueAtTime(loud, start + 0.02);
    volume.gain.setValueAtTime(loud, Math.max(start + 0.02, stop - 0.05));
    volume.gain.linearRampToValueAtTime(0, stop);
    voice.connect(volume).connect(sound.destination);
    voice.start(start);
    voice.stop(stop);
  };
  let last = score.starts[bar + 1];
  const names = chords.trim().split(/\s+/).filter(Boolean);
  names.forEach((name, at) => {
    const share = (score.starts[bar + 1] - begin) / names.length;
    chordTones(name).forEach((pitch) => tone(pitch, begin + at * share, begin + (at + 1) * share, 0.06, 'triangle'));
  });
  for (const { note } of notesOfBar(score, notes, bar)) {
    tone(note.pitch, note.start, note.stop, 0.22, 'triangle');
    last = Math.max(last, note.stop);
  }
  let over = false;
  const finish = () => {
    if (over) return;
    over = true;
    window.clearTimeout(timer);
    void sound.close();
    onEnd();
  };
  const timer = window.setTimeout(finish, ((last - begin) * sixteenth + 0.2) * 1000);
  return finish;
}
