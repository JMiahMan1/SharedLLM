import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowDown,
  BookOpen,
  Cpu,
  FlaskConical,
  GitBranch,
  Home,
  Loader2,
  Lock,
  Palette,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../../services/api';
import type { AlpacaModelOption, WorkspaceAskMode, WorkspaceChat, WorkspaceChatMessage } from '../../../types/api';
import ChatComposer from './ChatComposer';
import ChatTranscript from './ChatTranscript';
import { emptyTurn, foldEvent, isUnfinished, type LiveTurn } from './chatParts';
import { PHONE_QUERY, useMediaQuery } from '../../../hooks/useMediaQuery';
import { cn } from '../../../lib/utils';

interface WorkspaceChatTabProps {
  workspaceId: string;
  workspaceName?: string;
  workspacePrivacy?: 'private' | 'dev';
  chatId: string;
  /** A first message to send as soon as the tab opens (a chat started from the sidebar). */
  initial?: { message: string; mode: WorkspaceAskMode } | null;
  onInitialSent?: () => void;
  onTitle?: (title: string) => void;
  onRunningChange?: (running: boolean) => void;
  onOpenSecrets?: () => void;
  availableModels?: AlpacaModelOption[];
  selectedModel?: string;
  onSelectModel?: (model: string) => void;
}

interface QuickActionCard {
  id: string;
  title: string;
  subtitle: string;
  prompt: string;
  mode: WorkspaceAskMode;
  icon: typeof FlaskConical;
  accent: string;
  devOnly?: boolean;
}

const AWAY_LOOK_MS = 4000;

const QUICK_ACTIONS: QuickActionCard[] = [
  {
    id: 'tests',
    title: 'Run Tests & Fix',
    subtitle: 'Execute test suite, diagnose failures & verify',
    prompt: 'Run the test suite in this workspace, diagnose any failures, fix them, and verify everything passes.',
    mode: 'raven',
    icon: FlaskConical,
    accent: 'text-indigo-300 border-indigo-500/25 bg-indigo-500/10 hover:bg-indigo-500/15',
  },
  {
    id: 'git',
    title: 'Git Diff & Review',
    subtitle: 'Inspect branch status, diff, and code risks',
    prompt: 'Check git status and git diff in this workspace, then summarize changes and flag any bugs or edge cases.',
    mode: 'single_task',
    icon: GitBranch,
    accent: 'text-sky-300 border-sky-500/25 bg-sky-500/10 hover:bg-sky-500/15',
  },
  {
    id: 'studio',
    title: 'Studio Creator',
    subtitle: 'Build a slide deck, canvas game, image, or audio',
    prompt: 'Use Studio tools to create a polished ',
    mode: 'single_task',
    icon: Palette,
    accent: 'text-fuchsia-300 border-fuchsia-500/25 bg-fuchsia-500/10 hover:bg-fuchsia-500/15',
  },
  {
    id: 'library',
    title: 'Library & Bible',
    subtitle: 'Search books, scripture, notes & stored lessons',
    prompt: 'Search my library, scripture references, and workspace notes for ',
    mode: 'librarian',
    icon: BookOpen,
    accent: 'text-teal-300 border-teal-500/25 bg-teal-500/10 hover:bg-teal-500/15',
  },
  {
    id: 'home',
    title: 'HomeHub & ESPHome',
    subtitle: 'Check devices, sensors, or validate ESPHome YAML',
    prompt: 'Check HomeHub device status or validate ESPHome configs for ',
    mode: 'single_task',
    icon: Home,
    accent: 'text-amber-300 border-amber-500/25 bg-amber-500/10 hover:bg-amber-500/15',
  },
  {
    id: 'curator',
    title: 'Offload to Curator',
    subtitle: 'Free hosted frontier models, zero-secret broker',
    prompt: 'Implement and verify (with tests) the following non-private change: ',
    mode: 'curator',
    icon: Cpu,
    accent: 'text-emerald-300 border-emerald-500/25 bg-emerald-500/10 hover:bg-emerald-500/15',
    devOnly: true,
  },
];

/**
 * One workspace chat, open as a tab: the conversation so far, the turn
 * streaming now (thinking, tool steps, text), an OpenWebUI / Antigravity-style
 * welcome launcher when empty, and a slash-command composer to answer.
 */
