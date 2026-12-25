import {
  AlarmClock,
  BookOpen,
  Brain,
  Bluetooth,
  Calendar,
  Cctv,
  ChefHat,
  CloudSun,
  Compass,
  Database,
  FileText,
  Flower,
  FolderKanban,
  HardDrive,
  Heart,
  HeartPulse,
  Images,
  LayoutDashboard,
  Mail,
  MonitorSmartphone,
  Music,
  Shield,
  ShieldHalf,
  SlidersHorizontal,
  Smartphone,
  StickyNote,
  Users,
  Bot,
  type LucideIcon,
} from 'lucide-react';
import { History as HistoryIcon, House, Thermometer, Zap } from 'lucide-react';
import { CalendarClock, ListTodo, Sparkles, Trophy, Workflow } from 'lucide-react';

/**
 * The app's pages, in one list for every navigator: the desktop sidebar, the
 * phone bottom bar (+ its More sheet) and the header's page finder. Three
 * hand-kept copies drifted: Lab was offered to non-admins on desktop (the
 * route bounces them), and Knowledge, Workspaces and Docs could not be
 * reached from a phone at all.
 */
export interface NavPage {
  icon: LucideIcon;
  label: string;
  path: string;
  /** Extra words the header finder matches on. */
  keywords: string;
  adminOnly?: boolean;
  /**
   * Shown only to an adult couple-role user (father/mother), never a minor,
   * never the system account. The server remains the real authority for the
   * feature's data; this only keeps the nav entry out of sight.
   */
  coupleOnly?: boolean;
  /** Label in the phone bottom bar, when it differs ("Home"). */
  mobileLabel?: string;
  /**
   * Label for a signed-in member who is not an admin, when the page means
   * something different to them. "Devices" is device management for a parent
   * and a list of the files a parent shares for a child, so the same word sent
   * a child somewhere they had no reason to look.
   */
  memberLabel?: string;
  /** Default slot (1-5) among the tabs pinned to the phone bottom bar. */
  pinnedOnMobile?: number;
  /** The section this page is listed under in the sidebar and the More sheet. */
  group: NavGroupKey;
  /** The section for a member who is not an admin, when it differs. */
  memberGroup?: NavGroupKey;
  /**
   * The home integration this page reads from. `homehub`: the page calls
   * HomeHub's own API (`/api/homehub/...`), which Home Assistant does not
   * have. `hub`: any home hub will do (HomeHub or Home Assistant). A page whose
   * integration is off is not listed, and its route says how to connect one.
   */
  requires?: HubRequirement;
}

/** Which home integrations are on (`GET /api/integrations/status`). */
export interface HubIntegrations {
  homehub: boolean;
  homeAssistant: boolean;
}

export type HubRequirement = 'homehub' | 'hub';

/** Both integrations on: for code that lists every page, such as saved bottom-bar choices. */
export const EVERY_HUB: HubIntegrations = { homehub: true, homeAssistant: true };

/** Is the integration a page or widget needs switched on? */
export function hubRequirementMet(requires: HubRequirement | undefined, hubs: HubIntegrations): boolean {
  if (requires === 'homehub') return hubs.homehub;
  if (requires === 'hub') return hubs.homehub || hubs.homeAssistant;
  return true;
}

/**
 * Sections of the nav. Seven home pages (Rooms, Climate, Energy, History,
 * Automations, Schedules, Cameras) landed at once and made one flat list of
 * twenty-six links; grouping them keeps "turn on a light" next to the other
 * everyday home controls and "write an automation" with the setup pages.
 */
export type NavGroupKey = 'everyday' | 'home' | 'manage' | 'library' | 'system';

export interface NavGroup {
  key: NavGroupKey;
  /** Heading shown above the section; the first section has none. */
  label: string;
}

export const NAV_GROUPS: NavGroup[] = [
  { key: 'everyday', label: 'Everyday' },
  { key: 'home', label: 'Home' },
  { key: 'manage', label: 'Manage home' },
  { key: 'library', label: 'Files and knowledge' },
  { key: 'system', label: 'System' },
];

