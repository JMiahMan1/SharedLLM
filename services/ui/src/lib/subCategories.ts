/**
 * Sub-categories, breaker/circuit groups and nomadic connectivity profiles for areas and devices
 * (services/homehub/core.py + entries.py). The hub stores these as plain lists of names; the
 * editors below keep the text forms small and the hub validates what it holds.
 */

export const CONNECTIVITY_PROFILES = ['home_wifi', 'mobile_hotspot', 'rv_park_wifi', 'offline_local'] as const;
export type ConnectivityProfile = (typeof CONNECTIVITY_PROFILES)[number];

export const CONNECTIVITY_PROFILE_LABEL: Record<string, string> = {
  home_wifi: 'Home Wi-Fi',
  mobile_hotspot: 'Mobile hotspot',
  rv_park_wifi: 'RV park Wi-Fi',
  offline_local: 'Offline (local only)',
};

/** Comma-separated text in an editor -> a deduped, trimmed, size-capped list (or null when the text is bad). */
export function parseList(text: string, opts: { limit?: number; maxItems?: number } = {}): string[] {
  const limit = opts.limit ?? 80;
  const maxItems = opts.maxItems ?? 30;
  const items: string[] = [];
  for (const raw of text.split(',')) {
    const item = raw.trim();
    if (!item) continue;
    if (item.length > limit) continue; // one too long is dropped rather than failing the save
    if (!items.includes(item)) items.push(item);
    if (items.length >= maxItems) break;
  }
  return items;
}

/** A stored list -> the comma-separated text an editor shows. */
export function listText(items: string[] | undefined | null): string {
  return (items ?? []).join(', ');
}

/** Empty text or a single comma-separated line -> whether the text would save. */
export function listError(text: string, label: string): string | null {
  const items = parseList(text);
  if (items.length === 0 && text.trim()) return `${label}: nothing usable (${label} names are 80 characters at most).`;
  return null;
}
