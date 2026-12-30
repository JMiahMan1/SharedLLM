import { Capacitor, registerPlugin } from '@capacitor/core';
import { TEST_HOOKS } from '../lib/testHooks';

/** An attachment shared from another app. */
export interface ShareTargetAttachment {
  /** File name. */
  name: string;
  /** MIME type. */
  mimeType: string;
  /** Size in bytes. */
  size: number;
  /** Content URI in the app's cache directory. */
  uri: string;
}

/** A share handed in by another app (ACTION_SEND). */
export interface ShareTargetPayload {
  /** The shared text (for text shares or caption for attachments). Already capped on the native side. Never a link to open. */
  text?: string;
  /** Shared attachments (images, videos, files). Never empty for attachment shares. */
  attachments?: ShareTargetAttachment[];
}

/**
 * Text or attachments shared into Jarvis from another app (Android).
 *
 * The native side (ShareTargetPlugin.java) accepts ACTION_SEND text/plain, image/*, video/*, and files.
 * It copies content URIs to app-private cache and returns attachment metadata.
 * It works when the app was closed (takePending on mount) and when it was already open
 * (shareReceived event): singleTask delivers the new intent to the running activity.
 */
export interface ShareTargetPluginInterface {
  /** The share that arrived before the page was listening; empty when there is none. */
  takePending(): Promise<ShareTargetPayload>;
  /** Drop a pending share the person cancelled. */
  clear(): Promise<void>;
  addListener(
    event: 'shareReceived',
    listener: (payload: ShareTargetPayload) => void,
  ): Promise<{ remove: () => Promise<void> }>;
}

const registered = registerPlugin<ShareTargetPluginInterface>('ShareTarget');

declare global {
  interface Window {
    /** Hermetic browser tests only (see lib/testHooks.ts): stands in for the Android plugin. */
    __jarvisShareTargetMock?: ShareTargetPluginInterface;
  }
}

/** The plugin, or null where there is none (the web build, iOS). */
export function shareTargetPlugin(): ShareTargetPluginInterface | null {
  if (TEST_HOOKS && typeof window !== 'undefined' && window.__jarvisShareTargetMock) {
    return window.__jarvisShareTargetMock;
  }
  return Capacitor.isNativePlatform() && Capacitor.getPlatform() === 'android' ? registered : null;
}

/** Read a pending share once (the cold-start case). */
export async function takePendingShare(plugin = shareTargetPlugin()): Promise<string | ShareTargetPayload | null> {
  if (!plugin) return null;
  try {
    const res = await plugin.takePending();
    if (res?.attachments && res.attachments.length > 0) {
      return res;
    }
    const text = typeof res?.text === 'string' ? res.text : '';
    return text || null;
  } catch {
    // An APK without the plugin answers "not implemented".
    return null;
  }
}

export default registered;