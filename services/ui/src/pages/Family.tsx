import { Link, useSearchParams } from 'react-router-dom';
import { Brain, Brush, ChevronRight, Crown, Gamepad2, Megaphone, MessageCircle, Phone, UserPlus } from 'lucide-react';
import ChatPanel from '../components/chat/ChatPanel';
import AnnouncementsPanel from '../components/family/AnnouncementsPanel';
import ArcadeGames from '../components/family/ArcadeGames';
import ArcadeScores from '../components/family/ArcadeScores';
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
      className={`mx-auto flex w-full min-w-0 max-w-6xl flex-col gap-1.5 px-1 pb-clear-bottom-bar sm:gap-3 sm:px-0`}
      data-testid="family-page"
    >
      {/* Compact sticky header: title + quick actions + tabs in two tight rows.
          The first chat stays visible on a phone because this header is short
          and the widget strip scrolls away. */}
      <header
        className="sticky top-0 z-10 shrink-0 space-y-1 rounded-2xl border border-white/10 bg-slate-900/95 px-2 pb-2 pt-2 backdrop-blur sm:space-y-1.5 sm:pb-2 sm:px-3"
      >
        <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
          <h1 className="shrink-0 text-lg font-bold tracking-tight text-white sm:text-xl">{externalGamesOnly ? 'Games' : 'Family'}</h1>
          <div className="flex min-w-0 flex-wrap items-center justify-end gap-1 sm:gap-2">
            {!isExternal && (user?.family_role === 'father' || user?.family_role === 'mother') && (
              <Link
                to="/family/guests"
                aria-label="Manage guests"
                title="Manage guests"
                className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center gap-1.5 rounded-full border border-white/15 px-2 text-xs font-medium text-slate-200 hover:bg-white/[0.06]"
              >
                <UserPlus size={16} aria-hidden />
                <span className="hidden sm:inline">Guests</span>
              </Link>
            )}
            {!isExternal && <SafetyButtons compact />}
          </div>
        </div>
        <div
          className="grid w-full auto-cols-auto grid-flow-col gap-0.5 sm:auto-cols-fr"
          role="tablist"
          aria-label="Family sections"
        >
          {tabs.map(({ id, label, icon: Icon }) => {
            return (
              <button
                key={id}
                role="tab"
                aria-selected={effectiveTab === id}
                aria-label={label}
                title={label}
                onClick={() => changeTab(id)}
                className={`relative flex min-h-[44px] min-w-0 flex-col items-center justify-center gap-0.5 rounded-full px-0.5 py-1.5 text-[11px] font-medium leading-tight transition sm:flex-row sm:items-center sm:justify-center sm:gap-1.5 sm:px-3 sm:text-sm ${
                  effectiveTab === id ? 'bg-gradient-to-br from-purple-500 to-indigo-600 text-white shadow' : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                <Icon size={14} className="shrink-0" aria-hidden />
                <span className="block w-full truncate text-center sm:w-auto">{label}</span>
              </button>
            );
          })}
        </div>
      </header>

      {!isExternal && effectiveTab !== null && <FamilyDashboardWidgets />}

      {effectiveTab === 'chat' && (
        <div key="chat" className="family-tab-in min-h-0">
          <ChatPanel onOpenTab={changeTab} fillContainer />
        </div>
      )}

      {effectiveTab === 'calls' && (
        <div key="calls" data-testid="family-calls-tab" className="family-tab-in w-full min-w-0 max-w-full">
          <FamilyCalls />
        </div>
      )}

      {effectiveTab === 'games' && (
        <div key="games" className="family-tab-in space-y-4" data-testid="family-games-tab">
          <FamilyGames />
          <ArcadeScores />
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
        <div key="create" className="family-tab-in space-y-4" data-testid="family-create">
          <p className="px-1 text-xs text-slate-400">
            Draw, make a song or keep a recipe. Drawings and songs can be sent straight into a conversation.
          </p>
          <DrawCanvas />
          <MakeMusic />
          <Recipes />
        </div>
      )}
      {effectiveTab === 'announce' && (
        <div key="announce" className="family-tab-in space-y-4" data-testid="family-announce">
          <AnnouncementsPanel />
        </div>
      )}
    </div>
  );
}
