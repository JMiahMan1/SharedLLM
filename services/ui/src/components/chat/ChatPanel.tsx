import { useOfflineMode } from '../../hooks/useOfflineMode';
import FamilyMesh from '../../plugins/familyMesh';
import { roomOfflineMessages } from '../../lib/offlineChat';
import { OfflineChatNotice, OfflineRoomComposer, OfflineRoomMessages } from './OfflineRoom';
import { useOfflineChat } from './useOfflineChat';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Capacitor } from '@capacitor/core';
import ChatNotify from '../../plugins/chatNotify';
import { useKeyboardSafeHeight } from '../../lib/useKeyboardSafeHeight';
import { blobToBase64 } from '../../lib/base64';
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { BookOpen, Brush, ChevronLeft, Gamepad2, ImageIcon, Info, Lock, Phone, Plus, Puzzle, Sparkles, Square, Video, X } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../services/api';
import type { ExecutionResponse } from '../../types/api';
import { useConversationSendAs } from './sendAsPref';
import ConversationList from './ConversationList';
import ConversationInfo from './ConversationInfo';
import { canSeeBeloved } from '../../lib/beloved/access';
import NewChatSheet from './NewChatSheet';
import NewPrivateChatSheet from './NewPrivateChatSheet';
import { OpenPrivateBackup } from './PrivateChatBackup';
import PrivateChatThread from './PrivateChatThread';
import { deviceUnlockPlugin } from '../../plugins/deviceUnlock';
import { privatePreviewPlugin } from '../../plugins/privatePreview';
import { forgetLockAfter, lockNow } from '../../lib/privateChatSession';
import { errorText, mayUsePrivateChat } from './privateChatModel';
import { chatShortcutPlugin, chatShortcutSupported } from '../../plugins/chatShortcut';
import { CHAT_SHORTCUT_GONE, belovedShortcutId, belovedShortcutRequest, chatShortcutId, chatShortcutRequest, chatShortcutTarget, type ChatShortcutTarget } from './chatShortcut';
import { avatarIconPng } from '../../lib/avatarIcon';
import ConversationAvatar from './ConversationAvatar';
import VerseBanner from './VerseBanner';
import { verseShareText } from '../../lib/verseShare';
import { useFamilyDirectory } from './familyDirectory';
import { useCall } from '../../context/CallContext';
import MessageThread from './MessageThread';
import { useTalkLongPoll, type LongPollWait } from './useTalkLongPoll';
import Composer from './Composer';
import PollStrip, { type TalkPoll } from './PollStrip';
import {
  asksJarvis,
  detailList,
  isAssistant,
  isHiddenUpdate,
  MAX_ATTACHMENT_BYTES,
  newestMessageId,
  reactionCounts,
  sortMessages,
  toggleReaction,
  type ReactionState,
  type Reactor,
  gameRunning,
  type TalkConversation,
  type TalkMessage,
} from './chatModel';

const EMPTY_ARRAY: never[] = [];

/** How long to show "Jarvis is thinking" before giving up on an answer. */
const JARVIS_WAIT_MS = 3 * 60 * 1000;
const RECENT_SEND_MS = 15 * 1000;
/** Messages loaded per conversation, and each "Show earlier" step (Talk's cap is 200). */
const PAGE = 50;
const MAX_HISTORY = 200;

interface ChatPanelProps {
  className?: string;
  /** Open another part of the Family hub (the Games or Create tab). */
  onOpenTab?: (tab: 'games' | 'create') => void;
}

/**
 * Family chat on Nextcloud Talk, with Jarvis in the room.
 *
 * Laid out like the messengers people already know (WhatsApp, Messenger,
 * iMessage): an inbox and a thread, which on a phone are two screens with a
 * back button and on a wide screen sit side by side. Text, photos, files,
 * voice notes, replies, reactions, edits and polls go through Talk, so these
 * are the same conversations the family uses in Nextcloud. The parents' private
 * chat is the exception: its sealed messages are kept by the gateway, not Talk
 * (services/gateway/private_chat_messages.py). Calls are different:
 * the phone button starts a peer-to-peer call inside Jarvis, signalled by the
 * gateway. Starting a message with @Jarvis asks the assistant, which answers in
 * the thread.
 */
/** The private chat waits on the gateway's store, not on Talk. */
const waitPrivate: LongPollWait = (token, lastId, wait, signal) => api.waitPrivateMessages(token, lastId, wait, signal);

