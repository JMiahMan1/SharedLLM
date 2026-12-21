import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { App as CapacitorApp } from '@capacitor/app';
import { Capacitor } from '@capacitor/core';
import { Loader2 } from 'lucide-react';
import toast from 'react-hot-toast';
import { useAuth } from '../context/AuthContext';
import AccessRefused from '../components/layout/AccessRefused';
import BelovedPage, { type Tab } from '../components/chat/beloved/BelovedPage';
import { LockScreen } from '../components/chat/PrivateChatThread';
import { mayUsePrivateChat } from '../components/chat/privateChatModel';
import type { PrivateChatInfo } from '../components/chat/privateChatModel';
import { belovedTab } from '../lib/beloved/sections';
import { chatLeft, chatShown, vaultFor } from '../lib/privateChatSession';
import { api } from '../services/api';
import { chatShortcutPlugin, chatShortcutSupported } from '../plugins/chatShortcut';
import { belovedShortcutRequest, chatShortcutTarget } from '../components/chat/chatShortcut';
import { avatarIconPng } from '../lib/avatarIcon';
import { useFamilyDirectory } from '../components/chat/familyDirectory';

/**
 * Beloved, the couple's own page, as its own top-level app. It is shown only to
 * the two parents in a couple chat (father/mother, not a minor, not the system
 * account) and only when the server marks that chat as a beloved couple. The
 * server enforces the same rule on every Beloved request (404 for anyone else),
 * so this page never exposes Beloved content to children or guests.
 *
 * Everything personal stays end-to-end encrypted: this page unlocks the same
 * private-chat vault and renders the same Beloved page the couple used before.
 */
