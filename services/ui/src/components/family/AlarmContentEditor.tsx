/**
 * Choosing what a rich alarm says when it rings.
 *
 * The alarm experience is an *ordered list* of kinds (`weather`, `calendar`,
 * `funny`, `chime`, `music`, `tts`); Execution plays them in that order and
 * loops the whole list until the alarm is stopped or snoozed
 * (services/execution/handlers/alarm_content.py). Nothing here talks to the
 * backend: the panel hands the list to `api.createTimer({ alarm_content })`,
 * which validates it again (kinds, bounds, text length) before it is stored.
 *
 * The bounds, the ordering and the labels live next to the rest of the alarm
 * code in `lib/alarmContent.ts`, so the form, the alarm's row and the ringing
 * screens all say the same words.
 */
import { ArrowDown, ArrowUp, Plus, Trash2 } from 'lucide-react';

import type { AlarmContentItem } from '../../types/api';
import { ALARM_SOUNDS } from '../../lib/chime';
import {
  CONTENT_KINDS,
  KIND_LABELS,
  MAX_CONTENT_ITEMS,
  MAX_TTS_TEXT_LEN,
  contentLabel,
  newContentItem,
} from '../../lib/alarmContent';

interface Props {
  items: AlarmContentItem[];
  onChange: (items: AlarmContentItem[]) => void;
  /** Only alarms ring with this experience; a timer/reminder hides the editor. */
  disabled?: boolean;
}

export default function AlarmContentEditor({ items, onChange, disabled }: Props) {
  const update = (index: number, patch: Partial<AlarmContentItem>) => {
    onChange(items.map((item, i) => (i === index ? { ...item, ...patch } : item)));
  };
  const remove = (index: number) => onChange(items.filter((_item, i) => i !== index));
  const move = (index: number, delta: number) => {
    const target = index + delta;
    if (target < 0 || target >= items.length) return;
    const next = [...items];
    const [moved] = next.splice(index, 1);
    next.splice(target, 0, moved);
    onChange(next);
  };

  return (
    <div className="rounded-xl border border-indigo-400/20 bg-indigo-500/5 p-3 space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs font-semibold text-indigo-200">
          Alarm experience (played in this order, then repeated until stopped or snoozed)
        </span>
        <span className="text-[11px] text-slate-500">{items.length}/{MAX_CONTENT_ITEMS}</span>
      </div>

      {items.length > 0 && (
        <ol className="space-y-2">
          {items.map((item, index) => (
            <li
              key={`${item.kind}-${index}`}
              className="rounded-lg border border-white/10 bg-black/30 p-2 space-y-1.5"
            >
              <div className="flex items-center gap-1.5">
                <span className="w-5 shrink-0 text-center text-[11px] font-semibold text-slate-400">{index + 1}</span>
                <span className="flex-1 truncate text-xs font-medium text-white">{contentLabel(item)}</span>
                <button
                  type="button"
                  onClick={() => move(index, -1)}
                  disabled={index === 0}
                  aria-label={`Move ${KIND_LABELS[item.kind]} earlier`}
                  title="Earlier"
                  className="flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 transition hover:bg-white/10 hover:text-white disabled:opacity-30"
                >
                  <ArrowUp size={13} />
                </button>
                <button
                  type="button"
                  onClick={() => move(index, 1)}
                  disabled={index === items.length - 1}
                  aria-label={`Move ${KIND_LABELS[item.kind]} later`}
                  title="Later"
                  className="flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 transition hover:bg-white/10 hover:text-white disabled:opacity-30"
                >
                  <ArrowDown size={13} />
                </button>
                <button
                  type="button"
                  onClick={() => remove(index)}
                  aria-label={`Remove ${KIND_LABELS[item.kind]}`}
                  title="Remove"
                  className="flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 transition hover:bg-red-500/10 hover:text-red-300"
                >
                  <Trash2 size={13} />
                </button>
              </div>

              {item.kind === 'chime' && (
                <select
                  aria-label="Chime sound"
                  value={item.sound || 'classic_alarm'}
                  onChange={(e) => update(index, { sound: e.target.value })}
                  className="glass-input w-full bg-black/40 px-2 py-1 text-xs"
                >
                  {ALARM_SOUNDS.map((sound) => (
                    <option key={sound.id} value={sound.id}>{sound.label}</option>
                  ))}
                </select>
              )}

              {item.kind === 'music' && (
                <input
                  type="text"
                  value={item.query || ''}
                  onChange={(e) => update(index, { query: e.target.value })}
                  placeholder="Playlist, artist or song (e.g. Morning Coffee)"
                  aria-label="Music to play"
                  className="glass-input w-full px-2 py-1 text-xs"
                />
              )}

              {item.kind === 'tts' && (
                <textarea
                  value={item.text || ''}
                  onChange={(e) => update(index, { text: e.target.value })}
                  rows={2}
                  maxLength={MAX_TTS_TEXT_LEN}
                  placeholder="Good morning! The coffee is ready and it is time to get up."
                  aria-label="Message to speak"
                  className="glass-input w-full px-2 py-1 text-xs"
                />
              )}
            </li>
          ))}
        </ol>
      )}

      {!disabled && items.length < MAX_CONTENT_ITEMS && (
        <div className="flex flex-wrap gap-1.5">
          {CONTENT_KINDS.map((entry) => (
            <button
              key={entry.kind}
              type="button"
              onClick={() => onChange([...items, newContentItem(entry.kind)])}
              title={entry.hint}
              className="max-sm:min-h-11 flex items-center gap-1 rounded-lg border border-white/10 bg-white/5 px-2 py-1 text-xs text-slate-300 transition hover:border-indigo-400/40 hover:bg-indigo-500/15 hover:text-white"
            >
              <Plus size={11} />
              {entry.label}
            </button>
          ))}
        </div>
      )}

      {items.length === 0 && (
        <p className="text-[11px] text-slate-500">
          Empty: this alarm rings the classic way (its sound and spoken title).
        </p>
      )}
    </div>
  );
}
