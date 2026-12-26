import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { ArrowDown, Check, CheckCheck, Copy, CornerUpLeft, Pencil, RotateCcw, SmilePlus, Sparkles, Trash2 } from 'lucide-react';
import toast from 'react-hot-toast';
import ChatLinkCard from './ChatLinkCard';
import EnvelopeBody from './EnvelopeBody';
import UserAvatar from '../UserAvatar';
import { findFamilyMember, nameColour, type FamilyLookup } from './familyDirectory';
import {
  groupIntoRuns,
  isEmojiOnly,
  JARVIS_ID,
  messageLink,
  plainText,
  QUICK_REACTIONS,
  receiptFor,
  sameDay,
  timeLabel,
  type MessageRun,
  type Reactor,
  type TalkMessage,
} from './chatModel';
import { readEffect } from '../../lib/messageEffects';
import DayDivider from '../conversation/DayDivider';
import { FAMILY_LOOK } from '../conversation/looks';
import MessageBubble from '../conversation/MessageBubble';
import ReactionBurst from '../conversation/ReactionBurst';
import ReactionChips from '../conversation/ReactionChips';
import ReplyQuote from '../conversation/ReplyQuote';
import TypingIndicator from '../conversation/TypingIndicator';

/** How close to the bottom still counts as "reading the latest". */
const AT_BOTTOM_PX = 80;

interface MessageThreadProps {
  /** Which conversation this is: an effect plays once per conversation and message. */
  conversation: string;
  messages: TalkMessage[];
  myActorIds: ReadonlySet<string>;
  isGroup: boolean;
  /** Who is who, for each sender's picture. */
  people?: FamilyLookup;
  /** Everyone has read up to this id: drives "Read" under your latest message. */
  lastCommonRead?: number;
  /** Your read marker when the conversation was opened: the "New messages" line. */
  unreadAfter?: number;
  jarvisThinking: boolean;
  reactionCounts: (message: TalkMessage) => Record<string, number>;
  onReact: (message: TalkMessage, emoji: string) => void;
  /** Who reacted with what, asked when a chip is held. */
  loadReactors?: (message: TalkMessage) => Promise<Record<string, Reactor[]>>;
  onReply: (message: TalkMessage) => void;
  onEdit: (message: TalkMessage) => void;
  onDelete: (message: TalkMessage) => void;
  onRetry: (message: TalkMessage) => void;
  onDiscard: (message: TalkMessage) => void;
  emptyText: string;
  /** Fetch older messages; omitted when there are none (or no more) to show. */
  onLoadEarlier?: () => void;
  loadingEarlier?: boolean;
}

const distanceToEnd = (feed: HTMLElement) => feed.scrollHeight - feed.scrollTop - feed.clientHeight;
const sizeOf = (feed: HTMLElement) => `${feed.clientWidth}x${feed.clientHeight}/${feed.scrollHeight}`;

