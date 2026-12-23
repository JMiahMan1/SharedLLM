import { Link, useSearchParams } from 'react-router-dom';
import { Brain, Brush, ChevronRight, Crown, Gamepad2, Megaphone, MessageCircle, Phone } from 'lucide-react';
import ChatPanel from '../components/chat/ChatPanel';
import AnnouncementsPanel from '../components/family/AnnouncementsPanel';
import ArcadeGames from '../components/family/ArcadeGames';
import FamilyGames from '../components/family/FamilyGames';
import FamilyMeetings from '../components/family/FamilyMeetings';
import FamilyCalls from '../components/family/FamilyCalls';
import FamilyDashboardWidgets from '../components/family/FamilyDashboardWidgets';
import DrawCanvas from '../components/family/DrawCanvas';
import MakeMusic from '../components/family/MakeMusic';
import SafetyButtons from '../components/family/SafetyButtons';
import Recipes from './Recipes';
import { lockedFamilyTabs, useLockedMode } from '../lib/lockedMode';
import { useAuth } from '../context/AuthContext';

type Tab = 'chat' | 'calls' | 'games' | 'create' | 'announce';

/** The Bible games that exist today, one tap away from the family hub. */
const BIBLE_GAMES = [
  { icon: Crown, name: 'Daily Bible Quiz', detail: 'Ten questions, the same for the whole family, with a leaderboard', to: '/bible?tab=play' },
  { icon: Gamepad2, name: 'Bible games', detail: 'Verse Race, Which Book?, Fill the Gap, What Comes Next?', to: '/bible?tab=play' },
  { icon: Brain, name: 'Memory verses', detail: 'Learn verses by heart with spaced review', to: '/bible?tab=memorize' },
];

// Short labels for the tab bar at narrow widths (320px)
const TAB_SHORT_LABELS: Record<Tab, string> = {
  chat: 'Chats',
  calls: 'Calls',
  announce: 'Announce',
  games: 'Games',
  create: 'Draw',
};

const TABS: Array<{ id: Tab; label: string; icon: typeof MessageCircle }> = [
  { id: 'chat', label: 'Chat', icon: MessageCircle },
  { id: 'calls', label: 'Calls', icon: Phone },
  { id: 'announce', label: 'Announce', icon: Megaphone },
  { id: 'games', label: 'Games', icon: Gamepad2 },
  { id: 'create', label: 'Create', icon: Brush },
];

/**
 * Family hub: chat, games and making things together.
 *
 * Chat is Nextcloud Talk (the same rooms as the Nextcloud app). Games are the
 * arcade and the Bible games; Create is drawing, songs and the family
 * cookbook, and a drawing or a song can be sent straight into a conversation.
 * "On my way" and SOS sit beside the title on every tab. ``?tab=create`` opens
 * a tab directly (a "your song is ready" notice links there).
 * See docs/FAMILY_HUB.md.
 */
