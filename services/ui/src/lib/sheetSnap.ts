// The snap heights of the map sheet (SnapSheet in components/ui/BottomSheet),
// kept out of the component file so pages can size things against the sheet.

/** The three resting heights: a glance, half the screen, and most of it. */
export type SheetSnap = 'peek' | 'half' | 'full';

export const SNAP_FRACTIONS: Record<SheetSnap, number> = { peek: 0.3, half: 0.55, full: 0.9 };
export const SNAP_ORDER: SheetSnap[] = ['peek', 'half', 'full'];

export function nextSnap(snap: SheetSnap): SheetSnap {
  return SNAP_ORDER[(SNAP_ORDER.indexOf(snap) + 1) % SNAP_ORDER.length];
}

/** How much of the screen the sheet is allowed to use, above the bottom bar. */
export function availableHeight(): number {
  if (typeof window === 'undefined') return 1;
  const bar = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--bottom-bar'));
  return Math.max(1, window.innerHeight - (Number.isFinite(bar) ? bar : 0));
}

/** The sheet's height in pixels at a snap, for a map that frames things above it. */
export function snapSheetHeightPx(snap: SheetSnap): number {
  return Math.round(SNAP_FRACTIONS[snap] * availableHeight());
}
