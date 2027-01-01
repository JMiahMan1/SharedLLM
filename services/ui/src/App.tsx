import { lazy, Suspense, useState, useEffect } from 'react';
import { rememberRoute } from './lib/routeMemory';
import { BrowserRouter as Router, Routes, Route, Navigate, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Capacitor } from '@capacitor/core';
import { AuthProvider, useAuth } from './context/AuthContext';
import { CallProvider } from './context/CallContext';
import DropInReturn from './components/family/DropInReturn';
import { LocationProvider } from './context/LocationContext';
import { MediaPlayerProvider } from './context/MediaPlayerContext';
import MediaOverlays from './features/media/components/MediaOverlays';
import NativeBridge from './components/NativeBridge';
import VoiceAssistantHost from './components/voice/VoiceAssistantHost';
import NearbySync from './components/NearbySync';
import Sidebar from './components/layout/Sidebar';
import Header from './components/layout/Header';
import MobileShell from './components/layout/MobileShell';
import DeployBanner from './components/layout/DeployBanner';
import OfflineModeBanner from './components/layout/OfflineModeBanner';
import LocalAIBanner from './components/layout/LocalAIBanner';
import ActivityBeacon from './components/layout/ActivityBeacon';
import PhoneUsageSync from './components/layout/PhoneUsageSync';
import AppInventorySync from './components/layout/AppInventorySync';
import GuardWatch from './components/layout/GuardWatch';
import PageErrorBoundary from './components/layout/PageErrorBoundary';
import DeepLinkFocus from './components/layout/DeepLinkFocus';
import ShareTargetHandler from './components/chat/ShareTargetHandler';
import AccessRefused from './components/layout/AccessRefused';
import MediaSessionSync from './components/layout/MediaSessionSync';
import CommsSync from './components/layout/CommsSync';
import AdminElevation from './components/auth/AdminElevation';
import LockedShell from './components/layout/LockedShell';
import { useLockedMode } from './lib/lockedMode';
import { externalPathAllowed } from './components/layout/navItems';
// Every page is loaded on demand. The whole app used to be a single chunk, so a
// phone downloaded all of it - the workspace IDE, the charts, the Bible reader -
// before it could show the first screen.
const Dashboard = lazy(() => import('./pages/Dashboard'));
const Admin = lazy(() => import('./pages/Admin'));
const AdminAudiobookshelf = lazy(() => import('./pages/AdminAudiobookshelf'));
const Curator = lazy(() => import('./pages/Curator'));
const Identity = lazy(() => import('./pages/Identity'));
const Notes = lazy(() => import('./pages/Notes'));
const Recipes = lazy(() => import('./pages/Recipes'));
const Changelog = lazy(() => import('./pages/Changelog'));
const Profile = lazy(() => import('./pages/Profile'));
const Family = lazy(() => import('./pages/Family'));
const FamilyGuests = lazy(() => import('./pages/FamilyGuests'));
const Beloved = lazy(() => import('./pages/Beloved'));
const Alarms = lazy(() => import('./pages/Alarms'));
const Calendar = lazy(() => import('./pages/Calendar'));
const Mail = lazy(() => import('./pages/Mail'));
const Weather = lazy(() => import('./pages/Weather'));
const JarvisLab = lazy(() => import('./pages/JarvisLab'));
const JarvisLabAdmin = lazy(() =>
  import('./pages/JarvisLab').then((m) => ({ default: m.JarvisLabAdmin })),
);
const KnowledgeHub = lazy(() => import('./pages/KnowledgeHub'));
const Workspaces = lazy(() => import('./pages/Workspaces'));
const WorkspaceReview = lazy(() => import('./pages/WorkspaceReview'));
const Artifacts = lazy(() => import('./pages/Artifacts'));
const Docs = lazy(() => import('./pages/Docs'));
const Login = lazy(() => import('./pages/Login'));
const OAuthAuthorize = lazy(() => import('./pages/OAuthAuthorize'));
const Media = lazy(() => import('./pages/Media'));
const Remote = lazy(() => import('./pages/Remote'));
const Cameras = lazy(() => import('./pages/Cameras'));
const Rooms = lazy(() => import('./pages/Rooms'));
const RoomDetection = lazy(() => import('./pages/RoomDetection'));
const Energy = lazy(() => import('./pages/Energy'));
const HistoryPage = lazy(() => import('./pages/History'));
const Lists = lazy(() => import('./pages/Lists'));
const Climate = lazy(() => import('./pages/Climate'));
const Automations = lazy(() => import('./pages/Automations'));
const Schedules = lazy(() => import('./pages/Schedules'));
const Settings = lazy(() => import('./pages/Settings'));
const Wander = lazy(() => import('./pages/Wander'));
const Health = lazy(() => import('./pages/Health'));
const HealthMetricDetail = lazy(() => import('./components/health/HealthMetricDetail'));
const CycleDetail = lazy(() => import('./components/health/CycleDetail'));
const Garden = lazy(() => import('./pages/Garden'));
const PlantDetail = lazy(() => import('./pages/Garden').then((m) => ({ default: m.PlantDetail })));
const Guardian = lazy(() => import('./pages/Guardian'));
const ParentAlerts = lazy(() => import('./pages/ParentAlerts'));
const Devices = lazy(() => import('./pages/Devices'));
const DisplayKiosk = lazy(() => import('./pages/DisplayKiosk'));
const FamilyMember = lazy(() => import('./pages/FamilyMember'));
const NotFound = lazy(() => import('./pages/NotFound'));
const Bible = lazy(() => import('./pages/Bible'));
const Memories = lazy(() => import('./pages/Memories'));
const KaraokeTVStage = lazy(() => import('./features/media/components/KaraokeTVStage'));

