import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Check,
  ChevronDown,
  CornerDownLeft,
  Cpu,
  ListPlus,
  Lock,
  Send,
  SlidersHorizontal,
  Sparkles,
  Square,
  X,
} from 'lucide-react';
import type { AlpacaModelOption, WorkspaceAskMode } from '../../../types/api';
import { ASK_MODES, CHAT_SLASH_COMMANDS, askModeMeta, type ChatSlashCommand } from './askModes';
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
  /** Workspace privacy class: 'dev' enables Alpaca Curator mode; 'private' locks it. */
  workspacePrivacy?: 'private' | 'dev';
  /** External prompt seed (e.g. from quick-launch welcome cards). */
  draftSeed?: { text: string; mode?: WorkspaceAskMode; seq: number } | null;
  /** Optional live Alpaca models for per-turn model override. */
  availableModels?: AlpacaModelOption[];
  selectedModel?: string;
  onSelectModel?: (model: string) => void;
}

const MAX_HEIGHT_PX = 180;

/**
 * The one composer for workspace chats: starting a chat from the sidebar and
 * replying inside a chat tab. Enter sends, Shift+Enter adds a line; typing `/`
 * opens the integration slash-command palette; while a turn runs, Enter queues
 * the message and it is sent when the turn finishes.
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
  workspacePrivacy = 'private',
  draftSeed = null,
  availableModels = [],
  selectedModel = '',
  onSelectModel,
}: ChatComposerProps) {
  const [text, setText] = useState('');
  const [mode, setMode] = useState<WorkspaceAskMode>(initialMode);
  const [modeSheet, setModeSheet] = useState(false);
  const [slashIndex, setSlashIndex] = useState(0);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const isPhone = useMediaQuery(PHONE_QUERY);
  const curatorAllowed = workspacePrivacy === 'dev';
  const [prevCuratorAllowed, setPrevCuratorAllowed] = useState(curatorAllowed);
  if (prevCuratorAllowed !== curatorAllowed) {
    setPrevCuratorAllowed(curatorAllowed);
    // If workspace switched back to private while Curator was selected, fall back safely.
    if (!curatorAllowed && mode === 'curator') {
      setMode('auto');
    }
  }

  const draftSeq = draftSeed?.seq ?? null;
  const [appliedDraftSeq, setAppliedDraftSeq] = useState<number | null>(null);
  if (draftSeed && draftSeq !== appliedDraftSeq) {
    setAppliedDraftSeq(draftSeq);
    setText(draftSeed.text);
    if (draftSeed.mode && (draftSeed.mode !== 'curator' || curatorAllowed)) {
      setMode(draftSeed.mode);
    }
  }

  useEffect(() => {
    if (!draftSeed) return;
    inputRef.current?.focus();
  }, [draftSeed]);

  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    const visible = window.visualViewport?.height ?? window.innerHeight;
    const maxHeight = isPhone ? Math.max(96, Math.floor(visible * 0.4)) : MAX_HEIGHT_PX;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, maxHeight)}px`;
    el.style.maxHeight = `${maxHeight}px`;
  }, [text, isPhone]);

  const slashQuery = useMemo(() => {
    const trimmed = text.trimStart();
    if (!trimmed.startsWith('/') || trimmed.includes('\n') || trimmed.includes(' ')) return null;
    return trimmed.toLowerCase();
  }, [text]);

  const slashMatches = useMemo(() => {
    if (slashQuery === null) return [];
    return CHAT_SLASH_COMMANDS.filter((c) => {
      if (c.devOnly && !curatorAllowed) return false;
      return c.command.startsWith(slashQuery) || c.label.toLowerCase().includes(slashQuery.slice(1));
    });
  }, [slashQuery, curatorAllowed]);

  const [prevSlashQuery, setPrevSlashQuery] = useState(slashQuery);
  if (prevSlashQuery !== slashQuery) {
    setPrevSlashQuery(slashQuery);
    setSlashIndex(0);
  }

  const applySlashCommand = (cmd: ChatSlashCommand) => {
    if (cmd.mode && (cmd.mode !== 'curator' || curatorAllowed)) {
      setMode(cmd.mode);
    }
    setText(cmd.template);
    inputRef.current?.focus();
  };

  const submit = () => {
    const value = text.trim();
    if (!value) return;
    // Allow direct `/curator ...`, `/raven ...`, `/library ...`, `/task ...` prefix on send.
    const prefixMatch = value.match(/^\/(curator|raven|library|librarian|task|single_task)\s+([\s\S]+)$/i);
    if (prefixMatch) {
      const raw = prefixMatch[1].toLowerCase();
      const body = prefixMatch[2].trim();
      const mapped: WorkspaceAskMode =
        raw === 'library'
          ? 'librarian'
          : raw === 'task'
            ? 'single_task'
            : (raw as WorkspaceAskMode);
      const effectiveMode = mapped === 'curator' && !curatorAllowed ? 'auto' : mapped;
      onSend(body, effectiveMode);
      setText('');
      return;
    }
    const effectiveMode = mode === 'curator' && !curatorAllowed ? 'auto' : mode;
    onSend(value, effectiveMode);
    setText('');
  };

  return (
    <div className="relative space-y-2" data-testid="chat-composer">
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

      {slashMatches.length > 0 && (
        <div
          role="listbox"
          aria-label="Slash commands"
          data-testid="chat-slash-menu"
          className="absolute bottom-full left-0 right-0 z-20 mb-2 max-h-64 overflow-y-auto rounded-xl border border-indigo-400/30 bg-[#10172b]/95 p-1.5 shadow-2xl backdrop-blur-md"
        >
          <div className="flex items-center gap-1.5 px-2.5 py-1 text-[10px] font-bold uppercase tracking-wider text-slate-400">
            <Sparkles size={11} className="text-indigo-400" /> Commands &amp; Integrations
          </div>
          {slashMatches.map((cmd, idx) => (
            <button
              key={cmd.command}
              type="button"
              role="option"
              aria-selected={idx === slashIndex}
              onClick={() => applySlashCommand(cmd)}
              className={cn(
                'flex w-full min-h-10 items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left transition-colors',
                idx === slashIndex ? 'bg-indigo-600/30 text-white' : 'text-slate-300 hover:bg-white/10',
              )}
            >
              <div className="min-w-0">
                <span className="font-mono text-xs font-semibold text-indigo-300">{cmd.command}</span>
                <span className="ml-2 text-xs font-medium text-slate-100">{cmd.label}</span>
                <p className="truncate text-[11px] text-slate-400">{cmd.description}</p>
              </div>
              {cmd.mode && (
                <span className="shrink-0 rounded-full border border-white/10 bg-black/40 px-2 py-0.5 text-[10px] uppercase tracking-wider text-slate-400">
                  {cmd.mode}
                </span>
              )}
            </button>
          ))}
        </div>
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
            <SlidersHorizontal size={14} className={mode === 'curator' ? 'text-emerald-300' : 'text-indigo-300'} />
            <span>{askModeMeta(mode).label}</span>
            <ChevronDown size={14} className="text-slate-500" />
          </button>
          <span className="min-w-0 truncate text-[10px] text-slate-500">{askModeMeta(mode).blurb}</span>
          {availableModels.length > 0 && onSelectModel && (
            <label className="ml-auto inline-flex min-h-9 max-w-[140px] shrink-0 items-center gap-1 rounded-full border border-white/10 bg-black/40 px-2 text-[11px] text-slate-300">
              <Cpu size={11} className="shrink-0 text-indigo-300" />
              <select
                aria-label="Alpaca model"
                data-testid="composer-model-select"
                value={selectedModel}
                onChange={(e) => onSelectModel(e.target.value)}
                className="min-w-0 max-w-[110px] truncate bg-transparent text-[11px] text-slate-200 outline-none"
              >
                <option value="" className="bg-[#0d1222]">Auto</option>
                {availableModels.map((m) => (
                  <option key={m.id} value={m.id} className="bg-[#0d1222]">
                    {m.loaded ? `* ${m.id}` : m.id}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-1.5">
        <div role="group" aria-label="Harness mode" className="flex flex-1 flex-wrap min-w-[220px] gap-1 rounded-xl border border-white/5 bg-black/40 p-1">
          {ASK_MODES.map((m) => {
            const locked = m.id === 'curator' && !curatorAllowed;
            const active = mode === m.id;
            return (
              <button
                key={m.id}
                type="button"
                disabled={locked}
                onClick={() => !locked && setMode(m.id)}
                aria-pressed={active}
                aria-label={locked ? `${m.label} (locked: workspace is private)` : `${m.label}: ${m.blurb}`}
                title={
                  locked
                    ? 'Private workspace (100% local). An admin can switch privacy to Dev in Secrets & Privacy to allow Curator.'
                    : m.hint
                }
                data-testid={`ask-mode-${m.id}`}
                className={cn(
                  'flex-auto inline-flex items-center justify-center gap-1 whitespace-nowrap rounded-lg px-1.5 text-[11px] font-medium transition-colors sm:px-2',
                  compact ? 'min-h-8' : 'min-h-9',
                  locked
                    ? 'cursor-not-allowed opacity-45 text-slate-500'
                    : active
                      ? m.id === 'curator'
                        ? 'bg-emerald-600 text-white shadow-sm'
                        : 'bg-indigo-600 text-white shadow-sm'
                      : 'text-slate-400 hover:bg-white/10 hover:text-slate-200',
                )}
              >
                {locked && <Lock size={10} className="shrink-0" />}
                <span className="lg:hidden">{m.shortLabel}</span>
                <span className="hidden lg:inline">{m.label}</span>
              </button>
            );
          })}
        </div>
        {availableModels.length > 0 && onSelectModel && !compact && (
          <label
            title="Select an Alpaca model for this workspace chat"
            className="inline-flex min-h-9 shrink-0 items-center gap-1.5 rounded-xl border border-white/10 bg-black/40 px-2.5 text-[11px] text-slate-300 hover:border-indigo-400/40"
          >
            <Cpu size={12} className="shrink-0 text-indigo-300" />
            <select
              aria-label="Alpaca model"
              data-testid="composer-model-select"
              value={selectedModel}
              onChange={(e) => onSelectModel(e.target.value)}
              className="max-w-[165px] truncate bg-transparent text-[11px] text-slate-200 outline-none"
            >
              <option value="" className="bg-[#0d1222]">Alpaca Auto</option>
              {availableModels.map((m) => (
                <option key={m.id} value={m.id} className="bg-[#0d1222]">
                  {m.loaded ? `* ${m.id}` : m.id}
                </option>
              ))}
            </select>
          </label>
        )}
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
              className="rounded-full border border-white/10 bg-white/5 px-1.5 py-0.5 text-[9px] font-black uppercase tracking-wider text-slate-400"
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
            if (slashMatches.length > 0) {
              if (e.key === 'ArrowDown') {
                e.preventDefault();
                setSlashIndex((i) => (i + 1) % slashMatches.length);
                return;
              }
              if (e.key === 'ArrowUp') {
                e.preventDefault();
                setSlashIndex((i) => (i - 1 + slashMatches.length) % slashMatches.length);
                return;
              }
              if ((e.key === 'Enter' || e.key === 'Tab') && !e.shiftKey && !isImeKey(e)) {
                e.preventDefault();
                applySlashCommand(slashMatches[slashIndex]);
                return;
              }
              if (e.key === 'Escape') {
                e.preventDefault();
                setText('');
                return;
              }
            }
            if (e.key === 'Enter' && !e.shiftKey && !isImeKey(e)) {
              e.preventDefault();
              submit();
            }
            if (e.key === 'Escape' && running && onStop) onStop();
          }}
          aria-label="Workspace prompt"
          rows={compact ? 2 : 1}
          placeholder={isPhone ? (running ? 'Ask next...' : 'Ask something...') : running ? 'Type to queue a follow-up...' : askModeMeta(mode).placeholder}
          className="min-h-12 md:min-h-11 max-h-[40dvh] flex-1 resize-none rounded-2xl border border-white/10 bg-black/50 px-3.5 py-2.5 text-base md:text-sm text-white placeholder-slate-500 outline-none focus:border-indigo-500"
        />
        {running && onStop && (
          <button
            type="button"
            onClick={onStop}
            aria-label="Stop"
            title="Stop (Esc)"
            className="flex min-h-12 min-w-12 md:min-h-11 md:min-w-11 items-center justify-center rounded-2xl bg-rose-600/80 text-white hover:bg-rose-500"
          >
            <Square size={isPhone ? 17 : 14} />
          </button>
        )}
        <button
          type="button"
          onClick={submit}
          disabled={!text.trim()}
          aria-label={running ? 'Queue message' : `Send as ${askModeMeta(mode).label}`}
          className={cn(
            'flex min-h-12 min-w-12 md:min-h-11 md:min-w-11 items-center justify-center rounded-2xl text-white disabled:opacity-40 transition-colors',
            mode === 'curator' ? 'bg-emerald-600 hover:bg-emerald-500' : 'bg-indigo-600 hover:bg-indigo-500',
          )}
        >
          {running ? <ListPlus size={isPhone ? 19 : 15} /> : <Send size={isPhone ? 19 : 15} />}
        </button>
      </div>
      {!compact && (
        <p className="hidden md:flex items-center gap-1 text-[10px] text-slate-500">
          <CornerDownLeft size={10} /> Enter to {running ? 'queue' : 'send'} | Shift+Enter for a new line | Type <span className="font-mono text-slate-400">/</span> for commands{running ? ' | Esc to stop' : ''}
        </p>
      )}

      <BottomSheet open={modeSheet} onClose={() => setModeSheet(false)} title="Ask mode" testId="ask-mode-sheet">
        <div className="py-1">
          {ASK_MODES.map((m) => {
            const locked = m.id === 'curator' && !curatorAllowed;
            return (
              <button
                key={m.id}
                type="button"
                disabled={locked}
                onClick={() => {
                  if (locked) return;
                  setMode(m.id);
                  setModeSheet(false);
                }}
                aria-pressed={mode === m.id}
                data-testid={`ask-mode-sheet-${m.id}`}
                className={cn(
                  'flex w-full min-h-12 items-start gap-2 rounded-lg px-3 py-2 text-left',
                  locked
                    ? 'cursor-not-allowed opacity-50 text-slate-500'
                    : mode === m.id
                      ? 'text-white hover:bg-white/10'
                      : 'text-slate-300 hover:bg-white/10',
                )}
              >
                <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center">
                  {locked ? (
                    <Lock size={14} className="text-slate-500" />
                  ) : (
                    mode === m.id && <Check size={15} className="text-indigo-300" />
                  )}
                </span>
                <span className="min-w-0">
                  <span className="block text-sm font-medium">{m.label}</span>
                  <span className="block text-xs text-slate-400">
                    {locked ? 'Locked on private workspaces (admin can opt into Dev)' : m.blurb}
                  </span>
                </span>
              </button>
            );
          })}
        </div>
      </BottomSheet>
    </div>
  );
}