export default function MessageThread({
  conversation,
  messages,
  myActorIds,
  isGroup,
  people,
  lastCommonRead,
  unreadAfter,
  jarvisThinking,
  reactionCounts,
  onReact,
  loadReactors,
  onReply,
  onEdit,
  onDelete,
  onRetry,
  onDiscard,
  emptyText,
  onLoadEarlier,
  loadingEarlier = false,
}: MessageThreadProps) {
  const feedRef = useRef<HTMLDivElement | null>(null);
  const contentRef = useRef<HTMLDivElement | null>(null);
  const dividerRef = useRef<HTMLDivElement | null>(null);
  const atBottomRef = useRef(true);
  /** Where the feed stood at its last scroll. Only scrolling up leaves the newest message: gliding down to it does not. */
  const lastTopRef = useRef(0);
  const sizeRef = useRef('');
  const [unseen, setUnseen] = useState(0);
  const [activeKey, setActiveKey] = useState<string | null>(null);

  const runs = groupIntoRuns(messages, myActorIds);

  // The first message from someone else after your read marker.
  const firstUnreadId =
    unreadAfter === undefined
      ? undefined
      : runs
          .filter((run) => !run.mine && !run.system)
          .flatMap((run) => run.messages)
          .find((m) => typeof m.id === 'number' && m.id > unreadAfter)?.id;

  // "Read"/"Sent" goes under your most recent message only, as in iMessage.
  const mineInOrder = runs.filter((run) => run.mine).flatMap((run) => run.messages);
  const myLatest = mineInOrder[mineInOrder.length - 1];

  const scrollToBottom = (smooth = false) => {
    const feed = feedRef.current;
    if (!feed) return;
    if (typeof feed.scrollTo === 'function') feed.scrollTo({ top: feed.scrollHeight, behavior: smooth ? 'smooth' : 'auto' });
    else feed.scrollTop = feed.scrollHeight;
    atBottomRef.current = true;
    setUnseen(0);
  };

  // The panel remounts this per conversation (key). It opens at the "New
  // messages" line when there is one, else at the latest message -- once the
  // messages are there: they usually arrive just after the thread first draws,
  // and positioning on mount alone left it parked at the top.
  const positionedRef = useRef(false);
  useLayoutEffect(() => {
    if (positionedRef.current || messages.length === 0) return;
    positionedRef.current = true;
    const feed = feedRef.current;
    if (!feed) return;
    // Move only the feed. scrollIntoView also scrolls every scrollable
    // ancestor -- the page itself on a wide screen -- which pushed the chat
    // header and the Family title up under the app bar.
    const divider = dividerRef.current;
    if (divider) {
      feed.scrollTop += divider.getBoundingClientRect().top - feed.getBoundingClientRect().top - 8;
    } else {
      feed.scrollTop = feed.scrollHeight;
    }
    atBottomRef.current = distanceToEnd(feed) < AT_BOTTOM_PX;
    sizeRef.current = sizeOf(feed);
    lastTopRef.current = feed.scrollTop;
  }, [messages.length]);

  // Older messages loaded above: keep the one being read where it was.
  const firstId = messages[0]?.id;
  const lastId = messages[messages.length - 1]?.id;
  const anchorRef = useRef({ firstId, lastId, height: 0 });
  useLayoutEffect(() => {
    const feed = feedRef.current;
    const before = anchorRef.current;
    if (feed && positionedRef.current && firstId !== before.firstId && lastId === before.lastId) {
      feed.scrollTop += feed.scrollHeight - before.height;
    }
    anchorRef.current = { firstId, lastId, height: feed?.scrollHeight ?? 0 };
  });

  // New messages follow you only if you were already at the bottom or sent
  // them yourself; otherwise they wait behind a "N new" pill. Keyed on the
  // newest message, not the count: the feed is a window of the latest
  // messages, so once a conversation is longer than it the count stops
  // changing while messages keep arriving.
  const lastSeenRef = useRef(lastId);
  useEffect(() => {
    const previous = lastSeenRef.current;
    lastSeenRef.current = lastId;
    if (!positionedRef.current || previous === undefined || lastId === previous) return;
    const at = messages.findIndex((m) => m.id === previous);
    const added = at >= 0 ? messages.length - 1 - at : 1;
    if (added <= 0) return;
    const last = messages[messages.length - 1];
    if (atBottomRef.current || last?.pending) scrollToBottom(true);
    else setUnseen((n) => n + added);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed on the newest message
  }, [lastId]);

  useEffect(() => {
    if (jarvisThinking && atBottomRef.current) scrollToBottom(true);
  }, [jarvisThinking]);

  // A card that arrives makes its message taller: whoever reads the newest message stays there.
  const stayAtNewest = useCallback(() => {
    const feed = feedRef.current;
    if (feed && positionedRef.current && atBottomRef.current) feed.scrollTop = feed.scrollHeight;
  }, []);

  const onScroll = () => {
    const feed = feedRef.current;
    if (!feed) return;
    const resized = sizeRef.current !== sizeOf(feed); // the layout moved it, not the reader
    const up = feed.scrollTop < lastTopRef.current;
    sizeRef.current = sizeOf(feed);
    lastTopRef.current = feed.scrollTop;
    if (distanceToEnd(feed) < AT_BOTTOM_PX) atBottomRef.current = true;
    else if (up && !resized) atBottomRef.current = false;
    if (atBottomRef.current) setUnseen(0);
  };

  // The box below grows with what is typed, a keyboard opens, a picture or a font arrives in
  // a message: the same holds then. The messages are watched too, not only the window onto them.
  useEffect(() => {
    const feed = feedRef.current;
    if (!feed || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(stayAtNewest);
    observer.observe(feed);
    if (contentRef.current) observer.observe(contentRef.current);
    return () => observer.disconnect();
  }, [stayAtNewest]);

  // A reaction plays over its message once, mine at the tap and anyone else's when it arrives:
  // whenever a message already on screen has more of an emoji than before.
  const [burst, setBurst] = useState<{ n: number; message: number; emoji: string } | null>(null);
  const countsRef = useRef<Map<number, Record<string, number>> | null>(null);
  useEffect(() => {
    const before = countsRef.current;
    const now = new Map<number, Record<string, number>>();
    for (const message of messages) {
      if (typeof message.id !== 'number') continue;
      const counts = reactionCounts(message);
      now.set(message.id, counts);
      const known = before?.get(message.id);
      const added = known && Object.keys(counts).find((emoji) => counts[emoji] > (known[emoji] ?? 0));
      // eslint-disable-next-line react-hooks/set-state-in-effect -- something new arrived: one animation starts
      if (added) setBurst((last) => ({ n: (last?.n ?? 0) + 1, message: message.id as number, emoji: added }));
    }
    countsRef.current = now;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only when the messages change
  }, [messages]);
  const burstDone = useCallback(() => setBurst(null), []);

  const copy = async (message: TalkMessage) => {
    try {
      await navigator.clipboard.writeText(plainText(message.message));
      toast.success('Copied');
    } catch {
      toast.error('Could not copy');
    }
  };

  const done = (fn: (message: TalkMessage) => void) => (message: TalkMessage) => {
    setActiveKey(null);
    fn(message);
  };

  return (
    <div className="relative min-h-0 flex-1">
      <div
        ref={feedRef}
        // Every scroller of the app glides (index.css); a chat is at its newest message at once.
        style={{ scrollBehavior: 'auto' }}
        onScroll={onScroll}
        className="h-full overflow-y-auto overscroll-contain px-3 py-3 sm:px-4"
        data-testid="chat-feed"
        role="log"
        aria-live="polite"
        aria-label="Messages"
      >
        <div ref={contentRef} className="flow-root">
        {onLoadEarlier && messages.length > 0 && (
          <div className="mb-2 flex justify-center">
            <button
              type="button"
              onClick={onLoadEarlier}
              disabled={loadingEarlier}
              className="min-h-11 rounded-full bg-white/5 px-4 text-xs font-medium text-slate-300 hover:bg-white/10 disabled:opacity-60"
            >
              {loadingEarlier ? 'Loading...' : 'Show earlier messages'}
            </button>
          </div>
        )}
        {runs.map((run, index) => {
          const first = run.messages[0];
          const prevRun = runs[index - 1];
          const prevStamp = prevRun?.messages[prevRun.messages.length - 1]?.timestamp;
          const newDay = first.timestamp && (!prevRun || !sameDay(prevStamp, first.timestamp));
          const unreadHere = firstUnreadId !== undefined && run.messages.some((m) => m.id === firstUnreadId);
          return (
            <Fragment key={run.key}>
              {newDay && <DayDivider timestamp={first.timestamp as number} look={FAMILY_LOOK} />}
              {unreadHere && (
                <div ref={dividerRef} className="my-3 flex items-center gap-3" role="separator" data-testid="unread-divider">
                  <span className="h-px flex-1 bg-purple-400/40" />
                  <span className="text-xs font-semibold uppercase tracking-wider text-purple-300">New messages</span>
                  <span className="h-px flex-1 bg-purple-400/40" />
                </div>
              )}
              {run.system ? (
                <p className="my-2 text-center text-xs text-slate-500">
                  <EnvelopeBody raw={first.message} fallback={first.system_message} parameters={first.parameters} />
                </p>
              ) : (
                <Run
                  conversation={conversation}
                  run={run}
                  isGroup={isGroup}
                  people={people}
                  myActorIds={myActorIds}
                  activeKey={activeKey}
                  receiptMessage={myLatest}
                  lastCommonRead={lastCommonRead}
                  reactionCounts={reactionCounts}
                  loadReactors={loadReactors}
                  onToggle={(key) => setActiveKey((current) => (current === key ? null : key))}
                  onReact={(message, emoji) => {
                    setActiveKey(null);
                    onReact(message, emoji);
                  }}
                  onReply={done(onReply)}
                  onEdit={done(onEdit)}
                  onDelete={done(onDelete)}
                  onCopy={done((message) => void copy(message))}
                  onRetry={onRetry}
                  onDiscard={onDiscard}
                  onCardSettled={stayAtNewest}
                  burst={burst}
                  onBurstDone={burstDone}
                />
              )}
            </Fragment>
          );
        })}

        {jarvisThinking && (
          <TypingIndicator
            testId="jarvis-thinking"
            avatar={<JarvisAvatar />}
            label="Jarvis is thinking..."
            bubble="border border-fuchsia-400/30 bg-gradient-to-br from-fuchsia-500/15 to-indigo-500/15"
            dot="bg-fuchsia-300"
          />
        )}

        {messages.length === 0 && !jarvisThinking && <p className="py-10 text-center text-sm text-slate-500">{emptyText}</p>}
        </div>
      </div>

      {unseen > 0 && (
        <button
          type="button"
          onClick={() => scrollToBottom(true)}
          className="absolute bottom-3 left-1/2 flex -translate-x-1/2 items-center gap-1.5 rounded-full border border-purple-400/40 bg-slate-900/95 px-3 py-1.5 text-xs font-semibold text-purple-200 shadow-lg"
          aria-label={`${unseen} new message${unseen === 1 ? '' : 's'}, jump to latest`}
        >
          <ArrowDown size={13} /> {unseen} new
        </button>
      )}
    </div>
  );
}

function JarvisAvatar() {
  return (
    <span
      aria-hidden
      className="mb-5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-fuchsia-500 to-indigo-500 text-white shadow"
    >
      <Sparkles size={14} />
    </span>
  );
}

interface RunProps {
  conversation: string;
  run: MessageRun;
  isGroup: boolean;
  people?: FamilyLookup;
  myActorIds: ReadonlySet<string>;
  activeKey: string | null;
  receiptMessage?: TalkMessage;
  lastCommonRead?: number;
  reactionCounts: (message: TalkMessage) => Record<string, number>;
  loadReactors?: (message: TalkMessage) => Promise<Record<string, Reactor[]>>;
  onToggle: (key: string) => void;
  onReact: (message: TalkMessage, emoji: string) => void;
  onReply: (message: TalkMessage) => void;
  onEdit: (message: TalkMessage) => void;
  onDelete: (message: TalkMessage) => void;
  onCopy: (message: TalkMessage) => void;
  onRetry: (message: TalkMessage) => void;
  onDiscard: (message: TalkMessage) => void;
  onCardSettled: () => void;
  /** The reaction being played, over whichever message it belongs to. */
  burst: { n: number; message: number; emoji: string } | null;
  onBurstDone: () => void;
}

function messageKey(message: TalkMessage, index: number): string {
  return String(message.id ?? `${message.timestamp}-${index}`);
}

function Run({
  conversation,
  run,
  isGroup,
  people,
  myActorIds,
  activeKey,
  receiptMessage,
  lastCommonRead,
  reactionCounts,
  loadReactors,
  onToggle,
  onReact,
  onReply,
  onEdit,
  onDelete,
  onCopy,
  onRetry,
  onDiscard,
  onCardSettled,
  burst,
  onBurstDone,
}: RunProps) {
  const { mine } = run;
  const jarvis = run.authorId === JARVIS_ID;
  const person = people ? findFamilyMember(people, run.authorId, run.author) : undefined;
  const showName = !mine && (isGroup || jarvis);
  const lastIndex = run.messages.length - 1;
  const last = run.messages[lastIndex];
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);

  return (
    <div className={`mb-2 flex items-end gap-2 ${mine ? 'justify-end' : 'justify-start'}`}>
      {!mine &&
        (jarvis ? (
          <JarvisAvatar />
        ) : (
          <span className="mb-5 shrink-0">
            <UserAvatar
              username={person?.username ?? run.authorId ?? run.author}
              avatar={person?.avatar}
              name={person?.display_name ?? run.author}
              size={32}
            />
          </span>
        ))}
      <div className={`flex min-w-0 max-w-[82%] flex-col sm:max-w-[70%] ${mine ? 'items-end' : 'items-start'}`}>
        {showName && (
          <span
            className={`mb-0.5 ml-3 inline-flex items-center gap-1 text-[12px] font-semibold ${jarvis ? 'text-fuchsia-300' : ''}`}
            style={jarvis ? undefined : { color: nameColour(run.author) }}
          >
            {run.author}
            {jarvis && <span className="rounded-full bg-fuchsia-500/20 px-1.5 text-xs uppercase tracking-wider">AI</span>}
          </span>
        )}
        {run.messages.map((message, index) => {
          const key = messageKey(message, index);
          const isLast = index === lastIndex;
          const counts = reactionCounts(message);
          const hasReactions = Object.keys(counts).length > 0;
          const hasFile = Object.values(message.parameters || {}).some((p) => p.type === 'file');
          const emojiOnly = isEmojiOnly(message.message) && !message.parent && !hasFile;
          const canAct = typeof message.id === 'number' && !message.pending && !message.deleted;
          const canChange = canAct && mine && !hasFile;
          const corner = mine ? (isLast ? 'rounded-br-md' : 'rounded-br-lg') : isLast ? 'rounded-bl-md' : 'rounded-bl-lg';
          const tone = message.deleted
            ? 'border border-dashed border-white/15 bg-transparent italic text-slate-500'
            : mine
              ? message.pending === 'failed'
                ? 'bg-rose-500/20 text-slate-100'
                : undefined
              : jarvis
                ? 'border border-fuchsia-400/30 bg-gradient-to-br from-fuchsia-500/15 to-indigo-500/15 text-slate-100'
                : undefined;
          const effect = message.deleted ? undefined : readEffect(message.effect);
          const link = messageLink(message);
          const open = activeKey === key;
          return (
            <div key={key} data-focus-id={typeof message.id === 'number' ? `msg-${message.id}` : undefined} className={`group relative flex w-full flex-col ${mine ? 'items-end' : 'items-start'} ${index > 0 ? 'mt-0.5' : ''}`}>
              <div className={`flex max-w-full items-center gap-1 ${mine ? 'flex-row-reverse' : ''}`}>
                <MessageBubble
                  look={FAMILY_LOOK}
                  own={mine}
                  tone={tone}
                  emojiOnly={emojiOnly}
                  ringed={open}
                  // Mine plays once it is delivered: the bubble on its way is replaced by the real one within a moment.
                  effect={effect && { kind: effect, id: `${conversation}:${key}`, sentAt: message.timestamp, play: !message.pending }}
                  role="button"
                  tabIndex={0}
                  onClick={() => canAct && onToggle(key)}
                  onKeyDown={(event) => {
                    if ((event.key === 'Enter' || event.key === ' ') && canAct && event.target === event.currentTarget) {
                      event.preventDefault();
                      onToggle(key);
                    }
                  }}
                  title="Tap to react"
                  className={`cursor-pointer ${emojiOnly ? '' : `max-w-full ${corner} ${message.pending === 'sending' ? 'opacity-70' : ''}`}`}
                >
                  {message.parent && (
                    <ReplyQuote own={mine} look={FAMILY_LOOK} title={message.parent.actor_display_name} text={plainText(message.parent.message)} />
                  )}
                  <EnvelopeBody
                    raw={message.message}
                    fallback={message.system_message}
                    parameters={message.parameters}
                    myActorIds={myActorIds}
                    voice={message.message_type === 'voice-message'}
                  />
                  {message.last_edit_time && !message.deleted && <span className="ml-1.5 text-xs opacity-60">(edited)</span>}
                  {link && <ChatLinkCard key={link} room={conversation} url={link} own={mine} onSettled={onCardSettled} />}
                  {burst && burst.message === message.id && <ReactionBurst key={burst.n} emoji={burst.emoji} onDone={onBurstDone} />}
                </MessageBubble>
                {canAct && (
                  <span className="hidden shrink-0 items-center gap-0.5 opacity-0 transition group-hover:opacity-100 focus-within:opacity-100 md:flex">
                    <IconAction label="React" onClick={() => onToggle(key)}><SmilePlus size={15} /></IconAction>
                    <IconAction label="Reply" onClick={() => onReply(message)}><CornerUpLeft size={15} /></IconAction>
                  </span>
                )}
              </div>

              {hasReactions && (
                <ReactionChips
                  message={message}
                  counts={counts}
                  mine={mine}
                  canAct={canAct}
                  myActorIds={myActorIds}
                  onReact={onReact}
                  loadReactors={loadReactors}
                />
              )}

              {open && (
                <div
                  className={`z-10 mt-1 flex flex-wrap items-center gap-1 rounded-3xl border border-white/10 bg-slate-900/95 p-1 shadow-xl ${mine ? 'self-end' : 'self-start'}`}
                  data-testid="reaction-bar"
                >
                  {QUICK_REACTIONS.map((emoji) => (
                    <button
                      key={emoji}
                      type="button"
                      aria-label={`React ${emoji}`}
                      aria-pressed={Boolean(message.reactions_self?.includes(emoji))}
                      className={`min-h-11 min-w-11 rounded-full text-xl transition hover:scale-125 hover:bg-white/10 sm:min-h-10 sm:min-w-10 ${
                        message.reactions_self?.includes(emoji) ? 'bg-purple-500/30 ring-1 ring-purple-400/60' : ''
                      }`}
                      onClick={() => onReact(message, emoji)}
                    >
                      {emoji}
                    </button>
                  ))}
                  <span className="mx-0.5 h-6 w-px bg-white/10" aria-hidden />
                  <IconAction label="Reply" onClick={() => onReply(message)}><CornerUpLeft size={16} /></IconAction>
                  <IconAction label="Copy" onClick={() => onCopy(message)}><Copy size={16} /></IconAction>
                  {canChange && (
                    <>
                      <IconAction label="Edit" onClick={() => onEdit(message)}><Pencil size={16} /></IconAction>
                      <IconAction label="Delete" onClick={() => setConfirmDelete(key)}><Trash2 size={16} /></IconAction>
                    </>
                  )}
                </div>
              )}

              {confirmDelete === key && (
                <div className="mt-1 flex items-center gap-2 rounded-full border border-rose-400/30 bg-rose-500/10 px-3 py-1 text-xs text-rose-200" role="alert">
                  Delete for everyone?
                  <button
                    type="button"
                    className="font-semibold underline"
                    onClick={() => {
                      setConfirmDelete(null);
                      onDelete(message);
                    }}
                  >
                    Delete
                  </button>
                  <button type="button" className="text-slate-300" onClick={() => setConfirmDelete(null)}>
                    Cancel
                  </button>
                </div>
              )}

              {message.pending === 'failed' && (
                <span className="mt-0.5 flex items-center gap-2 text-xs text-rose-300">
                  Not sent
                  <button type="button" className="inline-flex items-center gap-1 underline" onClick={() => onRetry(message)}>
                    <RotateCcw size={11} /> Retry
                  </button>
                  <button type="button" aria-label="Discard unsent message" onClick={() => onDiscard(message)}>
                    <Trash2 size={11} />
                  </button>
                </span>
              )}
            </div>
          );
        })}
        <span className={`mt-0.5 flex items-center gap-1.5 px-2 text-xs text-slate-500 ${mine ? 'justify-end' : ''}`}>
          {last.timestamp && last.pending !== 'sending' ? timeLabel(last.timestamp) : ''}
          {mine && receiptMessage && run.messages.includes(receiptMessage) && (
            <Receipt state={receiptFor(receiptMessage, lastCommonRead)} />
          )}
        </span>
      </div>
    </div>
  );
}

function Receipt({ state }: { state: ReturnType<typeof receiptFor> }) {
  if (state === 'failed') return null;
  if (state === 'sending') return <span data-testid="receipt">Sending...</span>;
  if (state === 'read')
    return (
      <span className="inline-flex items-center gap-0.5 font-semibold text-purple-300" data-testid="receipt">
        <CheckCheck size={12} /> Read
      </span>
    );
  return (
    <span className="inline-flex items-center gap-0.5" data-testid="receipt">
      <Check size={12} /> Sent
    </span>
  );
}

function IconAction({ label, onClick, children }: { label: string; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={onClick}
      className="flex min-h-9 min-w-9 items-center justify-center rounded-full text-slate-400 hover:bg-white/10 hover:text-slate-100"
    >
      {children}
    </button>
  );
}