export default function Beloved() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const people = useFamilyDirectory();

  // UI guard: only an adult father/mother account may reach Beloved. The server
  // is the real authority (it also requires the chat to be a father+mother
  // couple), but this keeps the page and its data out of sight for everyone
  // else (children, guests, other roles). No names or identities are hardcoded.
  const eligible = mayUsePrivateChat(user);

  const status = useQuery({
    queryKey: ['private-chat', 'status'],
    queryFn: () => api.getPrivateChatStatus(),
    enabled: eligible,
    staleTime: 30_000,
  });

  // The couple's beloved chat (the server marks it). There is at most one.
  const belovedChat: PrivateChatInfo | null = useMemo(() => {
    const chats = status.data?.chats ?? [];
    return (chats.find((c) => c.beloved === true) as PrivateChatInfo | undefined) ?? null;
  }, [status.data]);

  // The section a notice or an old link asked for (?section=...; ?beloved=... is
  // the legacy name from before Beloved was its own app).
  const askedTab: Tab | null = useMemo(
    () => belovedTab(searchParams.get('section')) ?? belovedTab(searchParams.get('beloved')),
    [searchParams],
  );
  const tabSeqKey = `${searchParams.get('section') ?? ''}|${searchParams.get('beloved') ?? ''}`;
  // A new ask (even for the same section) must move an open page to it, so bump
  // a sequence number when the URL's section ask changes (render-time adjust,
  // not a setState-in-effect).
  const [seqState, setSeqState] = useState({ key: tabSeqKey, seq: 0 });
  let tabSeq = seqState.seq;
  if (seqState.key !== tabSeqKey) {
    tabSeq = seqState.seq + 1;
    setSeqState({ key: tabSeqKey, seq: tabSeq });
  }

  // The same in-memory vault the private chat uses, so unlocking either one
  // unlocks the couple's Beloved (and locking locks it). It lives only in memory.
  const token = belovedChat?.token ?? '';
  const vault = useMemo(() => (token ? vaultFor(token) : null), [token]);
  const subscribe = useCallback((fn: () => void) => (vault ? vault.subscribe(fn) : () => undefined), [vault]);
  const unlocked = useSyncExternalStore(subscribe, () => vault?.unlocked ?? false);
  // The phone lock is offered once per opening, never again after a lock.
  const autoPrompted = useRef(false);

  // Leaving the page (or the app/tab going to the background) locks now or
  // starts the lock timer; coming back cancels a pending lock. Same vault and
  // same rules as the private chat.
  useEffect(() => {
    if (!token) return;
    chatShown(token);
    const onVisibility = () => {
      if (document.visibilityState === 'hidden') chatLeft(token);
      else chatShown(token);
    };
    document.addEventListener('visibilitychange', onVisibility);
    const handles: Array<{ remove: () => Promise<void> }> = [];
    if (Capacitor.isNativePlatform()) {
      void CapacitorApp.addListener('pause', () => chatLeft(token))
        .then((handle) => handles.push(handle))
        .catch(() => {});
      void CapacitorApp.addListener('resume', () => chatShown(token))
        .then((handle) => handles.push(handle))
        .catch(() => {});
    }
    return () => {
      document.removeEventListener('visibilitychange', onVisibility);
      for (const handle of handles) void handle.remove();
      chatLeft(token);
    };
  }, [token]);

  // A Beloved home-screen shortcut (Android app): the spouse's picture, opens /beloved.
  const shortcutSupport = useQuery({
    queryKey: ['beloved-shortcut-supported'],
    queryFn: () => chatShortcutSupported(),
    staleTime: Infinity,
  });
  const shortcutTarget = useMemo(() => {
    if (!belovedChat) return null;
    return chatShortcutTarget({
      conversation: { token: belovedChat.token, display_name: '', type: 1, private: true, name: belovedChat.partner },
      people,
      privateInfo: belovedChat,
      mayUsePrivate: true,
    });
  }, [belovedChat, people]);

  // The Beloved shortcut is kept on the phone for the launcher's widget list
  // and the long-press list on the Jarvis icon, exactly as a chat opened in
  // ChatPanel is offered there. Offered once per opening; the pin itself
  // (Add Beloved to home screen) is still the person's choice.
  const offered = useRef(new Set<string>());
  useEffect(() => {
    const plugin = chatShortcutPlugin();
    if (!plugin?.offer || !shortcutTarget) return;
    const key = `${shortcutTarget.token}:${shortcutTarget.label}:${shortcutTarget.avatar ?? ''}`;
    if (offered.current.has(key)) return;
    offered.current.add(key);
    const target = shortcutTarget;
    void (async () => {
      const icon = await avatarIconPng(target.avatar, () =>
        queryClient.fetchQuery({
          queryKey: ['avatar-image', target.username, target.avatar],
          queryFn: () => api.getAvatarImage(target.username ?? '', target.avatar),
          staleTime: Infinity,
        }),
      ).catch(() => null);
      await plugin.offer?.(belovedShortcutRequest(target, icon));
    })().catch(() => {
      // An older APK, or no room: nothing to offer.
    });
  }, [shortcutTarget, queryClient]);

  const addToHome = useCallback(async () => {
    if (!shortcutTarget) return;
    const plugin = chatShortcutPlugin();
    if (!plugin) {
      toast.error('Home screen shortcuts need the Jarvis app');
      return;
    }
    try {
      const icon = await avatarIconPng(shortcutTarget.avatar, () =>
        queryClient.fetchQuery({
          queryKey: ['avatar-image', shortcutTarget.username, shortcutTarget.avatar],
          queryFn: () => api.getAvatarImage(shortcutTarget.username ?? '', shortcutTarget.avatar),
          staleTime: Infinity,
        }),
      );
      const result = await plugin.pin(belovedShortcutRequest(shortcutTarget, icon));
      if (result.updated) toast.success('Home screen shortcut updated');
      else if (result.requested) toast.success('Added to home screen');
      else toast.error('This home screen cannot add shortcuts');
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Could not add it to the home screen');
    }
  }, [shortcutTarget, queryClient]);

  const back = useCallback(() => {
    // Back to Family (where the couple's chat lives) when there is history to
    // return to, otherwise the family hub.
    if (window.history.length > 1) navigate(-1);
    else navigate('/family');
  }, [navigate]);

  if (!eligible) return <AccessRefused />;

  if (status.isLoading) {
    return (
      <div className="flex min-h-[50vh] items-center justify-center gap-2 text-sm text-slate-400" role="status">
        <Loader2 size={18} className="animate-spin" aria-hidden /> Opening Beloved...
      </div>
    );
  }

  // No beloved couple chat for this user (or the server says not eligible).
  if (!belovedChat || !vault) {
    return <AccessRefused />;
  }

  if (!unlocked) {
    return (
      <div className="mx-auto flex min-h-[60vh] w-full max-w-2xl items-center justify-center">
        <LockScreen
          token={belovedChat.token}
          info={belovedChat}
          vault={vault}
          partner={belovedChat.partner_name}
          autoPromptedRef={autoPrompted}
        />
      </div>
    );
  }

  return (
    <BelovedPage
      token={belovedChat.token}
      vault={vault}
      initialTab={askedTab}
      initialTabSeq={tabSeq}
      onClose={back}
      onAddToHome={shortcutSupport.data ? () => { void addToHome(); } : undefined}
    />
  );
}
