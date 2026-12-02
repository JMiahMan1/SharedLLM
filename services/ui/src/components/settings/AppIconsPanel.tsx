import { useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { Loader2, Plus, Smartphone } from 'lucide-react';
import {
  appIconsSupported,
  listAppIcons,
  pinAppIcon,
  setAppIconEnabled,
  type AppIconSection,
} from '../../lib/appIcons';
import Toggle from '../ui/Toggle';

/**
 * Settings > App icons (Android app only).
 *
 * Every major app can be its own icon in the Android app drawer and on the
 * home screen. The switches write Android's component state through
 * AppIconsPlugin, so the drawer is the truth; "Add to home screen" pins the
 * same icon. Rows are 44px tall for thumbs.
 */
export default function AppIconsPanel() {
  const [sections, setSections] = useState<AppIconSection[]>([]);
  const [loading, setLoading] = useState(appIconsSupported());
  const [error, setError] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    if (!appIconsSupported()) return;
    let alive = true;
    listAppIcons()
      .then((list) => {
        if (alive) setSections(list);
      })
      .catch(() => {
        if (alive) setError(true);
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, []);

  if (!appIconsSupported()) return null;

  const toggle = async (section: AppIconSection, enabled: boolean) => {
    setSections((list) => list.map((s) => (s.id === section.id ? { ...s, enabled } : s)));
    try {
      await setAppIconEnabled(section.id, enabled);
    } catch {
      setSections((list) => list.map((s) => (s.id === section.id ? { ...s, enabled: !enabled } : s)));
      toast.error(`Could not ${enabled ? 'show' : 'hide'} ${section.label}`);
    }
  };

  const add = async (section: AppIconSection) => {
    setBusy(section.id);
    try {
      const requested = await pinAppIcon(section.id);
      if (requested) {
        toast.success(`Follow the prompt to add ${section.label}`);
      } else {
        toast(`Your launcher does not offer adding icons. Drag ${section.label} from the app drawer instead.`);
      }
    } catch {
      toast.error(`Could not add ${section.label}`);
    } finally {
      setBusy(null);
    }
  };

  return (
    <section
      className="glass-panel rounded-2xl p-4 space-y-1"
      aria-labelledby="app-icons-heading"
      data-testid="app-icons-panel"
    >
      <div className="px-3 pt-1 mb-2">
        <h2
          id="app-icons-heading"
          className="text-sm font-semibold text-slate-400 uppercase tracking-wider flex items-center gap-2"
        >
          <Smartphone size={16} className="text-purple-300" />
          App icons
        </h2>
        <p className="text-xs text-slate-400 mt-1">
          Give a major app its own icon in the app drawer and on the home screen.
        </p>
      </div>

      {loading && (
        <p className="px-3 py-4 text-xs text-slate-400 flex items-center gap-2" role="status">
          <Loader2 size={14} className="animate-spin" /> Loading app icons...
        </p>
      )}
      {error && (
        <p className="px-3 py-4 text-xs text-amber-300" role="status">
          This version of the Jarvis app does not offer app icons yet.
        </p>
      )}

      {!loading && !error &&
        sections.map((section) => (
          <div
            key={section.id}
            className="p-3 min-h-[44px] rounded-xl bg-white/5 space-y-2"
            data-testid={`app-icon-row-${section.id}`}
          >
            <div className="flex items-center justify-between gap-3">
              <p className="text-white text-sm font-medium">{section.label}</p>
              <Toggle
                checked={section.enabled}
                onChange={(next) => void toggle(section, next)}
                ariaLabel={`Show ${section.label} in the app drawer`}
                testId={`app-icon-toggle-${section.id}`}
              />
            </div>
            <button
              type="button"
              onClick={() => void add(section)}
              disabled={busy === section.id}
              aria-label={`Add ${section.label} to home screen`}
              className="w-full min-h-[44px] flex items-center justify-center gap-1.5 rounded-xl bg-white/5 hover:bg-white/10 text-xs font-semibold text-purple-300 disabled:opacity-50"
            >
              {busy === section.id
                ? <Loader2 size={14} className="animate-spin" />
                : <Plus size={14} />}
              Add to home screen
            </button>
          </div>
        ))}

      {!loading && !error && (
        <p className="px-3 pt-2 text-xs text-slate-400" data-testid="app-icons-drawer-note">
          Home screen icons added here get their own notification dot on launchers that support
          it. App drawer entries share Jarvis&apos;s badge (an Android limit).
        </p>
      )}
    </section>
  );
}