import { initAppUpdater } from './lib/appUpdater';
import { CompanionAppRedirect } from './lib/companionApp';
import { startKeyboardMedia } from './plugins/keyboardMedia';
import { useSiteTheme } from './themes/siteTheme';

import { Toaster } from 'react-hot-toast';
import { Loader2 } from 'lucide-react';
import HubRequired from './components/layout/HubRequired';

const queryClient = new QueryClient();

const RouteFallback = () => (
  <div className="flex min-h-[50vh] items-center justify-center" role="status">
    <Loader2 className="animate-spin text-slate-500" size={22} aria-hidden />
    <span className="sr-only">Loading this page...</span>
  </div>
);

/** Keep the last meaningful route so a remounted shell can return to it. */
const RouteMemory = () => {
  const location = useLocation();
  useEffect(() => {
    rememberRoute(location.pathname, location.search, location.hash);
  }, [location.pathname, location.search, location.hash]);
  return null;
};

const ProtectedRoute = ({ children, requireAdmin = false, isMobile = false }: { children: React.ReactNode, requireAdmin?: boolean, isMobile?: boolean }) => {
  const { token, user, isLoading, initError } = useAuth();
  const location = useLocation();
  // Opened from the screen-time lock: only the sections a parent left open.
  const locked = useLockedMode();
  
  if (isLoading) return (
    <div className="h-dvh w-screen flex items-center justify-center bg-slate-950">
      <div className="flex flex-col items-center gap-4">
        <div className="animate-pulse text-indigo-500 font-bold text-xl">Initializing Jarvis OS...</div>
        <div className="w-48 h-1 bg-slate-800 rounded-full overflow-hidden">
          <div className="h-full bg-indigo-500 animate-[loading_1.5s_ease-in-out_infinite]" style={{width: '30%'}}></div>
        </div>
      </div>
    </div>
  );
  
  // Where they were going, so signing in returns there rather than to the
  // dashboard: a tapped notification on a cold start would otherwise be lost.
  if (initError || !token) return <Navigate to="/login" replace state={{ from: `${location.pathname}${location.search}${location.hash}` }} />;
  
  if (locked.active) return <LockedShell sections={locked.sections}><PageErrorBoundary>{children}</PageErrorBoundary></LockedShell>;

  // External (outside-family) accounts may only open their allowed app surfaces.
  if (user?.account_scope === 'external') {
    const allowedApps = Array.isArray(user.allowed_apps) ? user.allowed_apps : [];
    if (!externalPathAllowed(location.pathname, allowedApps)) {
      const landing = allowedApps.includes('games') ? '/family?tab=games' : '/login';
      return <Navigate to={landing} replace />;
    }
  }

  // A page for admins says so (a notice, a bookmark or a typed address can lead
  // here); nothing of the page itself is loaded.
  // Every page is caught by its own boundary, so a screen that throws while
  // drawing costs that screen only: the shell, navigation and other pages stay.
  const page = <PageErrorBoundary>{requireAdmin && !user?.is_admin ? <AccessRefused /> : children}</PageErrorBoundary>;

  if (isMobile) {
    return <MobileShell>{page}</MobileShell>;
  }
  
  return (
    <div className="app-shell flex h-dvh overflow-hidden">
      <Sidebar />
      <div className="flex-1 min-w-0 flex flex-col overflow-hidden relative">
        <Header />
        <OfflineModeBanner />
        <DeployBanner />
        <LocalAIBanner />
        <main className="flex-1 overflow-y-auto overflow-x-hidden p-4 md:p-8 scroll-smooth">
          {page}
        </main>
      </div>
    </div>
  );
};