export const NAV_PAGES: NavPage[] = [
  { icon: LayoutDashboard, label: 'Dashboard', mobileLabel: 'Home', path: '/', keywords: 'home overview jarvis widgets', pinnedOnMobile: 1, group: 'everyday' },
  { icon: Compass, label: 'Wander', path: '/wander', keywords: 'trips family circle presence travel drives vehicles fuel mileage locations map', pinnedOnMobile: 2, group: 'everyday' },
  { icon: HeartPulse, label: 'Health', path: '/fitness', keywords: 'steps workouts pedometer fitness goals achievements', pinnedOnMobile: 5, group: 'everyday' },
  { icon: Flower, label: 'Garden', path: '/garden', keywords: 'plants houseplants herbs watering care cadence soil light', group: 'everyday' },
  { icon: Users, label: 'Family', path: '/family', keywords: 'games talk chores rewards together recipes timers alarms announcements speakers devices notifications', pinnedOnMobile: 3, group: 'everyday' },
  // Beloved is the couple's own private space (E2EE), separate from Family Chat.
  // Only the couple-role parents see it; the server enforces the real access.
  { icon: Heart, label: 'Beloved', path: '/beloved', keywords: 'beloved couple marriage spouse love us together private', coupleOnly: true, group: 'everyday' },
  { icon: Images, label: 'Memories', path: '/memories', keywords: 'memories photos gallery awards stars family pictures shared keepsakes', group: 'everyday' },
  // The Mobile App's first-class alarms experience (docs/FAMILY_HUB.md): personal
  // alarms, shared household alarms, and alarms a parent set for a child's phone.
  { icon: AlarmClock, label: 'Alarms', path: '/alarms', keywords: 'alarms timers reminders snooze wake morning household family for child device ring', group: 'everyday' },
  { icon: ShieldHalf, label: 'Guardian', path: '/guardian', keywords: 'family guardian parental controls screen time safety children kids wellbeing', group: 'everyday' },
  // Each person's stats across Jarvis (docs/PROFILE_STATS.md): streaks, scores and habits, opt-in for the family.
  { icon: Trophy, label: 'Profile', path: '/profile', keywords: 'profile stats streaks scores high scores trivia quiz achievements badges me family', group: 'everyday' },
  { icon: House, label: 'Rooms', path: '/rooms', keywords: 'rooms areas lights switches thermostats media sensors home control', requires: 'homehub', group: 'home' },
  { icon: Bluetooth, label: 'Room detection', path: '/room-detection', keywords: 'rooms areas lights switches thermostats media sensors home control ble bluetooth presence train map rooms room detection fingerprint beacon', adminOnly: true, requires: 'homehub', group: 'home' },
  { icon: Thermometer, label: 'Climate', path: '/climate', keywords: 'thermostat temperature humidity heating cooling ac air handler', requires: 'homehub', group: 'home' },
  { icon: Cctv, label: 'Cameras', path: '/cameras', keywords: 'cameras live view security footage recordings garage backyard reolink doorbell', requires: 'homehub', group: 'home' },
  { icon: Zap, label: 'Energy', path: '/energy', keywords: 'energy power electricity usage kwh cost circuits peak utility bill', requires: 'homehub', group: 'home' },
  { icon: MonitorSmartphone, label: 'Remote', path: '/remote', keywords: 'remote control tv devices home assistant', requires: 'hub', group: 'home' },
  { icon: CalendarClock, label: 'Schedules', path: '/schedules', keywords: 'schedules thermostat programs hold away vacation energy timers scheduler', requires: 'homehub', group: 'manage' },
  { icon: Workflow, label: 'Automations', path: '/automations', keywords: 'automations scripts scenes rules triggers routines traces', requires: 'homehub', group: 'manage' },
  { icon: Smartphone, label: 'Devices', memberLabel: 'Shared files', path: '/devices', keywords: 'mdm device management inventory remote wipe lock update push shared school library files integrations pairing matter esphome add new phones', group: 'manage', memberGroup: 'library' },
  { icon: HistoryIcon, label: 'History', path: '/history', keywords: 'history graph chart sensor states timeline statistics', requires: 'hub', group: 'manage' },
  { icon: BookOpen, label: 'Bible', path: '/bible', keywords: 'scripture read verse devotional plan memorise quiz study blb', group: 'everyday' },
  { icon: StickyNote, label: 'Notes', path: '/notes', keywords: 'notes lists', group: 'everyday' },
  // The household's to-do and shopping lists (the hub's todo lists), for every member.
  { icon: ListTodo, label: 'Lists', path: '/lists', keywords: 'lists to-do todo shopping groceries reminders tasks checklist', requires: 'hub', group: 'everyday' },
  // The recipes page had a route but no entry anywhere, so the only way to it
  // was Family -> Create, which mounts the same screen inline.
  { icon: ChefHat, label: 'Recipes', path: '/recipes', keywords: 'recipes meals cooking food kitchen meal plan groceries ingredients', group: 'everyday' },
  { icon: Calendar, label: 'Calendar', path: '/calendar', keywords: 'schedule events', group: 'everyday' },
  { icon: CloudSun, label: 'Weather', path: '/weather', keywords: 'forecast temperature rain wind moon sun planner', group: 'everyday' },
  { icon: Music, label: 'Media', path: '/media', keywords: 'music assistant audiobookshelf player', pinnedOnMobile: 4, group: 'everyday' },
  { icon: Mail, label: 'Mail', path: '/mail', keywords: 'email inbox mailbox folders messages reading mailcow imap', group: 'everyday' },
  { icon: FolderKanban, label: 'Workspaces', path: '/workspaces', keywords: 'files folders registry', group: 'library' },
  { icon: HardDrive, label: 'Artifacts', path: '/artifacts', keywords: 'storage files generated audio images video documents quota', group: 'library' },
  { icon: Database, label: 'Knowledge', path: '/knowledge', keywords: 'rag semantic memory storage indexed files ha entities', group: 'library' },
  { icon: Bot, label: 'Curator', path: '/curator', keywords: 'curator operator jobs workspaces ai review agent chat', adminOnly: true, group: 'system' },
  { icon: Brain, label: 'Lab', path: '/lab', keywords: 'raven missions autonomous agent', adminOnly: true, group: 'system' },
  { icon: FileText, label: 'Docs', path: '/docs', keywords: 'documentation help api reference', group: 'library' },
  { icon: Sparkles, label: "What's new", path: '/changelog', keywords: 'changelog updates deploys release notes version history changes', group: 'system' },
  { icon: SlidersHorizontal, label: 'Settings', path: '/settings', keywords: 'preferences configuration profile', group: 'system' },
  { icon: Shield, label: 'Admin', path: '/admin', keywords: 'manage control panel users services', adminOnly: true, group: 'system' },
];

