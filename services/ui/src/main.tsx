/* eslint-disable react-refresh/only-export-components */
import { StrictMode, Suspense, lazy, useEffect } from 'react';
import { createRoot } from 'react-dom/client';
import { Capacitor } from '@capacitor/core';
import type { PluginListenerHandle } from '@capacitor/core';
import { App as CapacitorApp } from '@capacitor/app';
import './index.css';
import './themes/theme-remap.css';
import App from './App.tsx';
import ErrorBoundary from './components/ErrorBoundary.tsx';
import { startBackgroundTask, finishBackgroundTask } from './lib/backgroundTask';
import { restoreBootRoute } from './lib/routeMemory';
import { applySiteTheme } from './themes/siteTheme';
import { themeRegistry } from './themes/registry';
import { handleRingEnded } from './lib/ringingAlarms';

const rootElement = document.getElementById('root');

if (!rootElement) {
  throw new Error('Failed to find the root element in index.html');
}

// A remounted app shell boots on the start path; put the remembered route
// back before the router reads the address.
restoreBootRoute();

function BackgroundTaskManager() {
  useEffect(() => {
    if (!Capacitor.isNativePlatform()) return;

    let bgTaskId: string | null = null;
    let disposed = false;
    const handles: PluginListenerHandle[] = [];

    const setupListeners = async () => {
      const stateHandle = await CapacitorApp.addListener('appStateChange', async ({ isActive }) => {
        if (!isActive) {
          bgTaskId = await startBackgroundTask();
        } else {
          if (bgTaskId) {
            await finishBackgroundTask();
            bgTaskId = null;
          }
        }
      });
      if (disposed) {
        void stateHandle.remove();
        return;
      }
      handles.push(stateHandle);

      const backHandle = await CapacitorApp.addListener('backButton', ({ canGoBack }) => {
        // Registering this listener turns Capacitor's own Back handling off, so
        // we have to do it ourselves. Going back only when there is no history
        // (the old condition) meant Back did nothing at all on the phone.
        if (canGoBack) {
          window.history.back();
        } else {
          void CapacitorApp.exitApp();
        }
      });
      if (disposed) {
        void backHandle.remove();
        return;
      }
      handles.push(backHandle);
    };

    void setupListeners();

    return () => {
      disposed = true;
      for (const handle of handles) void handle.remove();
    };
  }, []);

  return null;
}

// First paint: the boot script in index.html already put the cached theme on
// the root; re-apply it through the real registry synchronously so React's
// first frame is built on canonical vars. Only resolvable (built-in) themes:
// a custom pack that is not loaded yet keeps the boot script's vars, which
// already match, and must not be replaced by the aurora fallback.
const bootThemeId =
  document.documentElement.getAttribute('data-theme-id') ||
  localStorage.getItem('jarvis_site_theme_id');
if (bootThemeId && themeRegistry.getTheme(bootThemeId)) {
  applySiteTheme(bootThemeId);
}

// Listen for timer_ring_ended signals from the push service worker
if (typeof window !== 'undefined' && 'serviceWorker' in navigator) {
  navigator.serviceWorker.addEventListener('message', (event) => {
    const data = event.data;
    if (data && data.type === 'jarvis-timer-ring-ended' && data.timerId && data.occurrence) {
      handleRingEnded(data.timerId, data.occurrence);
    }
  });
}

// A guest of the family chat gets this one page instead of the app: nothing of the app
// (sign-in, voice, calls, usage) starts around it, also on a phone where somebody is signed in.
const Guest = lazy(() => import('./pages/Guest.tsx'));
const isGuestPage = window.location.pathname.replace(/\/+$/, '') === '/guest';

createRoot(rootElement).render(
  <StrictMode>
    <ErrorBoundary>
      {isGuestPage ? (
        <Suspense fallback={null}><Guest /></Suspense>
      ) : (
        <>
          <App />
          <BackgroundTaskManager />
        </>
      )}
    </ErrorBoundary>
  </StrictMode>,
);

/* eslint-enable react-refresh/only-export-components */
const splash = document.getElementById('splash');
if (splash) {
  requestAnimationFrame(() => {
    splash.classList.add('hidden');
    setTimeout(() => splash.remove(), 300);
  });
}
