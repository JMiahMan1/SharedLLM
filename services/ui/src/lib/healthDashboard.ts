/**
 * The dashboard's card registry and pure layout helpers.
 *
 * The server owns the stored layout (services/health/preferences.py). This
 * client copy exists so the grid can render before the first profile response
 * and so a test or harness can run without a server. Every helper returns a new
 * list, which keeps an optimistic save easy to roll back.
 */

import type { HealthCardSize, HealthDashboardCardKey, HealthDashboardItem } from '../types/api';

interface DashboardCard {
  key: HealthDashboardCardKey;
  label: string;
  /** Hidden on a fresh dashboard until the person chooses to show it. */
  hidden: boolean;
}

export const DASHBOARD_CARDS: DashboardCard[] = [
  { key: 'readiness', label: 'Readiness', hidden: false },
  { key: 'rings', label: 'Rings', hidden: false },
  { key: 'steps', label: 'Steps', hidden: false },
  { key: 'active_minutes', label: 'Active Minutes', hidden: false },
  { key: 'sleep', label: 'Sleep', hidden: false },
  { key: 'nutrition', label: 'Food', hidden: false },
  { key: 'water', label: 'Water', hidden: false },
  { key: 'fasting', label: 'Fasting', hidden: true },
  { key: 'cycle', label: 'Cycle', hidden: true },
  { key: 'screen_time', label: 'Screen Time', hidden: true },
  { key: 'family_challenge', label: 'Family Challenge', hidden: false },
  { key: 'shared_with_you', label: 'Shared with you', hidden: false },
  { key: 'digital_wellbeing', label: 'Screen use', hidden: false },
  { key: 'cheers', label: 'Cheers', hidden: true },
  { key: 'coach', label: 'Coach', hidden: true },
  { key: 'lessons', label: 'Micro Lesson', hidden: true },
  { key: 'weekly_digest', label: 'Weekly Digest', hidden: true },
  { key: 'jarvis_use', label: 'What you do in Jarvis', hidden: true },
  { key: 'streaks', label: 'Streaks', hidden: false },
];

export const DEFAULT_CARD_SIZE: HealthCardSize = 'medium';

export const DEFAULT_DASHBOARD: HealthDashboardItem[] = DASHBOARD_CARDS.map((card) => ({
  key: card.key,
  label: card.label,
  hidden: card.hidden,
  size: DEFAULT_CARD_SIZE,
}));

const BY_KEY = new Map(DASHBOARD_CARDS.map((card) => [card.key, card]));

const CARD_SIZES: HealthCardSize[] = ['small', 'medium', 'large'];

function isSize(value: unknown): value is HealthCardSize {
  return CARD_SIZES.includes(value as HealthCardSize);
}

/**
 * The person's layout with every known card present exactly once.
 *
 * Unknown or malformed entries are dropped and cards missing from the stored
 * layout are appended in catalog order with their default visibility, matching
 * the server's `resolve_dashboard`. A card added by a later release therefore
 * appears without disturbing an arrangement the person already made.
 */
export function resolveDashboard(
  stored: HealthDashboardItem[] | null | undefined,
): HealthDashboardItem[] {
  const out: HealthDashboardItem[] = [];
  const seen = new Set<HealthDashboardCardKey>();
  for (const entry of stored ?? []) {
    if (!entry || !BY_KEY.has(entry.key) || seen.has(entry.key)) continue;
    const card = BY_KEY.get(entry.key)!;
    out.push({
      key: entry.key,
      label: card.label,
      hidden: typeof entry.hidden === 'boolean' ? entry.hidden : card.hidden,
      size: isSize(entry.size) ? entry.size : DEFAULT_CARD_SIZE,
    });
    seen.add(entry.key);
  }
  for (const card of DASHBOARD_CARDS) {
    if (seen.has(card.key)) continue;
    out.push({ key: card.key, label: card.label, hidden: card.hidden, size: DEFAULT_CARD_SIZE });
  }
  return out;
}

/** Cards the person has not hidden. */
export function visibleCards(items: HealthDashboardItem[]): HealthDashboardItem[] {
  return items.filter((item) => !item.hidden);
}

/** Move one card to another card's position. */
export function moveCard(
  items: HealthDashboardItem[],
  fromKey: HealthDashboardCardKey,
  toKey: HealthDashboardCardKey,
): HealthDashboardItem[] {
  const from = items.findIndex((item) => item.key === fromKey);
  const to = items.findIndex((item) => item.key === toKey);
  if (from < 0 || to < 0 || from === to) return items;
  const next = [...items];
  const [moved] = next.splice(from, 1);
  next.splice(to, 0, moved);
  return next;
}

/**
 * Move a card one place among the *visible* cards.
 *
 * The swap happens at the cards' positions in the full layout, so a hidden card
 * sitting between two visible ones does not make an up tap look like a no-op.
 */
export function moveCardBy(
  items: HealthDashboardItem[],
  key: HealthDashboardCardKey,
  direction: -1 | 1,
  available: ReadonlySet<HealthDashboardCardKey>,
): HealthDashboardItem[] {
  const visible = items.filter((item) => !item.hidden && available.has(item.key));
  const at = visible.findIndex((item) => item.key === key);
  const target = visible[at + direction];
  if (at < 0 || !target) return items;
  return moveCard(items, key, target.key);
}

export function setHidden(
  items: HealthDashboardItem[],
  key: HealthDashboardCardKey,
  hidden: boolean,
): HealthDashboardItem[] {
  return items.map((item) => (item.key === key ? { ...item, hidden } : item));
}

export function setCardSize(
  items: HealthDashboardItem[],
  key: HealthDashboardCardKey,
  size: HealthCardSize,
): HealthDashboardItem[] {
  return items.map((item) => (item.key === key ? { ...item, size } : item));
}

/** The wire shape: labels are server-owned and not sent back. */
export function dashboardPayload(items: HealthDashboardItem[]): HealthDashboardItem[] {
  return items.map(({ key, hidden, size }) => ({ key, hidden, size }));
}

/**
 * Width of one card in the grid.
 *
 * Phone has one column and every card fills it; tablet portrait has one and
 * landscape has two, so medium is a normal cell and large takes the row;
 * desktop has four, so small is a quarter, medium a half and large the full
 * row. No size leaves a single stretched column on a wide screen.
 */
export function cardSpanClass(size: HealthCardSize): string {
  switch (size) {
    case 'small':
      return 'xl:col-span-1';
    case 'large':
      return 'lg:col-span-2 xl:col-span-4';
    default:
      return 'lg:col-span-1 xl:col-span-2';
  }
}
