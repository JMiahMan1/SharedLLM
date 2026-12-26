/** A podcast line by line: what the page shows and changes, and the text the music studio reads. */
import type { SongDetails, TalkLine, TalkVoice } from './songs';

/** The voices take this much at once; the studio would cut a longer line in two. */
export const LINE_CHARS = 900;

export interface EditedLine {
  id: number;
  /** Who says it; null for music. */
  voice: number | null;
  text: string;
  how: string;
  music: string;
  from: number | null;
  to: number | null;
  under: boolean;
  /** Speak it once more although nothing changed. */
  again: boolean;
  /** As it was recorded; nothing for a new line. */
  was?: TalkLine;
}

/** 65.5 -> 1:05.5 */
export function exactClock(seconds: number): string {
  const rounded = Math.round(seconds * 100) / 100;
  const rest = Number((rounded % 60).toFixed(2));
  return `${Math.floor(rounded / 60)}:${rest < 10 ? '0' : ''}${rest}`;
}

export function openTalk(details: SongDetails): { voices: TalkVoice[]; lines: EditedLine[] } {
  const voices = Object.entries(details.voices ?? {}).map(([name, how], id) => ({ id, name, how }));
  const lines = (details.lines ?? []).map((line, id): EditedLine => ({
    id,
    voice: line.music ? null : voices.find((one) => one.name === line.speaker)?.id ?? 0,
    text: line.text ?? '',
    how: line.how ?? '',
    music: line.music ?? '',
    from: line.from_s ?? null,
    to: line.to_s ?? null,
    under: !!line.under,
    again: false,
    was: line,
  }));
  return { voices, lines };
}

const plain = (text: string) => text.replace(/\s+/g, ' ').trim();

export function talkText(voices: TalkVoice[], lines: EditedLine[]): string {
  return lines.map((line) => {
    if (line.voice === null) {
      const part = line.to ? ` ${exactClock(line.from ?? 0)}-${exactClock(line.to)}` : '';
      return `[Music: ${line.music}${part}${line.under ? ' under' : ''}]`;
    }
    const how = plain(line.how.replace(/[()]/g, ''));
    return `${plain(voices.find((one) => one.id === line.voice)?.name ?? '')}${how ? ` (${how})` : ''}: ${plain(line.text)}`;
  }).join('\n');
}

/** Whether this line has to be spoken anew when the podcast is saved. */
export function isNew(line: EditedLine, voices: TalkVoice[], before: Record<string, string>): boolean {
  if (line.voice === null) return false;
  if (line.again || !line.was?.text) return true;
  const voice = voices.find((one) => one.id === line.voice);
  return plain(line.text) !== line.was.text || plain(line.how) !== (line.was.how ?? '') || voice?.how.trim() !== before[line.was.speaker ?? ''];
}

/** Why it cannot be saved yet, or nothing. */
export function linesProblem(voices: TalkVoice[], lines: EditedLine[]): string {
  const names = voices.map((voice) => voice.name.trim().toLowerCase());
  if (names.some((name) => !name)) return 'Everybody needs a name.';
  if (new Set(names).size < names.length) return 'Two people have the same name.';
  if (voices.some((voice) => !voice.how.trim())) return 'Say how each voice sounds.';
  if (!lines.some((line) => line.voice !== null)) return 'Nobody says anything yet.';
  const empty = lines.findIndex((line) => (line.voice === null ? !line.music : !line.text.trim()));
  if (empty >= 0) return lines[empty].voice === null ? `Choose the music of line ${empty + 1}.` : `Line ${empty + 1} has no words.`;
  const wrong = lines.findIndex((line) => line.voice === null && (line.from ?? 0) > 0 && !line.to);
  if (wrong >= 0) return `Say where the music of line ${wrong + 1} ends.`;
  const back = lines.findIndex((line) => line.voice === null && line.to !== null && line.to <= (line.from ?? 0));
  return back >= 0 ? `The music of line ${back + 1} must end after it begins.` : '';
}

/** The name without the number a new take gets, so that the next one is called name-3 and not name-2-2. */
export function talkName(path: string): string {
  return (path.split('/').pop() ?? path).replace(/\.[^.]+$/, '').replace(/-\d+$/, '');
}
