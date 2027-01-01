import { readRecord, type BelovedOverview, type FacePhoto } from './records';

/**
 * The two spouse groups that Beloved clips send as face references.
 *
 * The clip backend labels the first group as the wife and the second as the
 * husband, so this helper always builds the groups in that order (using the
 * couple's family roles), never in whatever order the records happened to be
 * updated. Face profiles are only used when both spouses have one, matching
 * what the Beloved face-profiles card promises.
 *
 * Every callback is supplied by the caller so this stays workable with the
 * unlocked private vault and never keeps any photo outside the component.
 */
export interface LoadBelovedFaceProfilesArgs {
  overview: Pick<BelovedOverview, 'couple' | 'records'>;
  openRecord: (sealed: string) => Promise<unknown>;
  fetchBlob: (id: string) => Promise<Uint8Array<ArrayBuffer>>;
  pictureUrl: (bytes: Uint8Array<ArrayBuffer>, mime: string) => Promise<string>;
  revoke: (url: string) => void;
  shrink: (url: string, side?: number) => Promise<string>;
}

function spouseOrder(overview: Pick<BelovedOverview, 'couple' | 'records'>): string[] {
  const couple = overview.couple ?? [];
  const rank = (role?: string) => (role === 'mother' ? 0 : role === 'father' ? 1 : 2);
  return [...couple]
    .sort((a, b) => rank(a.family_role) - rank(b.family_role))
    .map((member) => member.username);
}

/**
 * Open the newest saved profile for each spouse, shrink photos to small data
 * URLs, and return `[wifePhotos, husbandPhotos]` in that order. Returns `[]`
 * when either spouse has no profile with a usable photo (or the overview is
 * for a chat without two couple members), so the studio never labels a lone
 * profile as the wrong spouse. A single unreadable photo is skipped without
 * discarding the other photos or the other spouse's profile.
 */
export async function loadBelovedFaceProfiles(args: LoadBelovedFaceProfilesArgs): Promise<string[][]> {
  const { overview, openRecord, fetchBlob, pictureUrl, revoke, shrink } = args;
  const order = spouseOrder(overview);
  if (order.length < 2) return [];

  const newestByWho = new Map<string, FacePhoto[]>();
  const faces = (overview.records ?? [])
    .filter((record) => record.kind === 'face')
    .sort((a, b) => b.updated_at - a.updated_at);
  for (const record of faces) {
    if (newestByWho.size >= 2) break;
    const raw = await openRecord(record.sealed).catch(() => null);
    const opened = raw ? readRecord('face', raw) : null;
    if (opened?.b !== 'face' || !order.includes(opened.who) || newestByWho.has(opened.who)) continue;
    newestByWho.set(opened.who, opened.photos);
  }

  // Both spouses are required. The face-profiles card tells the couple that
  // saved profiles are used when both of them have one.
  const required = order.slice(0, 2);
  if (required.some((who) => !newestByWho.has(who))) return [];

  const groups: string[][] = [];
  for (const who of required) {
    const urls: string[] = [];
    for (const photo of newestByWho.get(who)!.slice(0, 4)) {
      let objectUrl: string | null = null;
      try {
        objectUrl = await pictureUrl(await fetchBlob(photo.blob), photo.mime);
        urls.push(await shrink(objectUrl, 768));
      } catch {
        // Skip one unreadable photo instead of dropping every saved profile.
      } finally {
        if (objectUrl) revoke(objectUrl);
      }
    }
    if (urls.length === 0) return [];
    groups.push(urls);
  }
  return groups;
}

/** The couple's display names in the same wife-first order the profile groups use. */
export function belovedSpouseNames(overview: Pick<BelovedOverview, 'couple'>): string[] {
  const couple = overview.couple ?? [];
  const rank = (role?: string) => (role === 'mother' ? 0 : role === 'father' ? 1 : 2);
  return [...couple]
    .sort((a, b) => rank(a.family_role) - rank(b.family_role))
    .map((member) => member.display_name || member.username);
}
