import { getAppFlavor } from '../lib/appUpdater';

/**
 * Themes of Beloved when it is installed as its own app. There it has its own
 * light and dark theme and follows the phone, until someone picks another one
 * in that app. The choice stays in that app: it never changes the theme of
 * Jarvis OS, and the Jarvis OS theme never changes this one. Inside Jarvis OS
 * Beloved simply follows the Jarvis theme.
 */
export const BELOVED_PRESETS = { light: 'beloved-day', dark: 'beloved-night' } as const;

const LS_CHOICE = 'jarvis_beloved_app_theme';

let ownApp = false;

/** True once detectBelovedApp() has found that this is the Beloved app. */
export function isBelovedApp(): boolean {
  return ownApp;
}

export async function detectBelovedApp(): Promise<boolean> {
  ownApp = (await getAppFlavor()) === 'beloved';
  return ownApp;
}

function darkPhone(): boolean {
  return window.matchMedia('(prefers-color-scheme: dark)').matches;
}

/** The theme for the Beloved app: the one picked in it, else the phone's light or dark. */
export function belovedAppThemeId(): string {
  let chosen: string | null = null;
  try {
    chosen = localStorage.getItem(LS_CHOICE);
  } catch {
    // storage blocked: follow the phone
  }
  return chosen || (darkPhone() ? BELOVED_PRESETS.dark : BELOVED_PRESETS.light);
}

/** Keep a theme picked in the Beloved app; null follows the phone again. */
export function chooseBelovedAppTheme(id: string | null): void {
  try {
    if (id) localStorage.setItem(LS_CHOICE, id);
    else localStorage.removeItem(LS_CHOICE);
  } catch {
    // storage blocked: the choice lasts until the app closes
  }
}