export default function Family() {
  const [searchParams, setSearchParams] = useSearchParams();
  const { user } = useAuth();
  const isExternal = user?.account_scope === 'external';
  const allowedApps = Array.isArray(user?.allowed_apps) ? user.allowed_apps : [];
  const externalGamesOnly = isExternal && allowedApps.includes('games');

  // A deep link that names a game (?play=<slug>) without naming a tab still
  // belongs on the games tab; the default below would have dropped it on chat.
  const requestedTab = TABS.find((t) => t.id === searchParams.get('tab'))?.id;
  const tab: Tab = requestedTab ?? (searchParams.get('play') || externalGamesOnly ? 'games' : 'chat');
  // Opened from the screen-time lock: only the tabs a parent left open show.
  const locked = useLockedMode();
  const openTabs = locked.active ? lockedFamilyTabs(locked.sections) : null;
  const baseTabs = openTabs ? TABS.filter((t) => openTabs.has(t.id)) : TABS;
  // External accounts only see the app surfaces they were granted (e.g. Games).
  const tabs = externalGamesOnly ? baseTabs.filter((t) => t.id === 'games') : baseTabs;
  // A locked mode that hides the requested tab uses the first tab it leaves
  // open. If it leaves none open, no family panel may render.
  const effectiveTab: Tab | null = (openTabs || externalGamesOnly)
    ? tabs.find((t) => t.id === tab)?.id ?? tabs[0]?.id ?? null
    : tab;

  const changeTab = (next: Tab) => {
    const params = new URLSearchParams(searchParams);
    if (next === 'chat') params.delete('tab');
    else params.set('tab', next);
    setSearchParams(params, { replace: true });
  };

  return (
    <div
      // On a phone the chat tab is exactly the shell's height and only the
      // conversation list scrolls; the other tabs scroll the page as usual.
      className={`mx-auto flex w-full min-w-0 max-w-6xl flex-col gap-2 px-1 sm:gap-3 sm:px-0 ${
        effectiveTab === 'chat' ? 'max-lg:min-h-full lg:pb-28' : 'pb-28'
      }`}
      data-testid="family-page"
    >
      {/* Sticky header: title + safety buttons on left, tabs on right.
          Tabs show short labels even at 320px so all five fit.
          Header shrinks on scroll to give more room to content. */}
      <div className="sticky top-0 z-10 flex shrink-0 flex-wrap items-center gap-x-2 gap-y-1.5 px-1 bg-gradient-to-b from-slate-950 via-slate-950/95 to-transparent pb-2 sm:pb-0">
        <h1 className="shrink-0 text-xl font-bold tracking-tight text-white">{externalGamesOnly ? 'Games' : 'Family'}</h1>
        {!isExternal && <SafetyButtons />}
        <div className="flex grow justify-end min-w-0">
          <div
            className="flex w-full overflow-x-auto rounded-full border border-white/10 bg-slate-900/80 p-1 [scrollbar-width:none]"
            role="tablist"
            aria-label="Family sections"
          >
            {tabs.map(({ id, label, icon: Icon }) => {
              const shortLabel = TAB_SHORT_LABELS[id];
              return (
                <button
                  key={id}
                  role="tab"
                  aria-selected={effectiveTab === id}
                  aria-label={label}
                  title={label}
                  onClick={() => changeTab(id)}
                  className={`flex min-h-10 flex-1 items-center justify-center gap-1 whitespace-nowrap rounded-full px-2.5 text-[12px] font-medium transition ${
                    effectiveTab === id ? 'bg-gradient-to-br from-purple-500 to-indigo-600 text-white shadow' : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  <Icon size={15} className="shrink-0" />
                  <span className="inline-block truncate max-w-[4.5rem]">{shortLabel}</span>
                </button>
              );
            })}
          </div>
        </div>
      </div>

      {!isExternal && effectiveTab !== null && <FamilyDashboardWidgets />}

      {effectiveTab === 'chat' && <ChatPanel onOpenTab={changeTab} fillContainer />}

      {effectiveTab === 'calls' && (
        <div data-testid="family-calls-tab" className="w-full min-w-0 max-w-full">
          <FamilyCalls />
        </div>
      )}

      {effectiveTab === 'games' && (
        <div className="space-y-4" data-testid="family-games-tab">
          <FamilyGames />
          <FamilyMeetings />
          <ArcadeGames />
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {BIBLE_GAMES.map(({ icon: Icon, name, detail, to }) => (
              <Link
                key={name}
                to={to}
                className="glass-panel group flex min-h-14 items-start gap-3.5 rounded-2xl border border-white/10 p-4 transition-all hover:border-purple-400/40 hover:bg-white/[0.04]"
              >
                <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-purple-400/30 bg-gradient-to-br from-purple-500/20 to-indigo-500/10 text-purple-200">
                  <Icon size={18} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block font-bold text-white">{name}</span>
                  <span className="mt-1 block text-xs leading-relaxed text-slate-400">{detail}</span>
                </span>
                <ChevronRight size={16} className="mt-1 shrink-0 text-slate-500 transition-transform group-hover:translate-x-0.5 group-hover:text-purple-200" />
              </Link>
            ))}
          </div>
        </div>
      )}

      {effectiveTab === 'create' && (
        <div className="space-y-4" data-testid="family-create">
          <p className="px-1 text-xs text-slate-400">
            Draw, make a song or keep a recipe. Drawings and songs can be sent straight into a conversation.
          </p>
          <DrawCanvas />
          <MakeMusic />
          <Recipes />
        </div>
      )}
      {effectiveTab === 'announce' && (
        <div className="space-y-4" data-testid="family-announce">
          <AnnouncementsPanel />
        </div>
      )}
    </div>
  );
}
