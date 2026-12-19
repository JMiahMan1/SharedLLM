/**
 * What a rich alarm says when it rings: the ordered content list and the small
 * helpers the create form and the ringing screens share.
 *
 * Execution owns the truth (`services/execution/handlers/alarm_content.py`): it
 * validates the list again and plays it in order, looping until stop or snooze.
 * The bounds here mirror its constants so the form can refuse a bad item before
 * the backend does, and the labels mirror its `content_labels` so a person sees
 * the same words in the form, on the alarm's row and on the ringing screen.
 */
import type { AlarmContentItem, AlarmContentKind } from '../types/api';
import { ALARM_SOUNDS } from './chime';

/** The kinds Execution accepts, in the order the picker offers them. */
export const CONTENT_KINDS: Array<{ kind: AlarmContentKind; label: string; hint: string }> = [
  { kind: 'weather', label: 'Weather', hint: "Today's forecast" },
  { kind: 'calendar', label: 'Calendar', hint: "Today's events" },
  { kind: 'funny', label: 'Funny line', hint: 'A different joke each round' },
  { kind: 'chime', label: 'Chime', hint: 'An alarm tone or bell' },
  { kind: 'music', label: 'Music', hint: 'A playlist, artist or song' },
  { kind: 'tts', label: 'Custom message', hint: 'Words you write' },
];

/** Execution's own limit (MAX_CONTENT_ITEMS). */
export const MAX_CONTENT_ITEMS = 12;
/** Execution's own limit (MAX_TTS_TEXT_LEN). */
export const MAX_TTS_TEXT_LEN = 500;

/** The short name of each kind, for buttons and labels. */
export const KIND_LABELS: Record<AlarmContentKind, string> = Object.fromEntries(
  CONTENT_KINDS.map((entry) => [entry.kind, entry.label]),
) as Record<AlarmContentKind, string>;

/** The label the rest of the app shows for one item (matches Execution's content_labels). */
export function contentLabel(item: AlarmContentItem): string {
  const base = KIND_LABELS[item.kind] ?? item.kind;
  if (item.kind === 'chime' && item.sound) {
    const sound = ALARM_SOUNDS.find((s) => s.id === item.sound);
    return `${base} (${sound?.label ?? item.sound.replace(/_/g, ' ')})`;
  }
  if (item.kind === 'music') {
    const what = item.playlist || item.artist || item.query;
    return what ? `${base} (${what})` : base;
  }
  if (item.kind === 'tts' && item.text?.trim()) {
    return `${base} (${item.text.trim()})`;
  }
  return base;
}

/** A fresh item of `kind`, with the option the kind needs already set. */
export function newContentItem(kind: AlarmContentKind): AlarmContentItem {
  if (kind === 'chime') return { kind, sound: 'classic_alarm' };
  if (kind === 'music') return { kind, query: '' };
  if (kind === 'tts') return { kind, text: '' };
  return { kind };
}

/** Drop blank music/tts options so a half-filled item is not sent. */
function normalise(item: AlarmContentItem): AlarmContentItem {
  if (item.kind === 'music') {
    const query = (item.query || item.playlist || item.artist || '').trim();
    return query ? { kind: 'music', query } : { kind: 'music' };
  }
  if (item.kind === 'tts') return { kind: 'tts', text: (item.text || '').trim() };
  if (item.kind === 'chime') return { kind: 'chime', sound: item.sound || 'classic_alarm' };
  return { kind: item.kind };
}

/**
 * Whether the list is ready to send; the message names what is missing so the
 * form can refuse before the backend does.
 */
export function contentError(items: AlarmContentItem[]): string | null {
  if (items.length > MAX_CONTENT_ITEMS) return `An alarm can have at most ${MAX_CONTENT_ITEMS} items.`;
  for (const item of items) {
    if (item.kind === 'tts' && !item.text?.trim()) return 'Write the message the alarm should speak.';
    if (item.kind === 'tts' && (item.text || '').length > MAX_TTS_TEXT_LEN) {
      return `A custom message can be at most ${MAX_TTS_TEXT_LEN} characters.`;
    }
  }
  return null;
}

/** The list as it is sent to Execution: trimmed, with empty options dropped. */
export function preparedContent(items: AlarmContentItem[]): AlarmContentItem[] {
  return items.map(normalise);
}
