import { Capacitor, registerPlugin } from '@capacitor/core';

/**
 * The per-app launcher icons (AppIconsPlugin.java, "JarvisAppIcons").
 *
 * Each major app is its own entry in the Android app drawer. Android's
 * PackageManager state is the truth for whether one is shown, so the panel
 * reads it with list() and writes it back with setEnabled(); nothing else is
 * persisted. pin() asks the launcher to put that section's icon on the home
 * screen.
 */
export interface AppIconSection {
  id: string;
  label: string;
  enabled: boolean;
}

interface AppIconsPlugin {
  list(): Promise<{ sections: AppIconSection[] }>;
  setEnabled(options: { id: string; enabled: boolean }): Promise<{ enabled: boolean }>;
  pin(options: { id: string }): Promise<{ requested: boolean }>;
}

let plugin: AppIconsPlugin | null = null;

/** The drawer icons only exist in the Android app. */
export function appIconsSupported(): boolean {
  return Capacitor.getPlatform() === 'android';
}

function nativePlugin(): AppIconsPlugin | null {
  if (!appIconsSupported()) return null;
  plugin ??= registerPlugin<AppIconsPlugin>('JarvisAppIcons');
  return plugin;
}

/** Every section and whether its icon is in the drawer now. */
export async function listAppIcons(): Promise<AppIconSection[]> {
  const native = nativePlugin();
  if (!native) return [];
  const { sections } = await native.list();
  return sections ?? [];
}

/** Show or hide one section's icon in the app drawer. */
export async function setAppIconEnabled(id: string, enabled: boolean): Promise<void> {
  await nativePlugin()?.setEnabled({ id, enabled });
}

/**
 * Ask the launcher to add this section's icon to the home screen. False when
 * the launcher does not offer pinning (the icon can still be dragged there).
 */
export async function pinAppIcon(id: string): Promise<boolean> {
  const native = nativePlugin();
  if (!native) return false;
  const { requested } = await native.pin({ id });
  return requested;
}