/**
 * The pages this user may open, in display order, with the labels that fit
 * them: a member who is not an admin sees "Shared files" where an admin sees
 * "Devices". A page whose home integration is off (`requires`) is left out.
 * `isCouple` is true only for an adult couple-role user (father/mother), never
 * a minor or the system account, and gates couple-only pages such as Beloved.
 */
export function isExternalScope(user: { account_scope?: string } | null | undefined): boolean {
  return user?.account_scope === 'external';
}

export function externalAllowedApps(user: { allowed_apps?: string[] | null } | null | undefined): string[] {
  return Array.isArray(user?.allowed_apps) ? user.allowed_apps : [];
}

/** Routes an external account may open per allowed app id. */
export const EXTERNAL_APP_ROUTES: Record<string, string[]> = {
  // Games live in the Family hub's Games tab and link into Bible game pages.
  games: ['/family', '/bible'],
};

/** The nav entries shown to an external account for a given allowed app id. */
const EXTERNAL_APP_NAV: Record<string, NavPage> = {
  games: {
    icon: Trophy,
    label: 'Games',
    path: '/family?tab=games',
    keywords: 'games arcade play bible quiz',
    group: 'everyday',
  },
};

export function navPagesFor(
  isAdmin: boolean,
  hubs: HubIntegrations = EVERY_HUB,
  isCoupleOrOpts: boolean | { isCouple?: boolean; accountScope?: string; allowedApps?: string[] } = false,
): NavPage[] {
  const opts = typeof isCoupleOrOpts === 'object' ? isCoupleOrOpts : { isCouple: isCoupleOrOpts };
  const isCouple = opts.isCouple ?? false;
  const accountScope = opts.accountScope ?? 'family';
  const allowedApps = opts.allowedApps ?? [];

  if (accountScope === 'external') {
    const seen = new Set<string>();
    const pages: NavPage[] = [];
    for (const app of allowedApps) {
      const page = EXTERNAL_APP_NAV[app];
      if (page && !seen.has(page.path)) {
        seen.add(page.path);
        pages.push(page);
      }
    }
    return pages;
  }

  return NAV_PAGES.filter((page) => (!page.adminOnly || isAdmin) && (!page.coupleOnly || isCouple) && hubRequirementMet(page.requires, hubs)).map((page) => {
    if (isAdmin) return page;
    return {
      ...page,
      ...(page.memberLabel ? { label: page.memberLabel } : {}),
      ...(page.memberGroup ? { group: page.memberGroup } : {}),
    };
  });
}

/** True when an external account is allowed to open this pathname. */
export function externalPathAllowed(pathname: string, allowedApps: string[]): boolean {
  const allowed = new Set<string>();
  for (const app of allowedApps) {
    for (const route of EXTERNAL_APP_ROUTES[app] ?? []) allowed.add(route);
  }
  // Always allow root-less landing resolution to be handled by caller.
  for (const route of allowed) {
    if (pathname === route || pathname.startsWith(`${route}/`)) return true;
  }
  return false;
}

export interface NavSection extends NavGroup {
  pages: NavPage[];
}

/**
 * The pages this user may open, in sections, in `NAV_GROUPS` order. A section
 * with nothing in it for this role is left out, so a member never sees an
 * empty "System" heading.
 */
export function navSectionsFor(isAdmin: boolean, pages: NavPage[] = navPagesFor(isAdmin)): NavSection[] {
  return NAV_GROUPS.map((group) => ({ ...group, pages: pages.filter((page) => page.group === group.key) }))
    .filter((section) => section.pages.length > 0);
}

/** The section a path belongs to (its own page or a child route), if any. */
export function sectionOfPath(sections: NavSection[], pathname: string): NavGroupKey | null {
  for (const section of sections) {
    for (const page of section.pages) {
      if (page.path === '/' ? pathname === '/' : pathname === page.path || pathname.startsWith(`${page.path}/`)) {
        return section.key;
      }
    }
  }
  return null;
}