function App() {
  const [isMobile, setIsMobile] = useState(() => {
    if (Capacitor.isNativePlatform()) return true;
    if (typeof window !== 'undefined') {
      return window.innerWidth < 768 || /Android|iPhone|iPad|iPod/i.test(navigator.userAgent);
    }
    return false;
  });

  useEffect(() => {
    const handleResize = () => {
      setIsMobile(
        Capacitor.isNativePlatform() ||
        window.innerWidth < 768 ||
        /Android|iPhone|iPad|iPod/i.test(navigator.userAgent)
      );
    };
    window.addEventListener('resize', handleResize);
    void initAppUpdater();
    // GIFs and stickers from the phone's keyboard go into the focused chat box.
    void startKeyboardMedia();
    return () => window.removeEventListener('resize', handleResize);
  }, []);

  useSiteTheme();

  return (
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <CallProvider>
        <LocationProvider>
        <Toaster
          position="top-right"
          // Clear of the status bar and the nav buttons: Android draws the app edge to
          // edge, and a toast at the default 16px sat under the clock.
          containerStyle={{
            top: 'calc(var(--safe-top) + 12px)',
            bottom: 'calc(var(--safe-bottom) + 12px)',
            left: 'calc(var(--safe-left) + 12px)',
            right: 'calc(var(--safe-right) + 12px)',
          }}
          toastOptions={{
          // The theme's menu surface and text, so a toast reads on light themes too.
          style: {
            background: 'var(--site-menu-a)',
            color: 'var(--site-text)',
            backdropFilter: 'blur(8px)',
            border: '1px solid var(--color-border-mid)',
            pointerEvents: 'none',
          }
        }} />
        <MediaPlayerProvider>
        <Router>
          <NativeBridge />
          <VoiceAssistantHost />
          <NearbySync />
          <ActivityBeacon />
          <PhoneUsageSync />
          <AppInventorySync />
          <GuardWatch />
          <DeepLinkFocus />
          <ShareTargetHandler />
          <CompanionAppRedirect />
<MediaSessionSync />
<CommsSync />
          <DropInReturn />
          <RouteMemory />
          <Suspense fallback={<RouteFallback />}>
          <Routes>
            <Route path="/login" element={<Login />} />
            {/* The unified login's entry point (docs/UNIFIED_LOGIN.md): where
                HomeHub and other OAuth2 clients send the browser to sign in.
                Public - the page itself sends an unsigned-in browser to
                /login carrying the whole request in `next`. */}
            <Route path="/oauth/authorize" element={<OAuthAuthorize />} />
            <Route path="/" element={<ProtectedRoute isMobile={isMobile}><Dashboard /></ProtectedRoute>} />
            
            {/* Admin-only routes */}
            <Route path="/admin/audiobookshelf" element={<ProtectedRoute requireAdmin={true} isMobile={isMobile}><AdminElevation><AdminAudiobookshelf /></AdminElevation></ProtectedRoute>} />
            <Route path="/admin/*" element={<ProtectedRoute requireAdmin={true} isMobile={isMobile}><AdminElevation><Admin /></AdminElevation></ProtectedRoute>} />

            <Route path="/curator" element={<ProtectedRoute requireAdmin={true} isMobile={isMobile}><AdminElevation><Curator /></AdminElevation></ProtectedRoute>} />

            {/* Service routes */}
            <Route path="/identity" element={<ProtectedRoute isMobile={isMobile}><Identity /></ProtectedRoute>} />
            {/* The timers and announcements panel moved into the Family page
                (Announce tab); the old URL keeps working. */}
            <Route path="/communication" element={<Navigate to="/family" replace />} />
            {/* The health hub lives at /fitness; /health is what the older
                screen-time pushes and the lock screen used to link to, and it
                had no route at all, so those taps landed on a blank page. */}
            <Route path="/health" element={<Navigate to="/fitness" replace />} />
            <Route path="/notes" element={<ProtectedRoute isMobile={isMobile}><Notes /></ProtectedRoute>} />
            <Route path="/changelog" element={<ProtectedRoute isMobile={isMobile}><Changelog /></ProtectedRoute>} />
            <Route path="/recipes" element={<ProtectedRoute isMobile={isMobile}><Recipes /></ProtectedRoute>} />
            <Route path="/family/guests" element={<ProtectedRoute isMobile={isMobile}><FamilyGuests /></ProtectedRoute>} />
            <Route path="/family" element={<ProtectedRoute isMobile={isMobile}><Family /></ProtectedRoute>} />
            <Route path="/beloved" element={<ProtectedRoute isMobile={isMobile}><Beloved /></ProtectedRoute>} />
            <Route path="/alarms" element={<ProtectedRoute isMobile={isMobile}><Alarms /></ProtectedRoute>} />
            <Route path="/calendar" element={<ProtectedRoute isMobile={isMobile}><Calendar /></ProtectedRoute>} />
            <Route path="/mail" element={<ProtectedRoute isMobile={isMobile}><Mail /></ProtectedRoute>} />
            <Route path="/weather" element={<ProtectedRoute isMobile={isMobile}><Weather /></ProtectedRoute>} />
            <Route path="/media/*" element={<ProtectedRoute isMobile={isMobile}><Media /></ProtectedRoute>} />
            <Route path="/wander" element={<ProtectedRoute isMobile={isMobile}><Wander /></ProtectedRoute>} />
            <Route path="/fitness" element={<ProtectedRoute isMobile={isMobile}><Health /></ProtectedRoute>} />
            <Route path="/fitness/detail/:metric" element={<ProtectedRoute isMobile={isMobile}><HealthMetricDetail /></ProtectedRoute>} />
            <Route path="/fitness/:metric" element={<ProtectedRoute isMobile={isMobile}><HealthMetricDetail /></ProtectedRoute>} />
            {/* The cycle log has its own page because it now carries a full
                month calendar; `/fitness/cycle` keeps working for old links. */}
            <Route path="/cycle" element={<ProtectedRoute isMobile={isMobile}><CycleDetail /></ProtectedRoute>} />
            <Route path="/garden" element={<ProtectedRoute isMobile={isMobile}><Garden /></ProtectedRoute>} />
            <Route path="/garden/plants/:id" element={<ProtectedRoute isMobile={isMobile}><PlantDetail /></ProtectedRoute>} />
            <Route path="/profile/:username?" element={<ProtectedRoute isMobile={isMobile}><Profile /></ProtectedRoute>} />
            <Route path="/family/member/:username?" element={<ProtectedRoute isMobile={isMobile}><FamilyMember /></ProtectedRoute>} />
            {/* The family guardian hub; `/guardian?child=...` (older notices) still
                opens that child's family member page. */}
            <Route path="/guardian" element={<ProtectedRoute isMobile={isMobile}><Guardian /></ProtectedRoute>} />
            {/* Parent-only alerts surface: SOS, screen-time requests, etc. */}
            <Route path="/parent/alerts" element={<ProtectedRoute isMobile={isMobile}><ParentAlerts /></ProtectedRoute>} />
            <Route path="/devices" element={<ProtectedRoute isMobile={isMobile}><Devices /></ProtectedRoute>} />
            {/* Echo Show kiosk (`kiosk-satellite`) in the browser; hassmic keeps wake word/audio. */}
            <Route path="/display" element={<ProtectedRoute isMobile={isMobile}><DisplayKiosk /></ProtectedRoute>} />
            <Route path="/bible" element={<ProtectedRoute isMobile={isMobile}><Bible /></ProtectedRoute>} />
            <Route path="/memories" element={<ProtectedRoute isMobile={isMobile}><Memories /></ProtectedRoute>} />
            {/* TV stage pages (public, for casting to household screens) */}
            <Route path="/tv/karaoke" element={<KaraokeTVStage />} />
            {/* Historic alias for the same page. Redirecting rather than
                mounting a second copy keeps one URL per page, so the query
                cache and "you are here" state can't diverge between them. */}
            <Route path="/family-circle" element={<Navigate to="/wander" replace />} />
            <Route path="/remote" element={<ProtectedRoute isMobile={isMobile}><HubRequired requires="hub" page="Remote"><Remote /></HubRequired></ProtectedRoute>} />
            <Route path="/cameras" element={<ProtectedRoute isMobile={isMobile}><HubRequired requires="homehub" page="Cameras"><Cameras /></HubRequired></ProtectedRoute>} />
            <Route path="/rooms" element={<ProtectedRoute isMobile={isMobile}><HubRequired requires="homehub" page="Rooms"><Rooms /></HubRequired></ProtectedRoute>} />
            <Route path="/room-detection" element={<ProtectedRoute isMobile={isMobile}><HubRequired requires="homehub" page="Room detection"><RoomDetection /></HubRequired></ProtectedRoute>} />
            <Route path="/energy" element={<ProtectedRoute isMobile={isMobile}><HubRequired requires="homehub" page="Energy"><Energy /></HubRequired></ProtectedRoute>} />
            <Route path="/history" element={<ProtectedRoute isMobile={isMobile}><HubRequired requires="hub" page="History"><HistoryPage /></HubRequired></ProtectedRoute>} />
            <Route path="/lists" element={<ProtectedRoute isMobile={isMobile}><HubRequired requires="hub" page="Lists"><Lists /></HubRequired></ProtectedRoute>} />
            <Route path="/climate" element={<ProtectedRoute isMobile={isMobile}><HubRequired requires="homehub" page="Climate"><Climate /></HubRequired></ProtectedRoute>} />
            <Route path="/automations" element={<ProtectedRoute isMobile={isMobile}><HubRequired requires="homehub" page="Automations"><Automations /></HubRequired></ProtectedRoute>} />
            <Route path="/schedules" element={<ProtectedRoute isMobile={isMobile}><HubRequired requires="homehub" page="Schedules"><Schedules /></HubRequired></ProtectedRoute>} />
            <Route path="/settings" element={<ProtectedRoute isMobile={isMobile}><Settings /></ProtectedRoute>} />
            <Route path="/knowledge" element={<ProtectedRoute isMobile={isMobile}><KnowledgeHub /></ProtectedRoute>} />
            <Route path="/workspaces" element={<ProtectedRoute isMobile={isMobile}><Workspaces /></ProtectedRoute>} />
            <Route path="/workspaces/review/:jobId" element={<ProtectedRoute requireAdmin={true} isMobile={isMobile}><AdminElevation><WorkspaceReview /></AdminElevation></ProtectedRoute>} />
            <Route path="/artifacts" element={<ProtectedRoute isMobile={isMobile}><Artifacts /></ProtectedRoute>} />
            <Route path="/docs" element={<ProtectedRoute isMobile={isMobile}><Docs /></ProtectedRoute>} />

            {/* Jarvis Lab: user view (admin-only access) and admin view */}
            <Route path="/lab" element={<ProtectedRoute requireAdmin={true} isMobile={isMobile}><AdminElevation><JarvisLab /></AdminElevation></ProtectedRoute>} />
            <Route path="/lab/admin" element={<ProtectedRoute requireAdmin={true} isMobile={isMobile}><AdminElevation><JarvisLabAdmin /></AdminElevation></ProtectedRoute>} />

            {/* Anything else: an old bookmark, a typo, or a stale deep link.
                Without this the shell rendered with an empty page. */}
            <Route path="*" element={<NotFound />} />
          </Routes>
          </Suspense>
          <MediaOverlays />
        </Router>
        </MediaPlayerProvider>
      </LocationProvider>
      </CallProvider>
      </AuthProvider>
    </QueryClientProvider>
  );
}

export default App;
