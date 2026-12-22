import { registerPlugin } from '@capacitor/core';
import type { PluginListenerHandle } from '@capacitor/core';

/**
 * Android's notifications: a native service holds the push stream
 * (/api/push/stream) and is also the UnifiedPush distributor for other apps.
 * Still registered as "ChatNotify" so web bundles and APKs of different ages
 * find each other.
 */
export interface ChatNotifyPluginInterface {
  /** Asks for notification permission (Android 13+) and starts listening. */
  start(): Promise<{ notifications: boolean }>;
  stop(): Promise<void>;
  /** Whether Jarvis's notices can show: allowed by Android (`app`) and the chat channel on (`chat`). Newer APKs only. */
  notificationState?(): Promise<{ app: boolean; chat: boolean }>;
  /** Android's notification settings for Jarvis. Newer APKs only. */
  openNotificationSettings?(): Promise<void>;
  /** The conversation on screen, which then does not notify; null when none. */
  setActiveConversation(options: { token: string | null }): Promise<void>;
  /** The names people know apps by, keyed by package name. */
  appLabels(options: { packages: string[] }): Promise<{ labels: Record<string, string> }>;
  /**
   * Ends an app's UnifiedPush registration made on this phone (the app is
   * told, the gateway forgets it). `removed` is 0 when none was made here.
   */
  removeApp(options: { app: string; token?: string }): Promise<{ removed: number }>;
  /** Ring the phone on the alarm stream (STREAM_ALARM + vibration) until stopped. */
  ringAlarm(options?: { title?: string; body?: string; id?: string; occurrence?: string; name?: string }): Promise<{ ringing: boolean; own?: boolean }>;
  /** Stop an active phone alarm ring. Pass id to stop a specific local timer ring. */
  stopAlarm(options?: { id?: string; occurrence?: string | null }): Promise<{ ringing: boolean }>;
  /** A notification was tapped; `path` is the page to open. */
  addListener(event: 'open', cb: (data: { path: string }) => void): Promise<PluginListenerHandle>;
  /**
   * The page a tap asked for before this WebView was listening, taken once.
   * A cold start (or a reload) opens the app before the bundle has attached
   * its listener, so the page asks on mount instead of missing the tap.
   * Absent from older APKs.
   */
  takePendingOpen?(): Promise<{ path?: string }>;
  /** A timer's ring ended on the lock screen, in its notification or on another device. */
  addListener(event: 'ringEnded', cb: (data: { timerId: string; occurrence: string }) => void): Promise<PluginListenerHandle>;
  /** A nudge arrived while Jarvis is on screen (APKs from 686). */
  addListener(event: 'nudge', cb: (data: { title: string; body: string; path: string; kind?: string }) => void): Promise<PluginListenerHandle>;
}

const ChatNotify = registerPlugin<ChatNotifyPluginInterface>('ChatNotify');

export default ChatNotify;
