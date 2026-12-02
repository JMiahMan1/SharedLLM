import {
  chatShortcutPlugin,
  chatShortcutSupported,
  type ChatShortcutGame,
  type ChatShortcutPluginInterface,
  type ChatShortcutRequest,
  type PinAllProgress,
  type PinAllResult,
} from './chatShortcut';

/**
 * Home-screen shortcuts for one game, and for Music (Android).
 *
 * The native side is the same `JarvisChatShortcut` plugin
 * (ChatShortcutPlugin.java): it now accepts the Family Games and media pages
 * as well as conversations. Games and Music use `pinIcon`, which pins the
 * shortcut without taking one of the few long-press conversation slots.
 *
 * Only an Android APK with the plugin offers these; the web build and iOS
 * never see a button.
 */
export interface GameShortcutTarget {
  slug: string;
  title?: string;
  emoji?: string;
  category?: string;
  art?: { from?: string; to?: string } | null;
  plays?: number;
}

const COLORS = [
  '#1E3A8A',
  '#831843',
  '#0F172A',
  '#064E3B',
  '#0C4A6E',
  '#365314',
  '#451A03',
  '#4C1D95',
  '#78350F',
  '#1E1B4B',
];

function stableIndex(value: string, length: number): number {
  let hash = 0;
  for (let i = 0; i < value.length; i += 1) hash = (hash * 31 + value.charCodeAt(i)) | 0;
  return Math.abs(hash) % length;
}

function isHex(value: string | undefined): value is string {
  return typeof value === 'string' && /^#[0-9a-fA-F]{6}$/.test(value);
}

/** A stable id per game, so adding again updates rather than duplicates. */
export function gameShortcutId(slug: string): string {
  return `game:${slug}`;
}

/** The page that opens exactly this game (the SPA's one-shot `?play=` link). */
export function gameShortcutPath(slug: string): string {
  return `/family?tab=games&play=${encodeURIComponent(slug)}`;
}

/** One or two letters for the icon: the title's initials, else the slug's. */
export function gameShortcutMonogram(title: string, slug: string): string {
  const words = title
    .replace(/[^\p{L}\p{N} ]+/gu, ' ')
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (words.length === 0) return slug.slice(0, 2).toUpperCase();
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return (words[0][0] + words[words.length - 1][0]).toUpperCase();
}

/** What the Android plugin pins for a game: name, icon colours and its page. */
export function gameShortcutRequest(game: GameShortcutTarget): ChatShortcutRequest {
  const title = (game.title || game.slug).trim();
  const color = isHex(game.art?.from) ? game.art.from : COLORS[stableIndex(game.slug, COLORS.length)];
  return {
    id: gameShortcutId(game.slug),
    label: title,
    path: gameShortcutPath(game.slug),
    color,
    colorTo: isHex(game.art?.to) ? game.art.to : color,
    monogram: gameShortcutMonogram(title, game.slug),
    emoji: game.emoji ?? '',
  };
}

/** The native game record used for dynamic launcher shortcuts and cached art. */
export function gameShortcutInfo(game: GameShortcutTarget, lastPlayed?: number): ChatShortcutGame {
  const request = gameShortcutRequest(game);
  return {
    slug: game.slug,
    name: request.label,
    emoji: game.emoji ?? '',
    color: request.color,
    colorTo: request.colorTo,
    plays: Math.max(0, game.plays ?? 0),
    ...(lastPlayed === undefined ? {} : { lastPlayed }),
  };
}

/** Publish play history without requiring a launcher that supports direct pins. */
export async function publishGameShortcuts(games: GameShortcutTarget[], lastPlayedSlug?: string): Promise<void> {
  const plugin = gameShortcutPlugin();
  if (!plugin?.publishGames) return;
  const playedAt = lastPlayedSlug === undefined ? undefined : Date.now();
  const payload = games.map((game) =>
    gameShortcutInfo(game, game.slug === lastPlayedSlug ? playedAt : undefined),
  );
  try {
    await plugin.publishGames({ games: payload });
  } catch {
    // Older APKs do not publish game shortcuts.
  }
}

/** The one Music shortcut: opens the media player's Listen Now page. */
export function musicShortcutRequest(): ChatShortcutRequest {
  return {
    id: 'media:music',
    label: 'Music',
    path: '/media',
    color: '#0EA5E9',
    monogram: 'M',
  };
}

/** The shortcut plugin, or null on the web and iOS. */
export const gameShortcutPlugin = chatShortcutPlugin;

/** Whether this phone's launcher can pin shortcuts. */
export const gameShortcutSupported = chatShortcutSupported;

/** Pin without publishing a long-press shortcut. Older APKs have no
 * `pinIcon`; falling back to `pin` still opens the right page.
 */
export async function pinGameShortcut(
  plugin: ChatShortcutPluginInterface,
  request: ChatShortcutRequest,
): Promise<{ requested: boolean; updated: boolean }> {
  return plugin.pinIcon ? plugin.pinIcon(request) : plugin.pin(request);
}

/**
 * Ask the launcher to pin every game it does not already have. Older APKs
 * have no `pinAll`: nothing is requested, and the caller says so.
 */
export async function pinAllGameShortcuts(
  plugin: ChatShortcutPluginInterface,
  games: GameShortcutTarget[],
): Promise<PinAllResult> {
  if (!plugin.pinAll) {
    // Every game still needs an icon, but this APK cannot ask for one.
    return { total: games.length, missing: games.length, requested: 0, skipped: 0 };
  }
  return plugin.pinAll({ games: games.map((game) => gameShortcutInfo(game)) });
}

/** Listen for each "add all" pin request, in shelf order. Null on older APKs. */
export async function watchPinAllProgress(
  plugin: ChatShortcutPluginInterface,
  listener: (progress: PinAllProgress) => void,
): Promise<{ remove: () => Promise<void> } | null> {
  if (!plugin.addListener) return null;
  return plugin.addListener('pinAllProgress', listener);
}
