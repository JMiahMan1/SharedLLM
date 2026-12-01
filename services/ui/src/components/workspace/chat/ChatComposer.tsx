import { useEffect, useRef, useState } from 'react';
import { Check, ChevronDown, CornerDownLeft, ListPlus, Send, SlidersHorizontal, Square, X } from 'lucide-react';
import type { WorkspaceAskMode } from '../../../types/api';
import { ASK_MODES, askModeMeta } from './askModes';
import { isImeKey } from '../../../lib/keyboard';
import { cn } from '../../../lib/utils';
import BottomSheet from '../../ui/BottomSheet';
import { PHONE_QUERY, useMediaQuery } from '../../../hooks/useMediaQuery';

interface ChatComposerProps {
  onSend: (text: string, mode: WorkspaceAskMode) => void;
  /** A turn is running: Enter queues the message (Pi's "follow-up") instead. */
  running?: boolean;
  onStop?: () => void;
  queued?: string[];
  onUnqueue?: (index: number) => void;
  initialMode?: WorkspaceAskMode;
  autoFocus?: boolean;
  compact?: boolean;
}

const MAX_HEIGHT_PX = 180;

/**
 * The one composer for workspace chats: starting a chat from the sidebar and
 * replying inside a chat tab. Enter sends, Shift+Enter adds a line; while a
 * turn runs, Enter queues the message and it is sent when the turn finishes.
 */
