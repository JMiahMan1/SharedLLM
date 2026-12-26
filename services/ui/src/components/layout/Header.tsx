import { useState, useMemo, useRef, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { Search, Bell, LogOut, Satellite, User as UserIcon, Settings, Shield, ChevronUp, Loader2, Mic } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../services/api';
import type { TelemetryNotification } from '../../types/api';
import { useAuth } from '../../context/AuthContext';
import { useLocation } from '../../context/LocationContext';
import { useSystemHealth } from '../../hooks/useSystemHealth';
import { PHONE_QUERY, useMediaQuery } from '../../hooks/useMediaQuery';
import { relativeTime } from '../../lib/wanderTrips';
import { useClearedAt, useDismissed, newerThan } from '../../lib/clearedAt';
import SwipeToDismiss from '../ui/SwipeToDismiss';
import NotificationActions from './NotificationActions';
import UserAvatar from '../UserAvatar';
import { mayUsePrivateChat } from '../chat/privateChatModel';
import { navPagesFor } from './navItems';
import { useIntegrations } from '../../hooks/useIntegrations';
import { useDialogFocus } from '../../lib/focusTrap';
import { sharePushKey } from '../../lib/push';
import { noticeHref } from '../../lib/noticeLink';
import { openVoiceAssistant } from '../../lib/voiceLaunch';

// Navigation search index: the header box is a *command-palette* style finder
// for pages/tabs/settings, distinct from the RAG/semantic search on Knowledge.
// Pages come from the shared nav list; these are the extra destinations.
type NavItem = { label: string; path: string; section: string; keywords: string };
const EXTRA_ITEMS: NavItem[] = [
  { label: 'Accounts & Integrations', path: '/identity', section: 'Pages', keywords: 'identity users accounts credentials api keys home assistant nextcloud github voice devices' },
  { label: 'Profile Settings', path: '/settings', section: 'Settings', keywords: 'account name password' },
  { label: 'RAG / Storage Settings', path: '/knowledge', section: 'Settings', keywords: 'embeddings collections purge index' },
  { label: 'Voice Assistant', path: '/settings', section: 'Settings', keywords: 'microphone speech tts' },
];

/** When the bell was last opened; notices newer than this light the dot. */

const SEEN_KEY = 'jarvis_notifications_seen_at';
/** When "Clear all" was last used; older notices stay hidden on this device. */
const CLEARED_KEY = 'jarvis_notifications_cleared_at';
const DISMISSED_KEY = 'jarvis_notifications_dismissed';

const Header = () => {
  const { user, logout } = useAuth();
  const { isTracking } = useLocation();
  const navigate = useNavigate();
  // The same ['me'] cache AvatarPicker and Identity write to, so a new photo
  // reaches the header without a reload. AuthContext's profile seeds the cache
  // on first paint, so this does not add a duplicate /users/me request.
  const { data: accountProfile } = useQuery({
    queryKey: ['me'],
    queryFn: () => api.getMe(),
    initialData: user ?? undefined,
    enabled: Boolean(user),
    staleTime: 5 * 60 * 1000,
  });
  const account = accountProfile ?? user;
  const [navQuery, setNavQuery] = useState('');
  const [navOpen, setNavOpen] = useState(false);
  const [navActiveIndex, setNavActiveIndex] = useState(0);
  const navRef = useRef<HTMLDivElement>(null);
  const navInputRef = useRef<HTMLInputElement>(null);
  const [profileOpen, setProfileOpen] = useState(false);
  const profileMenuRef = useDialogFocus<HTMLDivElement>(profileOpen, () => setProfileOpen(false));
  const [showNotifications, setShowNotifications] = useState(false);
  const profileRef = useRef<HTMLDivElement>(null);
  const bellRef = useRef<HTMLDivElement>(null);

  const { hubs } = useIntegrations();
  const isCouple = mayUsePrivateChat(user);
  const accountScope = user?.account_scope;
  const allowedApps = user?.allowed_apps;
  const navItems = useMemo<NavItem[]>(() => {
    const base = navPagesFor(!!user?.is_admin, hubs, { isCouple, accountScope, allowedApps: allowedApps ?? [] }).map(({ label, path, keywords }) => ({ label, path, keywords, section: 'Pages' }));
    // External accounts only see their allowed apps; admin/family extras would leak household surfaces.
    if (accountScope === 'external') return base;
    return [...base, ...EXTRA_ITEMS];
  }, [user?.is_admin, hubs, isCouple, accountScope, allowedApps]);

  const matches = useMemo(() => {
    const q = navQuery.trim().toLowerCase();
    if (!q) return [];
    return navItems.filter((it) =>
      (it.label + ' ' + it.keywords + ' ' + it.section).toLowerCase().includes(q)
    ).slice(0, 12);
  }, [navQuery, navItems]);

  // A browser notice's buttons act as whoever is signed in here (public/push-sw.js).
  useEffect(() => {
    sharePushKey().catch((e: unknown) => console.warn('[push] could not hand the key to the push worker', e));
  }, [user?.username]);

  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      if (navRef.current && !navRef.current.contains(e.target as Node)) setNavOpen(false);
    };
    document.addEventListener('mousedown', onClick);
    return () => document.removeEventListener('mousedown', onClick);
  }, []);

  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      if (profileRef.current && !profileRef.current.contains(e.target as Node)) setProfileOpen(false);
      if (bellRef.current && !bellRef.current.contains(e.target as Node)) setShowNotifications(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setProfileOpen(false);
        setShowNotifications(false);
      }
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        navInputRef.current?.focus();
        navInputRef.current?.select();
        setNavOpen(true);
      }
    };
    document.addEventListener('mousedown', onClick);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onClick);
      document.removeEventListener('keydown', onKey);
    };
  }, []);
  
  const { data: health, isLoading, error } = useSystemHealth();

  // The full prompt overflows the phone header (the bar shares its row with the
  // mic), so the narrow screen gets a short one. The aria-label stays the full
  // sentence, so the control is still described the same way everywhere.
  const isPhone = useMediaQuery(PHONE_QUERY);

  // The bell shows this user's own notices from the telemetry outbox: family
  // arrivals/departures, leave-by reminders, finished reports: the same
  // notices the Android app raises as system notifications. It used to show
  // filtered system *logs* (admin only), which never matched anything, and
  // its "Clear All" wiped the whole system log.
  const {
    data: notifications = [],
    isLoading: notificationsLoading,
    isError: notificationsError,
    refetch: refetchNotifications,
  } = useQuery<TelemetryNotification[]>({
    queryKey: ['header-notifications'],
    queryFn: async () => {
      const { notifications: items } = await api.getTelemetryNotifications(20);
      return [...(items ?? [])].sort((x, y) => (y.created_at ?? '').localeCompare(x.created_at ?? ''));
    },
    refetchInterval: 60_000,
    enabled: !!user,
  });

  // Periodic background check for service updates (admin accounts only).
  // Same query key as Admin so pull/restart invalidations refresh the badge.
  useQuery({
    queryKey: ['service-updates'],
    queryFn: () => api.checkAllUpdates(),
    enabled: !!user?.is_admin,
    refetchInterval: 300000, // 5 minutes
    refetchOnWindowFocus: false,
    staleTime: 60000,
  });

  const [seenAt, markSeen] = useClearedAt(SEEN_KEY);
  // "Clear all" hides the current notices on this device; the outbox keeps
  // them (they are also the phone's notification history).
  const [clearedAt, clearNotifications] = useClearedAt(CLEARED_KEY);
  // A single notice swiped away stays hidden on this device too.
  const [dismissed, dismissNotification] = useDismissed(DISMISSED_KEY);
  const visible = newerThan(notifications, clearedAt, (n) => n.created_at).filter((n) => !dismissed.has(String(n.id)));
  const unread = newerThan(visible, seenAt, (n) => n.created_at).length;

  const toggleNotifications = () => {
    const opening = !showNotifications;
    setShowNotifications(opening);
    if (opening && notifications[0]?.created_at) markSeen(notifications[0].created_at);
  };

  const isReady = health?.status === 'READY';
  const statusColor = error ? 'bg-red-500' : (isLoading ? 'bg-yellow-500' : (isReady ? 'bg-green-500' : 'bg-red-400'));
  const statusText = error ? 'Offline' : (isLoading ? 'Polling...' : (health?.status || 'Unknown'));

  return (
    <header className="h-14 md:h-20 flex items-center justify-between px-4 md:px-8 bg-transparent">
      {/* On a phone this used to be `md:flex hidden`, so the only way to reach
          the pages that are not pinned to the bottom bar was to scroll the More
          sheet. The phone header renders it too now, just smaller. */}
      <div className="flex-1 min-w-0 max-w-2xl relative group flex mr-3 md:mr-6" ref={navRef}>
        <div className="absolute inset-y-0 left-3 md:left-4 flex items-center pointer-events-none text-slate-400 group-focus-within:text-purple-400 transition-colors">
          <Search size={20} />
        </div>
        <input
          ref={navInputRef}
          type="text"
          value={navQuery}
          onChange={(e) => { setNavQuery(e.target.value); setNavOpen(true); setNavActiveIndex(0); }}
          onFocus={() => setNavOpen(true)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') { setNavOpen(false); setNavQuery(''); navInputRef.current?.blur(); }
            if (e.key === 'ArrowDown' && matches.length > 0) {
              e.preventDefault();
              setNavOpen(true);
              setNavActiveIndex((i) => (i + 1) % matches.length);
            }
            if (e.key === 'ArrowUp' && matches.length > 0) {
              e.preventDefault();
              setNavOpen(true);
              setNavActiveIndex((i) => (i - 1 + matches.length) % matches.length);
            }
            if (e.key === 'Enter' && matches.length > 0) {
              const target = matches[navActiveIndex] ?? matches[0];
              navigate(target.path);
              setNavOpen(false); setNavQuery(''); setNavActiveIndex(0);
            }
          }}
          placeholder={isPhone ? 'Search...' : 'Search everything...'}
          data-global-search
          className="w-full glass-input pl-11 md:pl-12 lg:pr-14 h-10 text-base md:h-12 md:text-lg"
          aria-label="Search pages, tabs and settings"
        />
        {!navQuery && (
          <kbd className="pointer-events-none hidden lg:inline-flex items-center gap-0.5 absolute right-3 top-1/2 -translate-y-1/2 rounded-md border border-white/10 bg-white/5 px-1.5 py-0.5 font-mono text-xs text-slate-400">
            ⌘K
          </kbd>
        )}
        {navOpen && navQuery.trim() && (
          <div className="absolute top-12 md:top-14 left-0 right-0 z-50 glass-menu p-2 max-h-96 overflow-y-auto">
            {matches.length === 0 ? (
              <p className="text-xs text-slate-500 px-3 py-3">No matches found.</p>
            ) : (
              matches.map((m, idx) => (
                <button
                  key={`${m.path}-${m.label}`}
                  onClick={() => { navigate(m.path); setNavOpen(false); setNavQuery(''); setNavActiveIndex(0); }}
                  onMouseEnter={() => setNavActiveIndex(idx)}
                  className={`w-full flex items-center justify-between gap-3 px-3 py-2.5 pointer-coarse:min-h-11 rounded-lg text-left transition-colors ${idx === navActiveIndex ? 'bg-white/10' : 'hover:bg-white/5'}`}
                >
                  <span className="text-sm text-white font-medium">{m.label}</span>
                  <span className="text-xs font-black uppercase tracking-widest text-slate-500 bg-white/5 px-2 py-0.5 rounded-md">
                    {m.section}
                  </span>
                </button>
              ))
            )}
          </div>
        )}
      </div>

      <div className="flex items-center gap-3 md:gap-6 ml-auto md:ml-0">
        <div className="hidden md:flex items-center gap-1.5 p-2 rounded-lg" title={isTracking ? 'Location tracking active' : 'Location tracking paused'}>
          <Satellite size={16} className={isTracking ? 'text-green-400' : 'text-slate-600'} />
          <div className={`w-1.5 h-1.5 rounded-full ${isTracking ? 'bg-green-400' : 'bg-red-500'}`} />
        </div>

        {/* The dashboard banner is the one place a degraded system is spelled out,
            so this dot only reports it (tooltip and aria-label, not a second
            headline competing with that banner). */}
        <div
          className="hidden sm:flex items-center glass-panel neon-border px-3 py-2"
          role="img"
          aria-label={`System status: ${statusText}`}
          title={`System status: ${statusText}`}
        >
          <div className={`w-2 h-2 rounded-full ${statusColor} animate-pulse`} />
        </div>

        {/* On every page, not only the dashboard: the sheet lives in the shell's
            voice host, so this just raises it over whatever is showing. */}
        <button
          onClick={() => openVoiceAssistant()}
          aria-label="Ask Jarvis"
          title="Ask Jarvis"
          className="glass-card p-3 hover:bg-white/5 transition-colors"
        >
          <Mic size={20} className="text-[var(--site-accent)]" />
        </button>

        <div className="relative" ref={bellRef}>
          <button
            onClick={toggleNotifications}
            aria-label={unread ? `Notifications, ${unread} new` : 'Notifications'}
            aria-expanded={showNotifications}
            className="glass-card p-3 relative hover:bg-white/5 transition-colors"
          >
            <Bell size={20} className="text-slate-300" />
            {unread > 0 && (
              <span className="absolute top-2 right-2 w-2 h-2 rounded-full bg-emerald-500" />
            )}
          </button>

          {showNotifications && (
            <div className="fixed left-4 right-4 top-[calc(4rem+var(--safe-top))] sm:absolute sm:left-auto sm:top-auto sm:right-0 sm:mt-4 sm:w-80 glass-menu p-4 z-50 animate-in slide-in-from-top-2 duration-200">
              <div className="mb-3 flex items-center justify-between gap-3 border-b border-white/5 pb-2">
                <h4 className="text-sm font-bold text-white">Notifications</h4>
                <button
                  type="button"
                  aria-label="Close menu"
                  className="min-h-11 px-2 -mr-2 text-xs font-semibold text-slate-400 hover:text-white transition-colors"
                >
                  Clear all
                </button>
              </div>
              <div role="dialog" aria-modal="true" className="relative space-y-2 max-h-[60dvh] sm:max-h-72 overflow-y-auto pr-1 bg-black/60 backdrop-blur-sm">
                {visible.length > 0 && (
                  <button
                    onClick={() => {
                      clearNotifications(visible[0]?.created_at);
                      // Nothing left to read: the panel closes with them.
                      setShowNotifications(false);
                    }}
                    className="min-h-11 px-2 -mr-2 text-xs font-semibold text-slate-400 hover:text-white transition-colors"
                  >
                    Clear all
                  </button>
                )}
                {visible.length === 0 ? (
                  notificationsLoading ? (
                    <p className="flex items-center justify-center gap-2 py-6 text-xs text-slate-500">
                      <Loader2 size={14} className="animate-spin" /> Checking notifications...
                    </p>
                  ) : notificationsError ? (
                    <div className="py-6 text-center">
                      <p className="text-xs text-rose-300">Couldn't check notifications.</p>
                      <button
                        type="button"
                        onClick={() => void refetchNotifications()}
                        className="mt-2 min-h-9 rounded-lg bg-white/5 px-3 text-xs font-semibold text-[var(--site-text)] hover:bg-white/10"
                      >
                        Retry
                      </button>
                    </div>
                  ) : (
                    <p className="text-xs text-slate-500 text-center py-6">You're all caught up</p>
                  )
                ) : visible.slice(0, 10).map((n) => (
                  <SwipeToDismiss key={n.id} label={n.title} onDismiss={() => dismissNotification(String(n.id))}>
                    {(() => {
                      // The whole message, and a tap goes where the notice
                      // points (a verse, a chat, a report), as on the phone.
                      // Its link (the page and the item on it), else its older in-app url.
                      const target = noticeHref(n.data);
                      const content = (
                        <>
                          <p className="text-xs text-white font-medium break-words">{n.title}</p>
                          {(n.body || n.error) && (
                            <p className="text-xs text-slate-300 mt-1 break-words whitespace-pre-line">{n.body || n.error}</p>
                          )}
                          <p className="text-xs text-slate-500 mt-1.5">{relativeTime(n.created_at)}</p>
                        </>
                      );
                      const open = (path: string) => {
                        setShowNotifications(false);
                        navigate(path);
                      };
                      if (n.actions?.length) {
                        // A notice with buttons (a Home question, a timer): the buttons
                        // sit under the message, never inside the tap target.
                        return (
                          <div className="p-3 pr-10 rounded-xl bg-white/5 border border-white/5" data-testid="notification-with-actions">
                            {target ? (
                              <button type="button" onClick={() => open(target)} className="block w-full text-left" data-testid="notification-open">
                                {content}
                              </button>
                            ) : content}
                            <NotificationActions actions={n.actions} onOpen={open} />
                          </div>
                        );
                      }
                      return target ? (
                        <button
                          type="button"
                          onClick={() => open(target)}
                          className="block w-full p-3 pr-10 rounded-xl bg-white/5 border border-white/5 text-left hover:bg-white/10 hover:border-white/15"
                          data-testid="notification-open"
                        >
                          {content}
                        </button>
                      ) : (
                        <div className="p-3 pr-10 rounded-xl bg-white/5 border border-white/5">{content}</div>
                      );
                    })()}
                  </SwipeToDismiss>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="flex items-center gap-3">
          <div className="text-right hidden sm:block">
            <p className="text-sm font-semibold text-white">{account?.username || 'Guest'}</p>
            <p className="text-xs text-slate-500">{account?.is_admin ? 'Admin' : 'Family Member'}</p>
          </div>
          <div className="relative" ref={profileRef} data-testid="profile-menu-root">
            <button
              onClick={() => setProfileOpen((open) => !open)}
              aria-haspopup="menu"
              aria-expanded={profileOpen}
              aria-label="Account menu"
              className="w-11 h-11 rounded-full hover:scale-110 transition-transform group relative"
            >
              <UserAvatar
                username={account?.username || 'guest'}
                avatar={account?.avatar}
                name={account?.full_name || account?.username || 'Guest'}
                size={44}
                className="border border-white/20"
              />
              <div className="absolute -bottom-0.5 -right-0.5 w-4 h-4 rounded-full bg-slate-950 border border-white/20 flex items-center justify-center opacity-0 group-hover:opacity-100 group-focus-visible:opacity-100 pointer-coarse:opacity-100 transition-opacity">
                <ChevronUp size={10} />
              </div>
            </button>

            {profileOpen && (
              <div
                ref={profileMenuRef}
                tabIndex={-1}
                role="dialog"
                aria-modal="true"
                aria-label="Account menu"
                data-testid="profile-menu"
                className="absolute right-0 mt-2 w-60 glass-menu p-1.5 rounded-2xl z-50 outline-none"
              >
                <div className="flex items-center gap-2.5 px-3 py-2.5 border-b border-white/5 mb-1">
                  <UserAvatar
                    username={account?.username || 'guest'}
                    avatar={account?.avatar}
                    name={account?.full_name || account?.username || 'Guest'}
                    size={32}
                  />
                  <div className="min-w-0">
                    <p className="text-sm font-semibold text-white break-words [overflow-wrap:anywhere]">{account?.username || 'Guest'}</p>
                    <p className="text-xs text-slate-500">
                      {account?.is_admin ? 'Admin' : 'Family Member'}
                    </p>
                  </div>
                </div>

                <button
                  role="menuitem"
                  onClick={() => {
                    setProfileOpen(false);
                    navigate('/settings');
                  }}
                  className="w-full flex items-center gap-2.5 px-3 min-h-11 rounded-xl text-sm text-[var(--site-text)] hover:bg-slate-500/20 transition-colors"
                >
                  <Settings size={15} className="text-slate-400" /> Profile Settings
                </button>

                <button
                  role="menuitem"
                  onClick={() => {
                    setProfileOpen(false);
                    navigate('/identity');
                  }}
                  className="w-full flex items-center gap-2.5 px-3 min-h-11 rounded-xl text-sm text-[var(--site-text)] hover:bg-slate-500/20 transition-colors"
                >
                  <UserIcon size={15} className="text-slate-400" /> Accounts & Integrations
                </button>

                {user?.is_admin && (
                  <button
                    role="menuitem"
                    onClick={() => {
                      setProfileOpen(false);
                      navigate('/admin');
                    }}
                    className="w-full flex items-center gap-2.5 px-3 min-h-11 rounded-xl text-sm text-[var(--site-text)] hover:bg-slate-500/20 transition-colors"
                  >
                    <Shield size={15} className="text-purple-300" /> Admin Control Panel
                  </button>
                )}

                <div className="my-1 border-t border-white/5" />

                <button
                  role="menuitem"
                  data-testid="profile-menu-logout"
                  onClick={() => {
                    setProfileOpen(false);
                    logout();
                  }}
                  className="w-full flex items-center gap-2.5 px-3 min-h-11 rounded-xl text-sm text-rose-300 hover:bg-rose-500/10 transition-colors"
                >
                  <LogOut size={15} /> Log Out
                </button>
              </div>
            )}
          </div>
        </div>
      </div>
    </header>
  );
};

export default Header;
