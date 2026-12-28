import { useEffect } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Capacitor } from '@capacitor/core';
import { getAppFlavor } from './appUpdater';
import DeviceInfo from '../plugins/deviceInfo';

export type CompanionFlavor = 'beloved' | 'family' | 'bible';

/** Map an in-app route to its standalone companion APK flavor, if any. */
export function companionFlavorForPath(pathname: string): CompanionFlavor | null {
  if (pathname === '/beloved' || pathname.startsWith('/beloved/')) return 'beloved';
  if (pathname === '/family' || pathname.startsWith('/family/')) return 'family';
  if (pathname === '/bible' || pathname.startsWith('/bible/')) return 'bible';
  return null;
}

/**
 * When running the main ("full") native Android app, open the installed
 * companion split APK instead of rendering that section inside the main app.
 * Returns true only if the companion APK was actually launched.
 */
export async function tryLaunchCompanionApp(pathname: string, search = ''): Promise<boolean> {
  if (!Capacitor.isNativePlatform()) return false;
  const targetFlavor = companionFlavorForPath(pathname);
  if (!targetFlavor) return false;
  try {
    const currentFlavor = await getAppFlavor();
    if (currentFlavor !== 'full') return false;
    const route = search ? `${pathname}${search}` : pathname;
    const result = await DeviceInfo.launchCompanionApp({ flavor: targetFlavor, route });
    return Boolean(result?.launched);
  } catch {
    return false;
  }
}

/**
 * Route watcher that hands off /beloved, /family, and /bible navigation to an installed
 * companion APK when running inside the main ("full") Android app.
 */
export function CompanionAppRedirect() {
  const location = useLocation();
  const navigate = useNavigate();

  useEffect(() => {
    let cancelled = false;
    const flavor = companionFlavorForPath(location.pathname);
    if (!flavor) return;

    void tryLaunchCompanionApp(location.pathname, location.search).then((launched) => {
      if (cancelled || !launched) return;
      if (window.history.length > 1) {
        navigate(-1);
      } else {
        navigate('/', { replace: true });
      }
    });

    return () => {
      cancelled = true;
    };
  }, [location.pathname, location.search, navigate]);

  return null;
}