export default function WorkspaceChatTab({
  workspaceId,
  workspaceName,
  workspacePrivacy = 'private',
  chatId,
  initial,
  onInitialSent,
  onTitle,
  onRunningChange,
  onOpenSecrets,
  availableModels = [],
  selectedModel = '',
  onSelectModel,
}: WorkspaceChatTabProps) {
  const [chat, setChat] = useState<WorkspaceChat | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [live, setLive] = useState<LiveTurn | null>(null);
  const [queue, setQueue] = useState<{ message: string; mode: WorkspaceAskMode }[]>([]);
  const [draftSeed, setDraftSeed] = useState<{ text: string; mode?: WorkspaceAskMode; seq: number } | null>(null);
  const queueRef = useRef<{ message: string; mode: WorkspaceAskMode }[]>([]);
  const abortRef = useRef<AbortController | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const stickRef = useRef(true);
  const initialSentRef = useRef(false);
  const sendingRef = useRef(false);
  const [hasNew, setHasNew] = useState(false);
  const isPhone = useMediaQuery(PHONE_QUERY);

  /** A turn that goes on without this page: it was closed, or the connection broke. */
  const [away, setAway] = useState(false);
  const shownLive = live ?? (away ? { ...emptyTurn(), waiting: chat?.running?.waiting } : null);
  const running = shownLive !== null;
  const isDev = workspacePrivacy === 'dev';

  const callbacks = useRef({ onTitle, onRunningChange, onInitialSent });
  useEffect(() => {
    callbacks.current = { onTitle, onRunningChange, onInitialSent };
  });

  useEffect(() => {
    callbacks.current.onRunningChange?.(running);
  }, [running]);

  useEffect(() => {
    let live_ = true;
    api
      .getWorkspaceChat(workspaceId, chatId)
      .then((c) => {
        if (!live_) return;
        setChat(c);
        setAway(Boolean(c.running));
        callbacks.current.onTitle?.(c.title);
      })
      .catch((e: unknown) => live_ && setLoadError(e instanceof Error ? e.message : 'Could not load this chat'));
    return () => {
      live_ = false;
    };
  }, [workspaceId, chatId]);

  useEffect(() => () => abortRef.current?.abort(), []);

  // The turn goes on in the gateway: look until its answer is in the chat.
  useEffect(() => {
    if (!away) return;
    let open = true;
    const look = async () => {
      try {
        const c = await api.getWorkspaceChat(workspaceId, chatId);
        if (!open) return;
        setChat(c);
        if (!c.running) setAway(false);
      } catch {
        // No connection right now; the next look tries again.
      }
    };
    const timer = window.setInterval(() => void look(), AWAY_LOOK_MS);
    return () => {
      open = false;
      window.clearInterval(timer);
    };
  }, [away, workspaceId, chatId]);

  const messageCount = chat?.messages.length ?? 0;
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    if (stickRef.current) {
      el.scrollTop = el.scrollHeight;
      setHasNew(false);
    } else {
      setHasNew(true);
    }
  }, [messageCount, live, away]);

  const scrollToBottom = () => {
    const el = scrollRef.current;
    if (!el) return;
    stickRef.current = true;
    setHasNew(false);
    el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
  };

  const runTurn = useCallback(
    async (message: string, mode: WorkspaceAskMode, retry = false): Promise<'finished' | 'stopped' | 'failed'> => {
      const controller = new AbortController();
      abortRef.current = controller;
      stickRef.current = true;
      const userMessage: WorkspaceChatMessage = { role: 'user', parts: [{ type: 'text', text: message }], meta: { mode } };
      if (!retry) setChat((c) => (c ? { ...c, messages: [...c.messages, userMessage] } : c));
      setLive(emptyTurn());
      let finished: WorkspaceChatMessage | null = null;
      let turn = emptyTurn();
      let failure = 'The connection broke before the answer was finished.';
      try {
        await api.streamWorkspaceChatTurn(
          workspaceId,
          chatId,
          { message, mode, ...(retry ? { retry } : {}), ...(selectedModel ? { model: selectedModel } : {}) },
          (event) => {
            if (event.type === 'done' || event.type === 'error') {
              finished = event.message ?? null;
              return;
            }
            turn = foldEvent(turn, event);
            setLive(turn);
          },
          controller.signal,
        );
      } catch (e: unknown) {
        failure = e instanceof Error ? e.message : 'The turn failed';
      }
      if (!finished && !controller.signal.aborted) {
        // The line broke. The turn itself goes on, or its answer is already in the chat.
        const stored = await api.getWorkspaceChat(workspaceId, chatId).catch(() => null);
        if (stored && (stored.running || stored.messages[stored.messages.length - 1]?.role === 'assistant')) {
          setChat(stored);
          setAway(Boolean(stored.running));
          setLive(null);
          abortRef.current = null;
          return 'failed';
        }
      }
      const fallback: WorkspaceChatMessage = {
        role: 'assistant',
        parts: [
          ...turn.parts,
          ...(turn.liveText ? [{ type: 'text' as const, text: turn.liveText }] : []),
          ...(controller.signal.aborted ? [] : [{ type: 'error' as const, text: failure }]),
        ],
        meta: { ...turn.meta, status: controller.signal.aborted ? 'aborted' : 'error' },
      };
      setChat((c) => (c ? { ...c, messages: [...c.messages, finished ?? fallback] } : c));
      setLive(null);
      abortRef.current = null;
      api.getWorkspaceChat(workspaceId, chatId).then((c) => callbacks.current.onTitle?.(c.title)).catch(() => {});
      return controller.signal.aborted ? 'stopped' : 'finished';
    },
    [workspaceId, chatId, selectedModel],
  );

  const send = useCallback(
    async (message: string, mode: WorkspaceAskMode, retry = false) => {
      let next: { message: string; mode: WorkspaceAskMode; retry?: boolean } | undefined = { message, mode, retry };
      sendingRef.current = true;
      while (next) {
        const outcome = await runTurn(next.message, next.mode, next.retry);
        next = outcome === 'finished' ? queueRef.current.shift() : undefined;
        setQueue([...queueRef.current]);
      }
      sendingRef.current = false;
    },
    [runTurn],
  );

  useEffect(() => {
    if (!initial || initialSentRef.current || !chat) return;
    initialSentRef.current = true;
    callbacks.current.onInitialSent?.();
    void send(initial.message, initial.mode);
  }, [initial, chat, send]);

  const submit = (message: string, mode: WorkspaceAskMode) => {
    if (running) {
      queueRef.current = [...queueRef.current, { message, mode }];
      setQueue(queueRef.current);
    } else {
      void send(message, mode);
    }
  };

  // What was queued while a turn ran without this page goes on when that turn is over.
  useEffect(() => {
    if (running || sendingRef.current || !queueRef.current.length || !chat) return;
    const last = chat.messages[chat.messages.length - 1];
    if (last?.role !== 'assistant' || isUnfinished(last)) return;
    const next = queueRef.current.shift();
    setQueue([...queueRef.current]);
    if (next) void send(next.message, next.mode);
  }, [running, chat, send]);

  const stop = () => {
    void api.stopWorkspaceChatTurn(workspaceId, chatId).catch(() => toast.error('Could not stop it. Check the connection.'));
    abortRef.current?.abort();
  };

  const retryLast = () => {
    const question = [...(chat?.messages ?? [])].reverse().find((m) => m.role === 'user');
    if (!question || running) return;
    const text = question.parts.map((p) => (p.type === 'text' ? p.text : '')).join('\n');
    void send(text, (question.meta?.mode as WorkspaceAskMode | undefined) ?? 'auto', true);
  };

  const handToRaven = (message: WorkspaceChatMessage) => {
    const answer = message.parts.filter((p) => p.type === 'text').map((p) => (p as { text: string }).text).join('\n');
    const question = [...(chat?.messages ?? [])].reverse().find((m) => m.role === 'user');
    const asked = question?.parts.map((p) => (p.type === 'text' ? p.text : '')).join('\n') ?? '';
    submit(
      [
        'Carry this out as a mission. A quick pass already answered it; reuse what it found.',
        '',
        `Question: ${asked}`,
        '',
        `Answer so far: ${answer.slice(0, 4000)}`,
      ].join('\n'),
      'raven',
    );
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-[#0a0e1a]" data-testid="workspace-chat-tab">
      <div
        ref={scrollRef}
        onScroll={(e) => {
          const el = e.currentTarget;
          const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
          stickRef.current = nearBottom;
          if (nearBottom) setHasNew(false);
        }}
        className="custom-scrollbar min-h-0 flex-1 overflow-y-auto px-3 py-4 sm:px-6 sm:py-6"
      >
        <div className="mx-auto max-w-3xl">
          {loadError ? (
            <p className="text-sm text-rose-300">{loadError}</p>
          ) : !chat ? (
            <p className="flex items-center gap-2 text-sm text-slate-500">
              <Loader2 size={14} className="animate-spin" /> Loading chat...
            </p>
          ) : chat.messages.length === 0 && !running ? (
            <div className="py-4 sm:py-10 space-y-6" data-testid="workspace-chat-welcome">
              <div className="text-center space-y-2">
                <div className="mx-auto inline-flex items-center gap-1.5 rounded-full border border-white/10 bg-white/5 px-3 py-1 text-[11px] font-medium text-slate-300">
                  <Sparkles size={12} className="text-indigo-400" />
                  <span>{workspaceName || workspaceId}</span>
                  <span className="text-slate-600">/</span>
                  <button
                    type="button"
                    onClick={onOpenSecrets}
                    className={cn(
                      'inline-flex items-center gap-1 font-semibold transition-colors',
                      isDev ? 'text-emerald-300 hover:text-emerald-200' : 'text-amber-300 hover:text-amber-200',
                    )}
                  >
                    {isDev ? <ShieldCheck size={12} /> : <Lock size={12} />}
                    {isDev ? 'Dev / Curator Broker' : 'Private / Local Only'}
                  </button>
                </div>
                <h2 className="text-lg sm:text-xl font-semibold text-white">
                  What would you like to build or explore?
                </h2>
                <p className="mx-auto max-w-lg text-xs sm:text-sm text-slate-400">
                  Chat directly with Jarvis, run local Raven missions, or type <span className="font-mono text-indigo-300">/</span> for tools &amp; integrations.
                </p>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
                {QUICK_ACTIONS.map((card) => {
                  const Icon = card.icon;
                  const locked = Boolean(card.devOnly && !isDev);
                  return (
                    <button
                      key={card.id}
                      type="button"
                      onClick={() => {
                        if (locked) {
                          onOpenSecrets?.();
                          return;
                        }
                        if (card.prompt.endsWith(' ')) {
                          setDraftSeed({ text: card.prompt, mode: card.mode, seq: Date.now() });
                        } else {
                          submit(card.prompt, card.mode);
                        }
                      }}
                      data-testid={`ws-quick-${card.id}`}
                      className={cn(
                        'group flex min-h-20 flex-col items-start justify-between rounded-2xl border p-3.5 text-left transition-all',
                        locked
                          ? 'border-white/10 bg-white/[0.02] text-slate-400 hover:bg-white/[0.05]'
                          : card.accent,
                      )}
                    >
                      <div className="flex w-full items-center justify-between gap-2">
                        <span className="inline-flex items-center gap-1.5 text-xs font-semibold">
                          <Icon size={14} />
                          {card.title}
                        </span>
                        {locked && <Lock size={12} className="text-slate-500" />}
                      </div>
                      <p className="mt-1.5 text-[11px] leading-snug text-slate-400">
                        {locked ? 'Private workspace: tap to opt into Dev in Privacy settings' : card.subtitle}
                      </p>
                    </button>
                  );
                })}
              </div>
            </div>
          ) : (
            <ChatTranscript messages={chat.messages} live={shownLive} onHandToRaven={handToRaven} onRetry={retryLast} />
          )}
        </div>
      </div>
      <div className="relative shrink-0 border-t border-white/10 bg-[#0c1120] px-3 py-2.5 sm:px-6 sm:py-3">
        {isPhone && hasNew && (
          <button
            type="button"
            onClick={scrollToBottom}
            className="absolute -top-11 left-1/2 z-10 flex min-h-9 -translate-x-1/2 items-center gap-1 rounded-full border border-indigo-400/40 bg-[#182044] px-3 text-xs font-medium text-indigo-100 shadow-lg"
          >
            <ArrowDown size={14} /> New messages
          </button>
        )}
        <div className="mx-auto max-w-3xl">
          <ChatComposer
            onSend={submit}
            running={running}
            onStop={stop}
            queued={queue.map((q) => q.message)}
            onUnqueue={(i) => {
              queueRef.current = queueRef.current.filter((_, idx) => idx !== i);
              setQueue(queueRef.current);
            }}
            workspacePrivacy={workspacePrivacy}
            draftSeed={draftSeed}
            availableModels={availableModels}
            selectedModel={selectedModel}
            onSelectModel={onSelectModel}
            autoFocus
          />
        </div>
      </div>
    </div>
  );
}