export default function ChatPanel({ className = '', onOpenTab }: ChatPanelProps) {
  const queryClient = useQueryClient();
  const [selectedToken, setSelectedToken] = useState('');
  // 'auto' until the reader picks: a phone opens straight into the default
  // conversation when one is set, otherwise on the list.
  const [mobileView, setMobileView] = useState<'auto' | 'list' | 'thread'>('auto');
  const [infoOpen, setInfoOpen] = useState(false);
  const [newChatOpen, setNewChatOpen] = useState(false);
  const [replyTo, setReplyTo] = useState<TalkMessage | null>(null);
  const [editing, setEditing] = useState<TalkMessage | null>(null);
  const [pending, setPending] = useState<Record<string, TalkMessage[]>>({});
  const [staged, setStaged] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);
  const [jarvisAsked, setJarvisAsked] = useState<Record<string, number>>({});
  const [now, setNow] = useState(() => Date.now());
  const [unreadMarkers, setUnreadMarkers] = useState<Record<string, number | undefined>>({});
  const [showPollForm, setShowPollForm] = useState(false);
  const [pollQuestion, setPollQuestion] = useState('');
  const [pollOptions, setPollOptions] = useState(['', '']);
  const [historyLimit, setHistoryLimit] = useState<Record<string, number>>({});
  const [newPrivateOpen, setNewPrivateOpen] = useState(false);
  /** "Open a backup file" from the create sheet: a parent whose chat is not on this server (a new phone or server). */
  const [backupOpen, setBackupOpen] = useState(false);
  // The key of a private chat just created, handed to its thread once so the creator is not asked again at once.
  const [createdKey, setCreatedKey] = useState<{ token: string; key: CryptoKey } | null>(null);
  // Which private chats are unlocked, per chat: a chat just switched to is locked until its
  // own thread says otherwise, so it never starts fetching on the previous chat's unlock.
  const [unlockedChats, setUnlockedChats] = useState<Readonly<Record<string, boolean>>>({});
  const setPrivateUnlocked = useCallback(
    (token: string, unlocked: boolean) =>
      setUnlockedChats((current) => (Boolean(current[token]) === unlocked ? current : { ...current, [token]: unlocked })),
    [],
  );
  const forgetCreatedKey = useCallback(() => setCreatedKey(null), []);
  const { startCall } = useCall();

  const threadRef = useRef<HTMLElement | null>(null);
  // Keep the composer above the phone keyboard (iOS does not resize the page for it).
  const keyboardHeight = useKeyboardSafeHeight(threadRef);

  const { data: me } = useQuery({ queryKey: ['me'], queryFn: () => api.getMe(), staleTime: 300_000 });
  const { offline } = useOfflineMode();
  // The offline chat (Settings > Nearby & offline): every room works with no internet, through nearby family phones.
  const offlineChat = useOfflineChat();
  const isAdmin = Boolean(me?.is_admin);
  const people = useFamilyDirectory();
  const myActorIds = useMemo(
    () => new Set([me?.nextcloud_user, me?.username].filter((v): v is string => Boolean(v)).map((v) => v.toLowerCase())),
    [me?.nextcloud_user, me?.username],
  );

  const {
    data: talkConversations = EMPTY_ARRAY,
    dataUpdatedAt: conversationsAt,
    isSuccess: conversationsLoaded,
    isPlaceholderData: conversationsStale,
    isFetching: loadingConversations,
    isError: conversationsError,
    error: conversationsErrorObj,
    refetch: refetchConversations,
  } = useQuery<ExecutionResponse, Error, TalkConversation[]>({
    queryKey: ['talk-conversations'],
    queryFn: async () => {
      const response = await api.getTalkConversations();
      if (response.status === 'FAILURE') {
        throw new Error(response.message || 'Could not load conversations');
      }
      return response;
    },
    refetchInterval: 15000,
    retry: false,
    placeholderData: keepPreviousData,
    select: (response) => detailList<TalkConversation>(response, 'conversations'),
  });

  // With no internet and nothing fetched yet, the inbox is the rooms this phone can use offline.
  const conversations = useMemo<TalkConversation[]>(
    () =>
      talkConversations.length > 0 || !offline || !offlineChat.enabled
        ? talkConversations
        : offlineChat.rooms.map((r) => ({ token: r.room, display_name: r.name, type: r.type })),
    [talkConversations, offline, offlineChat.enabled, offlineChat.rooms],
  );
  // Online, the phone fetches its rooms' offline keys again whenever the chat list changes
  // (a new chat, someone joined or left), so every room is ready before the internet goes.
  const roomList = talkConversations.map((c) => c.token).sort().join(',');
  const meshOn = offlineChat.enabled;
  useEffect(() => {
    if (!meshOn || offline || !roomList) return;
    void FamilyMesh.refreshRooms().catch(() => undefined);
  }, [meshOn, offline, roomList]);

  const conversationsErrorMessage = conversationsErrorObj?.message?.toLowerCase().includes('timeout')
    ? 'The family server is taking too long to answer.'
    : conversationsErrorObj?.message || 'Could not load conversations.';

  // The conversation set to open on launch, if it still exists.
  const defaultToken = conversations.some((c) => c.token === me?.chat_default_token) ? (me?.chat_default_token ?? '') : '';
  // Fall back to the first conversation so a wide screen is never blank.
  const activeToken = selectedToken || defaultToken || conversations[0]?.token || '';
  const showThread = mobileView === 'thread' || (mobileView === 'auto' && Boolean(defaultToken));
  const activeConversation = conversations.find((c) => c.token === activeToken);
  const isGroup = activeConversation?.type !== 1;
  const isPrivate = Boolean(activeConversation?.private);

  // A reply, an edit, staged files and a half-written poll belong to the
  // conversation they were started in. select() drops them, but a tapped
  // notification (?chat=) or a conversation that disappears also changes the
  // conversation on screen, and the reply then went to the wrong room. The
  // unsent text is kept per conversation (the composer swaps it).
  const [drafts] = useState(() => new Map<string, string>());
  const [shownToken, setShownToken] = useState(activeToken);
  if (shownToken !== activeToken) {
    setShownToken(activeToken);
    if (shownToken) {
      setReplyTo(null);
      setEditing(null);
      setStaged([]);
      setShowPollForm(false);
    }
  }

  // The parents' private chats: who may start one, and each chat's key parameters.
  const privateStatus = useQuery({
    queryKey: ['private-chat-status'],
    queryFn: async () => {
      const status = await api.getPrivateChatStatus();
      // An answer without the lists is a server fault: shown as one, never a broken chat page.
      if (!status || !Array.isArray(status.chats) || !Array.isArray(status.partners)) {
        throw new Error('The private chat service gave an answer this app cannot read.');
      }
      return status;
    },
    staleTime: 60_000,
    retry: false,
    // Only an adult father or mother ever asks; nobody else hears of the feature.
    enabled: mayUsePrivateChat(me),
  });
  const privateInfo = privateStatus.data?.chats.find((c) => c.token === activeToken);
  // Whose messages are the gateway's own: a private chat, known from the inbox, the status, or the
  // creation just made (before the inbox is fetched again). Its messages never go through Talk.
  const [startedPrivate, setStartedPrivate] = useState<ReadonlySet<string>>(() => new Set());
  const privateMessages = isPrivate || Boolean(privateInfo) || startedPrivate.has(activeToken);
  // A locked private chat is the unlock sheet: nothing readable is on screen, so
  // its sealed messages are not asked for and nothing long-polls them. Fetching
  // here could not render anything, and a request per open would tell the server
  // when the parents look at the chat without opening it.
  const privateUnlocked = Boolean(activeToken && unlockedChats[activeToken]);
  const privateLocked = privateMessages && !privateUnlocked;

  const privateInfoError = !isPrivate
    ? undefined
    : privateStatus.isError
      ? errorText(privateStatus.error, 'Could not load this chat.')
      : privateStatus.data && !privateInfo
        ? privateStatus.data.eligible
          ? 'This private chat is not set up on the server.'
          : privateStatus.data.reason || 'Private chats are only for the parents.'
        : undefined;
  const canStartPrivate = Boolean(
    mayUsePrivateChat(me) &&
    privateStatus.data?.eligible && privateStatus.data.partners.length > 0 && privateStatus.data.chats.length === 0,
  );

  // "Add to home screen": the Android app only, and only where the launcher pins shortcuts.
  const shortcutSupport = useQuery({
    queryKey: ['chat-shortcut-supported'],
    queryFn: () => chatShortcutSupported(),
    enabled: Boolean(chatShortcutPlugin()),
    staleTime: Infinity,
    retry: false,
  });
  const shortcutTarget = shortcutSupport.data
    ? chatShortcutTarget({ conversation: activeConversation, people, privateInfo, mayUsePrivate: mayUsePrivateChat(me) })
    : null;
  const addToHome = useMutation({
    mutationFn: async ({ target, beloved = false }: { target: ChatShortcutTarget; beloved?: boolean }) => {
      const plugin = chatShortcutPlugin();
      if (!plugin) throw new Error('Home screen shortcuts need the Jarvis app');
      // The same cached picture the chat draws (fetched now if it never was).
      const icon = await avatarIconPng(target.avatar, () =>
        queryClient.fetchQuery({
          queryKey: ['avatar-image', target.username, target.avatar],
          queryFn: () => api.getAvatarImage(target.username ?? '', target.avatar),
          staleTime: Infinity,
        }),
      );
      return plugin.pin(beloved ? belovedShortcutRequest(target, icon) : chatShortcutRequest(target, icon));
    },
    onSuccess: (result) => {
      if (result.updated) toast.success('Home screen shortcut updated');
      else if (result.requested) toast.success('Added to home screen');
      else toast.error('This home screen cannot add shortcuts');
    },
    onError: (error: Error) => toast.error(error.message || 'Could not add it to the home screen'),
  });

  // Every chat opened is kept on the phone for the launcher's widget list ("Jarvis chat")
  // and the long-press list on the Jarvis icon; the private chat also offers Beloved.
  const offerTarget = chatShortcutPlugin()
    ? chatShortcutTarget({ conversation: activeConversation, people, privateInfo, mayUsePrivate: mayUsePrivateChat(me) })
    : null;
  const offerBeloved = Boolean(activeConversation?.private && canSeeBeloved(me, privateInfo));
  const offered = useRef(new Set<string>());
  useEffect(() => {
    const plugin = chatShortcutPlugin();
    if (!plugin?.offer || !offerTarget) return;
    const key = `${offerTarget.token}:${offerTarget.label}:${offerTarget.avatar ?? ''}:${offerBeloved}`;
    if (offered.current.has(key)) return;
    offered.current.add(key);
    const target = offerTarget;
    void (async () => {
      const icon = await avatarIconPng(target.avatar, () =>
        queryClient.fetchQuery({
          queryKey: ['avatar-image', target.username, target.avatar],
          queryFn: () => api.getAvatarImage(target.username ?? '', target.avatar),
          staleTime: Infinity,
        }),
      ).catch(() => null);
      await plugin.offer?.(chatShortcutRequest(target, icon));
      if (offerBeloved) await plugin.offer?.(belovedShortcutRequest(target, icon));
    })().catch(() => {
      // An older APK, or no room: nothing to offer.
    });
  }, [offerTarget, offerBeloved, queryClient]);

  const [sendAs, setSendAs] = useConversationSendAs(isAdmin, activeToken);
  const asUser = sendAs === 'admin' ? ('admin' as const) : undefined;

  // Read against the real clock in refetchInterval: `now` only ticks while
  // the Jarvis indicator shows, so it cannot end the brisk window by itself.
  const recentSendAt = useRef(0);
  const askedAt = jarvisAsked[activeToken];
  const waitingForJarvis = askedAt !== undefined && now - askedAt < JARVIS_WAIT_MS;

  const { data: polls = EMPTY_ARRAY, refetch: refetchPolls } = useQuery<ExecutionResponse, Error, TalkPoll[]>({
    queryKey: ['talk-polls', activeToken],
    queryFn: () => api.getTalkPolls(activeToken),
    // A private chat has no polls (and, once its messages moved off Talk, maybe no Talk room).
    enabled: Boolean(activeToken) && !privateMessages,
    refetchInterval: 30000,
    select: (response) => detailList<TalkPoll>(response, 'polls'),
  });

  const limit = historyLimit[activeToken] ?? PAGE;
  const newestQuery = queryClient.getQueryData<ExecutionResponse>(['talk-messages', activeToken, limit]);
  // Hidden updates (reactions) count: the long poll starts past them, not on them.
  const newestId = newestMessageId(newestQuery);
  const liveFeed = useTalkLongPoll(
    // No long poll on a locked private chat: the thread is the unlock sheet.
    privateLocked ? '' : activeToken,
    newestId,
    () => void queryClient.invalidateQueries({ queryKey: ['talk-messages', activeToken] }),
    asUser,
    // The private chat's messages are the gateway's own, never Talk's.
    privateMessages ? waitPrivate : undefined,
  );
  const {
    data: page,
    isFetching: fetchingMessages,
    isPlaceholderData: showingPreviousPage,
    isError: messagesError,
    error: messagesErrorObj,
    refetch: refetchMessages,
  } = useQuery<ExecutionResponse, Error, { messages: TalkMessage[]; hasMore: boolean }>({
    queryKey: ['talk-messages', activeToken, limit],
    // A FAILURE body used to render as an empty thread ("No messages yet"),
    // which reads as "nobody has said anything" rather than "the fetch failed".
    queryFn: async () => {
      const response = privateMessages ? await api.getPrivateMessages(activeToken, limit) : await api.getTalkMessages(activeToken, limit);
      if (response.status === 'FAILURE') {
        throw new Error(response.message || 'Could not load messages');
      }
      return response;
    },
    // A locked private chat is not read before it is opened (see privateLocked).
    enabled: Boolean(activeToken) && !privateLocked,
    // While "Show earlier" loads, keep this conversation's messages on screen
    // (never another conversation's).
    placeholderData: (previous, previousQuery) => (previousQuery?.queryKey[1] === activeToken ? previous : undefined),
    // With the long poll open, new messages arrive through it and the timer is
    // only a safety net. Without it, poll briskly while Jarvis is working, a
    // game is running, or right after sending a message.
    refetchInterval: (query) => {
      if (liveFeed) return 15000;
      const sentRecently = Date.now() - recentSendAt.current < RECENT_SEND_MS;
      const brisk = waitingForJarvis || sentRecently || gameRunning(detailList<TalkMessage>(query.state.data, 'messages'));
      return brisk ? 2000 : 10000;
    },
    select: (response) => ({
      messages: sortMessages(detailList<TalkMessage>(response, 'messages').filter((m) => !isHiddenUpdate(m))),
      // The server counts this on the raw page, before reactions are taken out, so a
      // short visible page can still have more. Only the server's own "true" offers it.
      hasMore: (response.detail as { has_more?: unknown } | undefined)?.has_more === true,
    }),
  });
  const fetched: TalkMessage[] = page?.messages ?? EMPTY_ARRAY;
  const hasMore = page?.hasMore ?? false;

  // A sent bubble is hidden as soon as a fetch contains the message, so it
  // never blinks out between "sent" and "Nextcloud indexed it". A failed one
  // stays, with its Retry. Deriving this here keeps the render pure, and the
  // send path prunes the state after twenty seconds either way.
  const messages = useMemo(() => {
    const waiting = pending[activeToken] || [];
    return [
      ...fetched,
      ...waiting.filter(
        (m) =>
          m.pending !== 'sending' ||
          !fetched.some((f) => typeof f.id === 'number' && f.message === m.message),
      ),
    ];
  }, [fetched, pending, activeToken]);
  // "Show earlier" asked for a bigger page and it is out: the previous page is on screen
  // as a placeholder. A long poll's refetch of the same page is not "loading earlier".
  const loadingEarlier = fetchingMessages && showingPreviousPage;

  // Jarvis has answered once an assistant message newer than the question shows up.
  const jarvisAnswered =
    askedAt !== undefined && fetched.some((m) => isAssistant(m) && (m.timestamp ?? 0) * 1000 >= askedAt - 5000);
  const jarvisThinking = waitingForJarvis && !jarvisAnswered;

  // A clock for the thinking indicator's timeout, ticking only while it shows.
  useEffect(() => {
    if (!jarvisThinking) return;
    const timer = window.setInterval(() => setNow(Date.now()), 5000);
    return () => window.clearInterval(timer);
  }, [jarvisThinking]);

  const markRead = useMutation({
    mutationFn: (token: string) =>
      conversations.find((c) => c.token === token)?.private ? api.markPrivateChatRead(token) : api.markTalkRead(token, asUser),
    // Remember where you were before this visit, for the "New messages" line.
    onMutate: (token: string) => {
      const conversation = conversations.find((c) => c.token === token);
      setUnreadMarkers((current) => (token in current ? current : { ...current, [token]: conversation?.last_read }));
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['talk-conversations'] }),
  });

  // Opening a conversation clears its badge -- that is the read marker. Once
  // per conversation per new activity: the mutation object changes every
  // render, and the unread count lags the request, so keying on either alone
  // re-sent the read in a loop.
  const markedRef = useRef<string>('');
  const unread = activeConversation?.unread_messages ?? 0;
  const readKey = `${activeToken}:${activeConversation?.last_message_timestamp ?? activeConversation?.last_activity ?? ''}`;
  const { mutate: markReadNow } = markRead;
  const readable = !isPrivate || privateUnlocked;
  useEffect(() => {
    if (!activeToken || unread <= 0 || !readable || markedRef.current === readKey) return;
    markedRef.current = readKey;
    markReadNow(activeToken);
  }, [activeToken, unread, readable, readKey, markReadNow]);

  const setDefault = useMutation({
    mutationFn: (token: string | null) =>
      api.updateProfile(token ? { chat_default_token: token } : ({ clear_fields: ['chat_default_token'] } as never)),
    onSuccess: (_r, token) => {
      void queryClient.invalidateQueries({ queryKey: ['me'] });
      toast.success(token ? 'Chat will open here' : 'No conversation opens on launch');
    },
    onError: (error: Error) => toast.error(error.message || 'Could not save that'),
  });

  const createGroup = useMutation({
    mutationFn: ({ name, people }: { name: string; people: string[] }) => api.createTalkGroup(name, people),
    onSuccess: (data) => {
      const token = (data.detail as { conversation?: TalkConversation } | undefined)?.conversation?.token;
      if (data.message) toast.success(data.message);
      setNewChatOpen(false);
      void queryClient.invalidateQueries({ queryKey: ['talk-conversations'] });
      if (token) select(token);
    },
    onError: (error: Error) => toast.error(error.message || 'Could not create the group'),
  });

  const select = (token: string) => {
    setSelectedToken(token);
    setMobileView('thread');
    setReplyTo(null);
    setEditing(null);
    setStaged([]);
    setShowPollForm(false);
  };

  // A tapped phone notification lands on /family?chat=<token>: open it, then
  // drop the parameter so going back to the list is not undone.
  const [searchParams, setSearchParams] = useSearchParams();
  const linkedToken = searchParams.get('chat');
  // A tap on the chat's own icon: the same address as last time when this chat
  // is already selected, so the thread is told by a number instead. Older
  // shortcuts (made before they said `&private=1`) count too.
  const [chatFocus, setChatFocus] = useState(0);
  // The conversation a link asked for, until a list fetched after it says whether it still exists.
  const [linked, setLinked] = useState<{ token: string; at: number } | null>(null);
  useEffect(() => {
    if (!linkedToken) return;
    // Read before the parameter is dropped: a link that also names a Beloved
    // section is a notice for that page, not a request for the chat itself.
    const asksBeloved = Boolean(searchParams.get('beloved'));
    // eslint-disable-next-line react-hooks/set-state-in-effect -- following the link
    setSelectedToken(linkedToken);
    if (!asksBeloved) setChatFocus((n) => n + 1);
    setLinked({ token: linkedToken, at: Date.now() });
    setMobileView('thread');
    setSearchParams((params) => {
      params.delete('chat');
      return params;
    }, { replace: true });
  }, [linkedToken, searchParams, setSearchParams]);

  // A link (a home-screen shortcut, an old notification) to a conversation that is
  // gone, or that this account cannot see any more: back to the list with a word,
  // never an empty thread, and its shortcut is greyed out.
  useEffect(() => {
    if (!linked || !conversationsLoaded || conversationsStale || loadingConversations || conversationsAt < linked.at) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the link has been checked
    setLinked(null);
    if (conversations.some((c) => c.token === linked.token)) return;
    toast.error(CHAT_SHORTCUT_GONE);
    setSelectedToken((current) => (current === linked.token ? '' : current));
    setMobileView('list');
    for (const id of [chatShortcutId(linked.token), belovedShortcutId(linked.token)]) {
      void chatShortcutPlugin()?.disable({ id, message: CHAT_SHORTCUT_GONE }).catch(() => {});
    }
  }, [linked, conversations, conversationsLoaded, conversationsStale, loadingConversations, conversationsAt]);

  // Tell the phone which conversation is on screen, so it does not notify
  // about messages being read as they arrive.
  const onScreenToken = showThread || window.innerWidth >= 1024 ? activeToken : '';
  useEffect(() => {
    if (!Capacitor.isNativePlatform()) return;
    void ChatNotify.setActiveConversation({ token: onScreenToken || null }).catch(() => {});
    return () => {
      void ChatNotify.setActiveConversation({ token: null }).catch(() => {});
    };
  }, [onScreenToken]);

  const openConversation = useMutation({
    // As yourself: "send as" belongs to the conversation on screen, and an
    // Admin-to-them chat opened with it never appeared in your own list.
    mutationFn: (user: string) => api.openTalkConversation({ target_user: user }),
    onSuccess: (data) => {
      const token = (data.detail as { conversation?: TalkConversation } | undefined)?.conversation?.token;
      if (token) select(token);
      queryClient.invalidateQueries({ queryKey: ['talk-conversations'] });
    },
    onError: (error: Error) => toast.error(error.message || 'Could not open that conversation'),
  });

  const updatePending = (token: string, fn: (list: TalkMessage[]) => TalkMessage[]) =>
    setPending((current) => ({ ...current, [token]: fn(current[token] || []) }));

  const refreshThread = (token: string) => {
    queryClient.invalidateQueries({ queryKey: ['talk-messages', token] });
    queryClient.invalidateQueries({ queryKey: ['talk-conversations'] });
  };

  // Optimistic send: the bubble appears at once and is replaced by the real
  // message on the next fetch; a failure stays in the feed with Retry.
  const deliver = async (token: string, local: TalkMessage) => {
    updatePending(token, (list) => [...list.filter((m) => m.id !== local.id), { ...local, pending: 'sending' }]);
    try {
      const res = await api.sendTalkMessage({ token, message: local.message || '', as_user: asUser, reply_to: local.reply_to });
      if (res.status && res.status !== 'SUCCESS') throw new Error(res.message || 'Message failed to send');
      recentSendAt.current = Date.now();
      if (asksJarvis(local.message || '')) {
        setNow(Date.now());
        setJarvisAsked((current) => ({ ...current, [token]: Date.now() }));
      }
      await queryClient.invalidateQueries({ queryKey: ['talk-messages', token] });
      // The bubble is not dropped here. The refetch that just ran often does not
      // contain the message yet, so removing it now made the message blink out
      // and come back. The effect below removes it as soon as a fetch actually
      // shows it; this is only the backstop for a room that never echoes it.
      window.setTimeout(() => {
        updatePending(token, (list) => list.filter((m) => m.id !== local.id));
      }, 20000);
      queryClient.invalidateQueries({ queryKey: ['talk-conversations'] });
    } catch (error) {
      updatePending(token, (list) => list.map((m) => (m.id === local.id ? { ...m, pending: 'failed' } : m)));
      toast.error(error instanceof Error ? error.message : 'Message failed to send');
    }
  };

  const send = (text: string) => {
    if (!activeToken) {
      toast.error('Pick a conversation first');
      return;
    }
    const parentId = typeof replyTo?.id === 'number' ? replyTo.id : undefined;
    const local: TalkMessage = {
      id: `local-${Date.now()}`,
      actor_display_name: 'You',
      message: text,
      timestamp: Math.floor(Date.now() / 1000),
      reply_to: parentId,
      parent: parentId ? { id: parentId, actor_display_name: replyTo?.actor_display_name, message: replyTo?.message } : null,
    };
    setReplyTo(null);
    void deliver(activeToken, local);
  };

  // A photo or a voice note shows up in the feed the moment it is sent, the
  // same as a text message, instead of only after the upload returns and the
  // thread refetches. It is removed as soon as the real message arrives (or by
  // the caller, once the send settles).
  const showPendingFile = (text: string): TalkMessage => {
    const local: TalkMessage = {
      id: `local-file-${Date.now()}`,
      actor_display_name: 'You',
      message: text,
      timestamp: Math.floor(Date.now() / 1000),
      pending: 'sending',
    };
    updatePending(activeToken, (list) => [...list, local]);
    return local;
  };
  const dropPendingFile = (id: TalkMessage['id']) =>
    updatePending(activeToken, (list) => list.filter((m) => m.id !== id));

  const saveEdit = async (text: string) => {
    const target = editing;
    setEditing(null);
    if (!target || typeof target.id !== 'number') return;
    try {
      const res = await api.editTalkMessage({ token: activeToken, message_id: target.id, message: text, as_user: asUser });
      if (res.status && res.status !== 'SUCCESS') throw new Error(res.message || 'Could not edit the message');
      refreshThread(activeToken);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Could not edit the message');
    }
  };

  // Trivia, Memory and the Bible quiz all start the same way; only the kind
  // differs. They used to be reachable only as a raw API call, so the games
  // existed but nothing in the UI could start two of them.
  const startGame = async (kind: 'trivia' | 'memory' | 'bible') => {
    const label = kind === 'bible' ? 'Bible trivia' : kind === 'memory' ? 'Memory' : 'Trivia';
    if (!activeToken) {
      toast.error('Pick a conversation first');
      return;
    }
    try {
      const response = await api.startTalkGame(activeToken, kind);
      if (response.status === 'SUCCESS') {
        toast.success(`${label} started`);
        void refetchMessages();
      } else {
        toast.error(response.message || `Could not start ${label}`);
      }
    } catch {
      toast.error(`Could not start ${label}`);
    }
  };

  // Anyone in the room can end a game; typing "stop the game" does the same.
  const playing = gameRunning(messages);
  const [stopping, setStopping] = useState(false);
  const stopGame = async () => {
    if (!activeToken) return;
    setStopping(true);
    try {
      const response = await api.stopTalkGame(activeToken);
      if (response.status === 'SUCCESS') {
        toast.success('Game stopped');
      } else {
        toast.error(response.message || 'Could not stop the game');
      }
      void refetchMessages();
    } catch {
      toast.error('Could not stop the game');
    } finally {
      setStopping(false);
    }
  };

  const remove = async (message: TalkMessage) => {
    if (typeof message.id !== 'number') return;
    try {
      const res = await api.deleteTalkMessage({ token: activeToken, message_id: message.id, as_user: asUser });
      if (res.status && res.status !== 'SUCCESS') throw new Error(res.message || 'Could not delete the message');
      refreshThread(activeToken);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Could not delete the message');
    }
  };

  const sendFiles = useMutation({
    mutationFn: async (caption: string) => {
      const files = [...staged];
      for (const [index, file] of files.entries()) {
        const res = await api.sendTalkFile({
          token: activeToken,
          file_base64: await blobToBase64(file),
          mime_type: file.type || 'application/octet-stream',
          file_name: file.name,
          // The caption rides on the first file, like a photo album's.
          caption: index === 0 && caption ? caption : undefined,
          as_user: asUser,
        });
        if (res.status && res.status !== 'SUCCESS') throw new Error(res.message || `Could not send ${file.name}`);
      }
      return files.length;
    },
    onSuccess: (count) => {
      setStaged([]);
      toast.success(count === 1 ? 'Sent' : `Sent ${count} files`);
      refreshThread(activeToken);
    },
    onError: (error: Error) => toast.error(error.message || 'Could not send the attachment'),
  });

  const sendVoice = useMutation({
    mutationFn: (payload: { audio_base64: string; mime_type: string; caption?: string; file_name?: string }) =>
      api.sendTalkVoice({
        token: activeToken,
        ...payload,
        file_name: payload.file_name || `voice-${Date.now()}.webm`,
        as_user: asUser,
      }),
    onSuccess: () => {
      toast.success('Voice message sent');
      refreshThread(activeToken);
    },
    onError: (error: Error) => toast.error(error.message || 'Voice message failed'),
  });

  const openCall = (video = false) => {
    if (!activeToken) return;
    void startCall(activeToken, activeConversation?.display_name || 'Family call', { video, private: isPrivate });
  };

  /**
   * Write one message's reactions into the cached thread (every page size of
   * it). The cache is the only copy: the next fetch, which the long poll asks
   * for as soon as anyone reacts, replaces it with the server's counts. An
   * override kept beside the cache used to win over every later fetch, so
   * after reacting once you never saw anyone else's reaction on that message.
   */
  const patchReactions = useCallback(
    (token: string, messageId: number, state: ReactionState) => {
      queryClient.setQueriesData<ExecutionResponse>({ queryKey: ['talk-messages', token] }, (data) => {
        const detail = data?.detail as { messages?: TalkMessage[] } | undefined;
        if (!data || !Array.isArray(detail?.messages)) return data;
        return {
          ...data,
          detail: { ...detail, messages: detail.messages.map((m) => (m.id === messageId ? { ...m, ...state } : m)) },
        };
      });
    },
    [queryClient],
  );

  const react = async (message: TalkMessage, emoji: string) => {
    if (typeof message.id !== 'number') return;
    const token = activeToken;
    const messageId = message.id;
    const before: ReactionState = { reactions: reactionCounts(message.reactions), reactions_self: message.reactions_self ?? [] };
    // Tapping an emoji I already used takes it back; anyone else's stays.
    const { adding, ...next } = toggleReaction(message, emoji);
    await queryClient.cancelQueries({ queryKey: ['talk-messages', token] });
    patchReactions(token, messageId, next);
    try {
      const payload = { token, message_id: messageId, reaction: emoji, as_user: asUser };
      const res = adding ? await api.reactToTalkMessage(payload) : await api.unreactToTalkMessage(payload);
      if (res.status && res.status !== 'SUCCESS') throw new Error(res.message || 'reaction failed');
      const detail = res.detail as Partial<ReactionState> | undefined;
      if (detail?.reactions && !Array.isArray(detail.reactions)) {
        patchReactions(token, messageId, { reactions: reactionCounts(detail.reactions), reactions_self: detail.reactions_self ?? next.reactions_self });
      }
    } catch {
      patchReactions(token, messageId, before);
      toast.error(adding ? 'Could not react. Try again.' : 'Could not remove the reaction. Try again.');
    } finally {
      void queryClient.invalidateQueries({ queryKey: ['talk-messages', token] });
    }
  };

  /** Who reacted to a message, per emoji (asked when a chip is held). */
  const loadReactors = useCallback(
    async (message: TalkMessage): Promise<Record<string, Reactor[]>> => {
      if (typeof message.id !== 'number') return {};
      const res = await api.getTalkReactions(activeToken, message.id);
      const reactors = (res.detail as { reactors?: Record<string, Reactor[]> } | undefined)?.reactors;
      return reactors && typeof reactors === 'object' ? reactors : {};
    },
    [activeToken],
  );

  const submitPoll = async () => {
    const question = pollQuestion.trim();
    const options = pollOptions.map((o) => o.trim()).filter(Boolean);
    if (!question || options.length < 2) {
      toast.error('A poll needs a question and at least two options');
      return;
    }
    try {
      await api.createTalkPoll({ token: activeToken, question, options, as_user: asUser });
      setShowPollForm(false);
      setPollQuestion('');
      setPollOptions(['', '']);
      toast.success('Poll posted');
      await refetchPolls();
    } catch {
      toast.error('Could not create the poll');
    }
  };

  const vote = async (pollId: number, optionId: number) => {
    try {
      await api.voteTalkPoll({ token: activeToken, poll_id: pollId, option_id: optionId, as_user: asUser });
      await refetchPolls();
    } catch {
      toast.error('Could not record your vote');
    }
  };

  const name = activeConversation?.display_name || 'Select a conversation';

  // The offline chat in this room: its messages (online, only those not posted yet), and with
  // no internet its composer. Not the parents' private chats: the server cannot post into them.
  const roomOffline = offlineChat.enabled && Boolean(activeToken) && !privateMessages;
  const offlineHere = roomOffline ? roomOfflineMessages(offlineChat.messages, activeToken, offline) : EMPTY_ARRAY;
  const writeOffline = offline && roomOffline;

  return (
    <div
      className={`grid min-h-0 overflow-hidden rounded-3xl max-lg:flex-1 max-lg:grid-cols-[minmax(0,1fr)] lg:min-h-[440px] border border-white/5 bg-black/20 lg:h-[680px] lg:grid-cols-[320px_minmax(0,1fr)] ${className}`}
      data-testid="chat-panel"
    >
      {/* Inbox */}
      <aside className={`min-h-0 min-w-0 flex-col border-white/5 p-3 lg:flex lg:border-r ${showThread ? 'hidden' : 'flex'}`}>
        {/* No server: every chat goes through nearby family phones instead (Android). */}
        {offline && <OfflineChatNotice chat={offlineChat} />}
        {conversationsError && conversations.length > 0 && !(offline && offlineChat.enabled) && (
          <div className="mb-2 rounded-xl border border-rose-400/20 bg-rose-500/10 px-3 py-2 text-xs text-rose-100" role="status">
            <span className="font-semibold">Couldn't refresh chats.</span>{' '}
            {conversationsErrorMessage}
            <button
              type="button"
              onClick={() => void refetchConversations()}
              disabled={loadingConversations}
              className="ml-2 font-semibold underline underline-offset-2 disabled:opacity-50"
            >
              Retry
            </button>
          </div>
        )}
        {conversationsError && conversations.length === 0 ? (
          <div
            role="alert"
            data-testid="conversations-error"
            className="rounded-2xl border border-rose-400/20 bg-rose-500/10 p-4 text-sm text-rose-100"
          >
            <p className="font-semibold">Couldn't load conversations</p>
            <p className="mt-1 text-xs leading-relaxed text-rose-200/80">{conversationsErrorMessage}</p>
            <button
              type="button"
              data-testid="conversations-retry"
              onClick={() => void refetchConversations()}
              disabled={loadingConversations}
              className="mt-3 inline-flex min-h-10 items-center gap-2 rounded-xl bg-rose-500/20 px-3 font-medium text-rose-100 hover:bg-rose-500/30 disabled:opacity-50"
            >
              {loadingConversations ? 'Retrying...' : 'Try again'}
            </button>
          </div>
        ) : (
          <ConversationList
            conversations={conversations}
            activeToken={activeToken}
            myActorIds={myActorIds}
            loading={loadingConversations}
            opening={openConversation.isPending}
            onSelect={select}
            onNewChat={() => setNewChatOpen(true)}
            defaultToken={defaultToken}
            people={people}
          />
        )}
      </aside>

      {/* Thread */}
      <section
        ref={threadRef}
        style={keyboardHeight ? { height: keyboardHeight, minHeight: 0 } : undefined}
        // On a phone an open conversation is the whole screen, over the app's
        // header and tab bar, the way every messaging app shows one.
        className={`relative min-h-0 min-w-0 flex-col lg:flex ${
          showThread
            ? 'flex max-lg:fixed max-lg:inset-x-0 max-lg:top-0 max-lg:z-[70] max-lg:h-[100dvh] max-lg:bg-[var(--ht-bg)] max-lg:pt-[var(--safe-top)] max-lg:pb-[var(--safe-bottom)]'
            : 'hidden'
        }`}
        data-testid="chat-thread"
        onDragOver={(event) => {
          if (!activeToken || !event.dataTransfer.types.includes('Files')) return;
          // Taken in every chat, so a drop never opens the file in the browser. A private
          // chat's photos are encrypted by its own thread, never sent as a Talk file share.
          event.preventDefault();
          if (!isPrivate) setDragging(true);
        }}
        onDragLeave={(event) => {
          if (event.currentTarget === event.target) setDragging(false);
        }}
        onDrop={(event) => {
          if (isPrivate) {
            // The private thread encrypts what is dropped on it; anywhere else in a
            // private chat a drop must not open the file in the browser.
            if (event.dataTransfer.files.length) event.preventDefault();
            return;
          }
          if (!event.dataTransfer.files.length) return;
          event.preventDefault();
          setDragging(false);
          const files = Array.from(event.dataTransfer.files).filter((f) => f.size <= MAX_ATTACHMENT_BYTES);
          if (files.length < event.dataTransfer.files.length) toast.error('Files over 25 MB were left out');
          setStaged((current) => [...current, ...files]);
        }}
      >
        {dragging && (
          <div className="pointer-events-none absolute inset-2 z-30 flex items-center justify-center rounded-3xl border-2 border-dashed border-purple-400/70 bg-purple-500/15 backdrop-blur-sm">
            <p className="flex items-center gap-2 text-sm font-semibold text-purple-100">
              <ImageIcon size={18} /> Drop to send to {name}
            </p>
          </div>
        )}

        <header className="flex shrink-0 items-center gap-2 border-b border-white/5 bg-slate-900/95 px-2 py-2.5 sm:px-3">
          <button
            type="button"
            className="flex min-h-11 min-w-11 items-center justify-center rounded-full text-slate-200 hover:bg-white/10 lg:hidden"
            aria-label="Back to chats"
            onClick={() => setMobileView('list')}
          >
            <ChevronLeft size={24} />
          </button>
          <button
            type="button"
            onClick={() => activeConversation && setInfoOpen(true)}
            disabled={!activeConversation}
            aria-label={`About ${name}`}
            data-testid="chat-info-open"
            className="flex min-h-11 min-w-0 flex-1 items-center gap-3 rounded-xl text-left"
          >
            {activeConversation && <ConversationAvatar conversation={activeConversation} people={people} size={42} />}
            <div className="min-w-0 flex-1">
              <p className="truncate text-[16px] font-bold text-white">{name}</p>
              <p className={`truncate text-[12px] ${jarvisThinking ? 'text-fuchsia-300' : isPrivate ? 'text-rose-200' : 'text-slate-400'}`}>
                {isPrivate ? (
                  <span className="inline-flex items-center gap-1">
                    <Lock size={11} aria-hidden /> End to end encrypted
                  </span>
                ) : jarvisThinking
                  ? 'Jarvis is thinking...'
                  : activeConversation?.description || (isGroup ? 'Family group | @Jarvis to ask' : 'Direct message')}
              </p>
            </div>
          </button>
          {activeToken && (
            <>
              <button
                type="button"
                className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-white/[0.07] text-slate-200 hover:bg-white/[0.12]"
                onClick={() => openCall(false)}
                aria-label={`Call ${name}`}
                title="Call"
                data-testid="chat-call"
              >
                <Phone size={17} />
              </button>
              <button
                type="button"
                className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-white/[0.07] text-slate-200 hover:bg-white/[0.12]"
                onClick={() => openCall(true)}
                aria-label={`Video call ${name}`}
                title="Video call"
                data-testid="chat-video-call"
              >
                <Video size={17} />
              </button>
            </>
          )}
          {activeConversation && (
            <button
              type="button"
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-white/[0.07] text-slate-200 hover:bg-white/[0.12]"
              aria-label="Conversation details"
              onClick={() => setInfoOpen(true)}
            >
              <Info size={17} />
            </button>
          )}
        </header>

        {isPrivate ? (
          // Mounted only while it is on screen: leaving it (the list on a phone,
          // another chat) unmounts it, which drops the key.
          onScreenToken ? (
            <PrivateChatThread
              key={activeToken}
              conversation={activeConversation as TalkConversation}
              info={privateInfo}
              infoError={privateInfoError}
              messages={fetched}
              myActorIds={myActorIds}
              adoptKey={createdKey?.token === activeToken ? createdKey.key : undefined}
              onKeyAdopted={forgetCreatedKey}
              onUnlockedChange={setPrivateUnlocked}
              onChanged={() => refreshThread(activeToken)}
              focusSeq={chatFocus}
              onAddBelovedToHome={
                shortcutTarget && shortcutTarget.token === activeToken
                  ? () => addToHome.mutate({ target: shortcutTarget, beloved: true })
                  : undefined
              }
            />
          ) : null
        ) : (
        <>
        <VerseBanner />

        <PollStrip polls={polls} onVote={(pollId, optionId) => void vote(pollId, optionId)} />

        {messagesError && !writeOffline && (
          // Without this a failed fetch looked exactly like an empty room.
          <div className="shrink-0 border-b border-amber-500/20 bg-amber-500/10 px-3 py-2" data-testid="thread-error">
            <p className="text-xs text-amber-200">
              {messagesErrorObj?.message || 'Could not load messages.'}
            </p>
            <button
              type="button"
              onClick={() => void refetchMessages()}
              className="mt-1 text-xs font-semibold text-amber-300 underline hover:text-amber-200"
            >
              Try again
            </button>
          </div>
        )}

        <MessageThread
          // Remount when the thread comes on screen: on a phone it is laid out
          // hidden behind the list, where "open at the latest message" measured
          // nothing and left the first conversation opened at its oldest.
          key={onScreenToken ? activeToken : `${activeToken}:hidden`}
          messages={messages}
          myActorIds={myActorIds}
          isGroup={isGroup}
          people={people}
          lastCommonRead={activeConversation?.last_common_read}
          unreadAfter={unreadMarkers[activeToken]}
          jarvisThinking={jarvisThinking}
          reactionCounts={(message) => reactionCounts(message.reactions)}
          onReact={(message, emoji) => void react(message, emoji)}
          loadReactors={isPrivate ? undefined : loadReactors}
          onReply={(message) => {
            setEditing(null);
            setReplyTo(message);
          }}
          onEdit={(message) => {
            setReplyTo(null);
            setEditing(message);
          }}
          onDelete={(message) => void remove(message)}
          onRetry={(message) => void deliver(activeToken, message)}
          onDiscard={(message) => updatePending(activeToken, (list) => list.filter((m) => m.id !== message.id))}
          onLoadEarlier={
            loadingEarlier || (hasMore && limit < MAX_HISTORY)
              ? () => setHistoryLimit((current) => ({ ...current, [activeToken]: Math.min(limit + PAGE, MAX_HISTORY) }))
              : undefined
          }
          loadingEarlier={loadingEarlier}
          emptyText={
            activeToken
              ? writeOffline
                ? 'No internet. Messages written here go to family phones nearby.'
                : messagesError
                  ? 'Could not load messages.'
                  : 'No messages yet. Say hello, or ask @Jarvis something.'
              : 'Pick a conversation to see messages.'
          }
        />

        <OfflineRoomMessages
          messages={offlineHere}
          me={(me?.username ?? '').toLowerCase()}
          nameOf={(u) => people(u)?.display_name}
        />

        {showPollForm && (
          <div className="shrink-0 space-y-2 border-t border-white/5 bg-white/[0.03] p-3" data-testid="poll-form">
            <div className="flex items-center justify-between">
              <p className="text-sm font-semibold text-slate-100">New poll</p>
              <button type="button" aria-label="Close poll form" className="flex items-center justify-center p-1 pointer-coarse:min-h-11 pointer-coarse:min-w-11 rounded-lg text-slate-400 hover:text-slate-100" onClick={() => setShowPollForm(false)}>
                <X size={15} />
              </button>
            </div>
            <input
              value={pollQuestion}
              onChange={(event) => setPollQuestion(event.target.value)}
              placeholder="What should we do for dinner?"
              aria-label="Poll question"
              className="glass-input w-full text-base sm:text-sm"
            />
            {pollOptions.map((option, index) => (
              <div key={index} className="flex gap-2">
                <input
                  value={option}
                  onChange={(event) => setPollOptions((prev) => prev.map((o, i) => (i === index ? event.target.value : o)))}
                  placeholder={`Option ${index + 1}`}
                  aria-label={`Poll option ${index + 1}`}
                  className="glass-input flex-1 text-base sm:text-sm"
                />
                {pollOptions.length > 2 && (
                  <button
                    type="button"
                    className="glass-button px-3"
                    aria-label={`Remove option ${index + 1}`}
                    onClick={() => setPollOptions((prev) => prev.filter((_, i) => i !== index))}
                  >
                    −
                  </button>
                )}
              </div>
            ))}
            <div className="flex gap-2">
              {pollOptions.length < 4 && (
                <button type="button" className="glass-button px-3 py-2 text-sm" onClick={() => setPollOptions((prev) => [...prev, ''])}>
                  <Plus size={14} /> Option
                </button>
              )}
              <button type="button" className="glass-button flex-1 py-2 text-sm" onClick={() => void submitPoll()}>
                Post poll
              </button>
            </div>
          </div>
        )}

        {playing && (
          <div className="mx-3 mb-2 flex items-center justify-between gap-2 rounded-xl border border-emerald-400/20 bg-emerald-400/[0.06] px-3 py-1" data-testid="chat-game-bar">
            <span className="flex min-w-0 items-center gap-2 text-xs text-emerald-200">
              <Gamepad2 size={14} aria-hidden /> <span className="truncate">Game in progress</span>
            </span>
            <button
              type="button"
              onClick={() => void stopGame()}
              disabled={stopping}
              className="flex min-h-11 shrink-0 items-center gap-1.5 rounded-lg px-2 text-xs font-semibold text-rose-200 hover:bg-rose-400/10 disabled:opacity-50"
              data-testid="chat-game-stop"
            >
              <Square size={12} aria-hidden /> Stop game
            </button>
          </div>
        )}

        {writeOffline ? (
          <OfflineRoomComposer
            room={activeToken}
            ready={offlineChat.rooms.some((r) => r.room === activeToken)}
            onSent={offlineChat.reload}
          />
        ) : (
        <Composer
          token={activeToken}
          drafts={drafts}
          disabled={!activeToken}
          replyTo={replyTo}
          onCancelReply={() => setReplyTo(null)}
          editing={editing}
          onCancelEdit={() => setEditing(null)}
          onSaveEdit={(text) => void saveEdit(text)}
          onSend={send}
          quickActions={[
            {
              key: 'verse',
              label: 'Verse',
              icon: <BookOpen size={14} className="text-sky-300" />,
              // Share today's verse with everyone in the conversation.
              onSelect: () =>
                void queryClient
                  .fetchQuery({ queryKey: ['bible-verse-of-day'], queryFn: () => api.getBibleVerseOfDay(), staleTime: 60 * 60 * 1000 })
                  .then((v) => {
                    if (v && 'reference' in v && v.reference) send(verseShareText(v.reference, v.text, v.version));
                    else toast.error("Today's verse is not available");
                  })
                  .catch(() => toast.error("Today's verse is not available")),
            },
            {
              key: 'trivia',
              label: 'Trivia',
              icon: <Sparkles size={14} className="text-sky-300" />,
              onSelect: () => void startGame('trivia'),
            },
            {
              key: 'memory',
              label: 'Memory',
              icon: <Puzzle size={14} className="text-emerald-300" />,
              onSelect: () => void startGame('memory'),
            },
            {
              key: 'bible-trivia',
              label: 'Bible trivia',
              icon: <BookOpen size={14} className="text-amber-300" />,
              onSelect: () => void startGame('bible'),
            },
            ...(onOpenTab
              ? [
                  { key: 'games', label: 'Games', icon: <Gamepad2 size={14} className="text-emerald-300" />, onSelect: () => onOpenTab('games') },
                  { key: 'create', label: 'Create', icon: <Brush size={14} className="text-pink-300" />, onSelect: () => onOpenTab('create') },
                ]
              : []),
          ]}
          onSendVoice={async (payload) => {
            const local = showPendingFile('Voice message');
            try {
              await sendVoice.mutateAsync(payload);
              return true;
            } catch {
              return false;
            } finally {
              // The real message is in the thread by now; the short delay lets
              // the refetch land so the bubble does not blink.
              window.setTimeout(() => dropPendingFile(local.id), 800);
            }
          }}
          sendingVoice={sendVoice.isPending}
          staged={staged}
          onStage={(files) => setStaged((current) => [...current, ...files])}
          onUnstage={(index) => setStaged((current) => current.filter((_, i) => i !== index))}
          onReplaceStaged={(index, file) => setStaged((current) => current.map((f, i) => (i === index ? file : f)))}
          onSendFiles={async (caption) => {
            const local = showPendingFile(caption || staged[0]?.name || 'Attachment');
            try {
              await sendFiles.mutateAsync(caption);
              return true;
            } catch {
              return false;
            } finally {
              window.setTimeout(() => dropPendingFile(local.id), 800);
            }
          }}
          sendingFiles={sendFiles.isPending}
          onNewPoll={() => setShowPollForm(true)}
          isAdmin={isAdmin}
          sendAs={sendAs}
          onSendAsChange={setSendAs}
        />
        )}
        </>
        )}
      </section>

      {infoOpen && activeConversation && (
        <ConversationInfo
          conversation={activeConversation}
          myActorIds={myActorIds}
          isDefault={defaultToken === activeConversation.token}
          onToggleDefault={() => setDefault.mutate(defaultToken === activeConversation.token ? null : activeConversation.token)}
          homeShortcut={
            shortcutTarget && shortcutTarget.token === activeConversation.token
              ? {
                  onAdd: () => addToHome.mutate({ target: shortcutTarget }),
                  busy: addToHome.isPending,
                  onAddBeloved: activeConversation.private && canSeeBeloved(me, privateInfo)
                    ? () => addToHome.mutate({ target: shortcutTarget, beloved: true })
                    : undefined,
                }
              : undefined
          }
          onGone={() => {
            // Its home-screen shortcut stays, greyed out, and says why.
            for (const id of [chatShortcutId(activeConversation.token), belovedShortcutId(activeConversation.token)]) {
              void chatShortcutPlugin()?.disable({ id, message: CHAT_SHORTCUT_GONE }).catch(() => {});
            }
            // A deleted private chat takes this phone's unlock key with it.
            if (activeConversation.private) {
              lockNow(activeConversation.token);
              forgetLockAfter(activeConversation.token);
              void deviceUnlockPlugin()?.disable({ token: activeConversation.token }).catch(() => {});
              void privatePreviewPlugin()?.disable({ token: activeConversation.token }).catch(() => {});
            }
            setInfoOpen(false);
            setSelectedToken('');
            setMobileView('list');
          }}
          onClose={() => setInfoOpen(false)}
        />
      )}
      {newChatOpen && (
        <NewChatSheet
          me={[...myActorIds]}
          busy={openConversation.isPending || createGroup.isPending}
          onDirect={(person) => {
            setNewChatOpen(false);
            openConversation.mutate(person.id);
          }}
          onGroup={(name, people) => createGroup.mutate({ name, people: people.map((p) => p.id) })}
          onClose={() => setNewChatOpen(false)}
          onPrivate={
            canStartPrivate
              ? () => {
                  setNewChatOpen(false);
                  setNewPrivateOpen(true);
                }
              : undefined
          }
        />
      )}
      {backupOpen && (
        <OpenPrivateBackup
          names={Object.fromEntries((privateStatus.data?.partners ?? []).map((p) => [p.username, p.display_name]))}
          onBack={() => {
            setBackupOpen(false);
            setNewPrivateOpen(true);
          }}
          onClose={() => setBackupOpen(false)}
          onRestored={(token) => {
            setBackupOpen(false);
            void queryClient.invalidateQueries({ queryKey: ['private-chat-status'] });
            void queryClient.invalidateQueries({ queryKey: ['talk-conversations'] });
            select(token);
          }}
        />
      )}
      {newPrivateOpen && privateStatus.data && (
        <NewPrivateChatSheet
          partners={privateStatus.data.partners}
          onOpenBackup={() => {
            setNewPrivateOpen(false);
            setBackupOpen(true);
          }}
          onClose={() => setNewPrivateOpen(false)}
          onCreated={(chat, key) => {
            setNewPrivateOpen(false);
            setCreatedKey({ token: chat.token, key });
            setStartedPrivate((current) => new Set([...current, chat.token]));
            toast.success('Private chat started');
            void queryClient.invalidateQueries({ queryKey: ['private-chat-status'] });
            void queryClient.invalidateQueries({ queryKey: ['talk-conversations'] });
            select(chat.token);
          }}
        />
      )}
    </div>
  );
}
