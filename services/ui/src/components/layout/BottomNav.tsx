import { useEffect, useRef, useState } from 'react';
import { NavLink, useLocation } from 'react-router-dom';
import { X } from 'lucide-react';
import { useHaptics } from '../../hooks/useHaptics';
import { useAuth } from '../../context/AuthContext';
import { cn } from '../../lib/utils';
import { mayUsePrivateChat } from '../chat/privateChatModel';
import { navPagesFor, navSectionsFor, type NavPage } from './navItems';
import { useIntegrations } from '../../hooks/useIntegrations';
import { usePublishBottomBarHeight } from '../../lib/bottomBar';
import { readMobileNavPaths, subscribeMobileNav } from '../../lib/mobileNav';
import { useDialogFocus } from '../../lib/focusTrap';

/** `/` only matches the dashboard; other paths also match their child routes. */
function pathMatches(pathname: string, path: string): boolean {
  if (path === '/') return pathname === '/';
  return pathname === path || pathname.startsWith(`${path}/`);
}

const BottomNav = () => {
  const { trigger } = useHaptics();
  const { user } = useAuth();
  const location = useLocation();
  const [moreOpen, setMoreOpen] = useState(false);
  const moreSheetRef = useDialogFocus<HTMLDivElement>(moreOpen, () => setMoreOpen(false));
  const [pinnedPaths, setPinnedPaths] = useState(() => readMobileNavPaths(user?.is_admin ?? false));
  const navRef = useRef<HTMLElement>(null);
  usePublishBottomBarHeight(navRef);

  const isAdmin = user?.is_admin ?? false;
  const isCouple = mayUsePrivateChat(user);

  // The user's saved order for this device, filtered against the pages this
  // role may open. Every other page goes in "More", so nothing reachable on
  // desktop is missing on a phone (Admin included: the control panel is where
  // user management lives).
  useEffect(() => {
    const sync = () => setPinnedPaths(readMobileNavPaths(isAdmin));
    // Re-read on mount and whenever the account/role changes, then follow
    // same-tab edits and other tabs' storage events.
    sync();
    return subscribeMobileNav(sync);
  }, [isAdmin]);

  // A pinned page whose home integration is off is not shown, but stays saved:
  // it comes back when the hub does.
  const { hubs } = useIntegrations();
  const pages = navPagesFor(isAdmin, hubs, { isCouple, accountScope: user?.account_scope, allowedApps: user?.allowed_apps ?? [] });
  const pageByPath = new Map(pages.map((page) => [page.path, page]));
  const pinnedItems = pinnedPaths.flatMap((path): NavPage[] => {
    const page = pageByPath.get(path);
    return page ? [page] : [];
  });
  const pinnedSet = new Set(pinnedItems.map((page) => page.path));
  const moreItems = pages.filter((item) => !pinnedSet.has(item.path));
  // The More sheet lists the unpinned pages under the same headings as the
  // sidebar, so the home controls are found together on a phone too.
  const moreSections = navSectionsFor(isAdmin, moreItems);

  const moreActive = moreItems.some((item) => pathMatches(location.pathname, item.path));

  useEffect(() => {
    if (!moreOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMoreOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [moreOpen]);

  const handleTap = () => {
    trigger('light');
  };

  return (
    <>
      {moreOpen && (
        <div className="fixed inset-0 z-[60] flex items-end" data-testid="more-sheet">
          <button
            type="button"
            aria-label="Close menu"
            className="absolute inset-0 bg-black/60 backdrop-blur-sm"
            onClick={() => {
              trigger('light');
              setMoreOpen(false);
            }}
          />
          <div
            ref={moreSheetRef}
            tabIndex={-1}
            role="dialog"
            aria-modal="true"
            aria-label="More pages"
            className="relative w-full max-w-2xl mx-auto app-bar backdrop-blur-2xl border-t rounded-t-2xl p-3 pb-[max(0.75rem,var(--safe-bottom))] shadow-[0_-8px_30px_rgba(0,0,0,0.2)] outline-none"
          >
            <div className="flex items-center justify-between px-2 pb-2">
              <span className="text-xs font-semibold text-slate-500 uppercase tracking-wider">More</span>
              <button
                type="button"
                aria-label="Close menu"
                className="flex min-h-11 min-w-11 items-center justify-center rounded-xl -mr-2 -my-1 text-slate-400 hover:text-slate-200 hover:bg-white/5 transition-colors"
                onClick={() => {
                  trigger('light');
                  setMoreOpen(false);
                }}
              >
                <X size={18} />
              </button>
            </div>
            <div className="max-h-[70dvh] overflow-y-auto overscroll-contain space-y-3 pb-1">
              {moreSections.map((section) => (
                <section key={section.key} aria-label={section.label} data-testid={`more-section-${section.key}`}>
                  <h2 className="px-2 pb-1.5 text-xs font-black uppercase tracking-widest text-slate-500">{section.label}</h2>
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                    {section.pages.map((item) => (
                      <NavLink
                        key={item.path}
                        to={item.path}
                        end={item.path === '/'}
                        onClick={() => {
                          handleTap();
                          setMoreOpen(false);
                        }}
                        className={({ isActive }) =>
                          cn(
                            'flex items-center gap-3 min-h-11 px-3 py-2.5 rounded-xl border transition-colors',
                            isActive || pathMatches(location.pathname, item.path)
                              ? 'bg-purple-500/15 border-purple-500/40 text-purple-300'
                              : 'bg-white/5 border-white/10 text-slate-300 hover:bg-white/10'
                          )
                        }
                      >
                        <item.icon size={18} className="shrink-0" />
                        <span className="min-w-0 text-sm font-medium leading-tight break-words">{item.label}</span>
                      </NavLink>
                    ))}
                  </div>
                </section>
              ))}
            </div>
          </div>
        </div>
      )}
      <nav
        ref={navRef}
        className="fixed bottom-0 left-0 right-0 z-50 border-t border-white/10 bg-slate-950 shadow-[0_-8px_30px_rgba(0,0,0,0.2)]"
        style={{ paddingBottom: 'var(--safe-bottom)' }}
      >
        <div className="flex min-h-16 items-center justify-around w-full max-w-xl mx-auto px-1 py-1">
          {pinnedItems.map((item) => (
            <NavLink
              key={item.path}
              to={item.path}
              end={item.path === '/'}
              onClick={handleTap}
              className={({ isActive }) =>
                cn(
                  'flex flex-col items-center justify-center gap-1 min-h-11 py-1.5 px-0.5 flex-1 min-w-0 transition-colors',
                  isActive
                    ? 'text-purple-400 font-bold'
                    : 'text-slate-400 hover:text-slate-200'
                )
              }
            >
              <item.icon size={19} className="shrink-0" />
              <span className="w-full whitespace-normal break-words [overflow-wrap:anywhere] text-center text-xs font-medium leading-tight tracking-tight">
                {item.mobileLabel ?? item.label}
              </span>
            </NavLink>
          ))}
          <button
            type="button"
            onClick={() => {
              trigger('light');
              setMoreOpen((v) => !v);
            }}
            aria-expanded={moreOpen}
            aria-label="More pages"
            className={cn(
              'flex flex-col items-center justify-center gap-1 min-h-11 py-1.5 px-0.5 flex-1 min-w-0 transition-colors',
              moreOpen || moreActive
                ? 'text-purple-400 font-bold'
                : 'text-slate-400 hover:text-slate-200'
            )}
          >
            <span className="relative">
              <span className="block w-[19px] h-[19px] relative">
                <span className="absolute top-1/2 left-0 -translate-y-1/2 w-[4px] h-[4px] rounded-full bg-current" />
                <span className="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 w-[4px] h-[4px] rounded-full bg-current" />
                <span className="absolute top-1/2 right-0 -translate-y-1/2 w-[4px] h-[4px] rounded-full bg-current" />
              </span>
            </span>
            <span className="w-full whitespace-normal break-words [overflow-wrap:anywhere] text-center text-xs font-medium leading-tight tracking-tight">
              More
            </span>
          </button>
        </div>
      </nav>
    </>
  );
};

export default BottomNav;
