import { Capacitor, registerPlugin } from '@capacitor/core';
import { TEST_HOOKS } from '../lib/testHooks';

/** One game a home-screen shortcut can open: the art to draw, not a message. */
export interface ChatShortcutGame {
  /** Stable per game (`game:<slug>`), so adding again updates it. */
  slug: string;
  /** The game's name, for the label. */
  name: string;
  /** The game's own emoji, drawn on the colour when the launcher has no picture. */
  emoji?: string;
  /** Gradient start for the icon (#rrggbb). */
  color?: string;
  /** Gradient end for the icon (#rrggbb). */
  colorTo?: string;
  /** Play count supplied by the games API. */
  plays?: number;
  /** Last local launch, in milliseconds since the Unix epoch. */
  lastPlayed?: number;
}

/** How far "add all games" has reached, as the launcher requests each icon. */
export interface PinAllProgress {
  done: number;
  total: number;
  /** The game being pinned, for a progress line. */
  label?: string;
}

/** What "add all games" asked for and how much was already on the home screen. */
export interface PinAllResult {
  /** Games on the shelf, after repeats are ignored. */
  total: number;
  /** Games that needed an icon. */
  missing: number;
  /** Pin requests the launcher accepted. */
  requested: number;
  /** Games the launcher already had pinned. */
  skipped: number;
}

export interface ChatShortcutRequest {
  /** Stable per conversation (`chat:<token>`), so adding again updates it. */
  id: string;
  /** The other person's name, or the group's. */
  label: string;
  /** The in-app page to open: `/family?chat=<token>`. */
  path: string;
  /** Background for the icon and the monogram (#rrggbb). */
  color: string;
  /** Gradient end for game art (#rrggbb). */
  colorTo?: string;
  /** Drawn on `color` when there is no picture. */
  monogram: string;
  /** The game's own emoji, drawn on the colour when there is no picture. Absent for chats. */
  emoji?: string;
  /** The picture as base64 PNG (no `data:` prefix); absent means the monogram or emoji. */
  icon?: string;
}

/**
 * Home-screen shortcuts for chat conversations and for games (Android).
 *
 * The native side (JarvisChatShortcut, ChatShortcutPlugin.java) asks the
 * launcher to pin a shortcut with the other person's name and picture, and
 * also publishes it as a long-lived conversation shortcut (long-press on the
 * Jarvis icon). Tapping it opens the app on `path`, the same way a chat
 * notification does; a private chat's path lands on its lock screen. A game
 * shortcut carries the game's own emoji on its colour instead of a picture.
 *
 * Only on an APK with the plugin. The web build (and an older APK) never
 * offers it.
 */
export interface ChatShortcutPluginInterface {
  /** Whether this phone's launcher can pin shortcuts. */
  supported(): Promise<{ supported: boolean }>;
  /** `updated`: it was on the home screen already; `requested`: Android is adding it (it may show its own dialog). */
  pin(options: ChatShortcutRequest): Promise<{ requested: boolean; updated: boolean }>;
  /**
   * Pin a game or Music without publishing it in the long-press list. Not on
   * APKs before this build; callers fall back to `pin`.
   */
  pinIcon?(options: ChatShortcutRequest): Promise<{ requested: boolean; updated: boolean }>;
  /**
   * A chat was opened: keep it for the launcher's widget list ("Jarvis chat")
   * and the long-press list, without pinning. Not on APKs before build 689.
   */
  offer?(options: ChatShortcutRequest): Promise<void>;
  /**
   * Publish recent games as launcher shortcuts (the "Jarvis game" dynamic
   * shortcuts), for the home-screen icon flow the web side calls once the games
   * shelf loads. Not on APKs before this build; the web side checks.
   */
  publishGames?(options: { games: ChatShortcutGame[] }): Promise<void>;
  /**
   * Ask the launcher to pin every game it does not already have, one after
   * another ("Add all games to home screen"). Each pin shows Android's own
   * confirmation. Not on APKs before this build; the web side checks.
   */
  pinAll?(options: { games: ChatShortcutGame[] }): Promise<PinAllResult>;
  /**
   * Each "add all" pin request went out: `done` of `total`, in shelf order.
   * Only on APKs with `pinAll`.
   */
  addListener?(
    event: 'pinAllProgress',
    listener: (progress: PinAllProgress) => void,
  ): Promise<{ remove: () => Promise<void> }>;
  /** The conversation is gone: the shortcut stays on the home screen greyed out with `message`. */
  disable(options: { id: string; message: string }): Promise<void>;
}

const registered = registerPlugin<ChatShortcutPluginInterface>('JarvisChatShortcut');

declare global {
  interface Window {
    /** Hermetic browser tests only (see lib/testHooks.ts): stands in for the Android plugin. */
    __jarvisChatShortcutMock?: ChatShortcutPluginInterface;
  }
}

/** The plugin, or null where there is none (the web build, iOS). */
export function chatShortcutPlugin(): ChatShortcutPluginInterface | null {
  if (TEST_HOOKS && typeof window !== 'undefined' && window.__jarvisChatShortcutMock) {
    return window.__jarvisChatShortcutMock;
  }
  return Capacitor.isNativePlatform() && Capacitor.getPlatform() === 'android' ? registered : null;
}

/** Whether "Add to home screen" can be offered: the plugin is there and the launcher pins. */
export async function chatShortcutSupported(plugin = chatShortcutPlugin()): Promise<boolean> {
  if (!plugin) return false;
  try {
    return Boolean((await plugin.supported()).supported);
  } catch {
    // An APK without the plugin answers "not implemented": not offered.
    return false;
  }
}

export default registered;