export default function ChatComposer({
  onSend,
  running = false,
  onStop,
  queued = [],
  onUnqueue,
  initialMode = 'auto',
  autoFocus = false,
  compact = false,
}: ChatComposerProps) {
  const [text, setText] = useState('');
  const [mode, setMode] = useState<WorkspaceAskMode>(initialMode);
  const [modeSheet, setModeSheet] = useState(false);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const isPhone = useMediaQuery(PHONE_QUERY);

  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    // On a phone the composer must never eat the conversation: the textarea
    // grows only up to 40% of the visible viewport (the visual viewport, so the
    // soft keyboard shrinks it), then scrolls internally.
    const visible = window.visualViewport?.height ?? window.innerHeight;
    const maxHeight = isPhone ? Math.max(96, Math.floor(visible * 0.4)) : MAX_HEIGHT_PX;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, maxHeight)}px`;
    el.style.maxHeight = `${maxHeight}px`;
  }, [text, isPhone]);

  const submit = () => {
    const value = text.trim();
    if (!value) return;
    onSend(value, mode);
    setText('');
  };

  return (
    <div className="space-y-2" data-testid="chat-composer">
      {queued.length > 0 && (
        <ul className="space-y-1" aria-label="Queued messages">
          {queued.map((q, i) => (
            <li key={`${i}-${q}`} className="flex items-center gap-2 rounded-lg border border-dashed border-white/15 bg-white/5 px-2 py-1 text-[11px] text-slate-300">
              <ListPlus size={12} className="shrink-0 text-slate-500" />
              <span className="flex-1 truncate">{q}</span>
              <span className="shrink-0 text-[10px] text-slate-500">sends after this turn</span>
              {onUnqueue && (
                <button type="button" aria-label="Remove queued message" onClick={() => onUnqueue(i)} className="text-slate-500 hover:text-slate-200">
                  <X size={12} />
                </button>
              )}
            </li>
          ))}
        </ul>
      )}

      {isPhone ? (
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setModeSheet(true)}
            aria-label={`Ask mode: ${askModeMeta(mode).label}`}
            aria-haspopup="dialog"
            data-testid="ask-mode-chip"
            className="inline-flex min-h-10 shrink-0 items-center gap-1.5 rounded-full border border-white/10 bg-black/40 px-3 text-xs font-medium text-slate-200 hover:bg-white/10"
          >
            <SlidersHorizontal size={14} className="text-indigo-300" />
            <span>{askModeMeta(mode).label}</span>
            <ChevronDown size={14} className="text-slate-500" />
          </button>
          <span className="min-w-0 truncate text-[10px] text-slate-500">{askModeMeta(mode).blurb}</span>
        </div>
      ) : (
        <div role="group" aria-label="Harness mode" className="flex gap-1 rounded-lg bg-black/40 p-0.5">
          {ASK_MODES.map((m) => (
            <button
              key={m.id}
              type="button"
              onClick={() => setMode(m.id)}
              aria-pressed={mode === m.id}
              aria-label={`${m.label}: ${m.blurb}`}
              title={m.hint}
              data-testid={`ask-mode-${m.id}`}
              className={`min-w-0 flex-1 rounded-md px-1.5 text-[11px] font-medium transition-colors sm:px-2 ${compact ? 'min-h-8' : 'min-h-9'} ${
                mode === m.id ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:bg-white/10 hover:text-slate-200'
              }`}
            >
              <span className="sm:hidden">{m.shortLabel}</span>
              <span className="hidden truncate sm:inline">{m.label}</span>
            </button>
          ))}
        </div>
      )}

      {!compact && (
        <div
          className="hidden flex-wrap items-center gap-1.5 text-[10px] leading-tight sm:flex"
          data-testid="ask-mode-hint"
        >
          <span className="text-slate-400">{askModeMeta(mode).hint}</span>
          {askModeMeta(mode).capabilities.map((capability) => (
            <span
              key={capability}
              className="rounded-full border border-white/10 bg-white/5 px-1.5 py-0.5 text-[9px] font-black uppercase tracking-wider text-slate-500"
            >
              {capability}
            </span>
          ))}
        </div>
      )}

      <div className="flex items-end gap-2">
        <textarea
          ref={inputRef}
          value={text}
          autoFocus={autoFocus}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !isImeKey(e)) {
              e.preventDefault();
              submit();
            }
            if (e.key === 'Escape' && running && onStop) onStop();
          }}
          aria-label="Workspace prompt"
          rows={compact ? 2 : 1}
          placeholder={running ? 'Type to queue a follow-up...' : askModeMeta(mode).placeholder}
          className="min-h-12 md:min-h-10 max-h-[40dvh] flex-1 resize-none rounded-xl border border-white/10 bg-black/50 px-3 py-2.5 md:py-2 text-base md:text-sm text-white placeholder-slate-600 outline-none focus:border-indigo-500"
        />
        {running && onStop && (
          <button
            type="button"
            onClick={onStop}
            aria-label="Stop"
            title="Stop (Esc)"
            className="flex min-h-12 min-w-12 md:min-h-10 md:min-w-10 items-center justify-center rounded-xl bg-rose-600/80 text-white hover:bg-rose-500"
          >
            <Square size={isPhone ? 17 : 14} />
          </button>
        )}
        <button
          type="button"
          onClick={submit}
          disabled={!text.trim()}
          aria-label={running ? 'Queue message' : `Send as ${askModeMeta(mode).label}`}
          className="flex min-h-12 min-w-12 md:min-h-10 md:min-w-10 items-center justify-center rounded-xl bg-indigo-600 text-white hover:bg-indigo-500 disabled:opacity-40"
        >
          {running ? <ListPlus size={isPhone ? 19 : 15} /> : <Send size={isPhone ? 19 : 15} />}
        </button>
      </div>
      {!compact && (
        <p className="hidden md:flex items-center gap-1 text-[10px] text-slate-500">
          <CornerDownLeft size={10} /> Enter to {running ? 'queue' : 'send'} | Shift+Enter for a new line{running ? ' | Esc to stop' : ''} | {askModeMeta(mode).blurb}
        </p>
      )}

      <BottomSheet open={modeSheet} onClose={() => setModeSheet(false)} title="Ask mode" testId="ask-mode-sheet">
        <div className="py-1">
          {ASK_MODES.map((m) => (
            <button
              key={m.id}
              type="button"
              onClick={() => {
                setMode(m.id);
                setModeSheet(false);
              }}
              aria-pressed={mode === m.id}
              data-testid={`ask-mode-sheet-${m.id}`}
              className={cn(
                'flex w-full min-h-12 items-start gap-2 rounded-lg px-3 py-2 text-left hover:bg-white/10',
                mode === m.id ? 'text-white' : 'text-slate-300',
              )}
            >
              <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center">
                {mode === m.id && <Check size={15} className="text-indigo-300" />}
              </span>
              <span className="min-w-0">
                <span className="block text-sm font-medium">{m.label}</span>
                <span className="block text-xs text-slate-400">{m.blurb}</span>
              </span>
            </button>
          ))}
        </div>
      </BottomSheet>
    </div>
  );
}
