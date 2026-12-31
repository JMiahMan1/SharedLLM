import { describe, expect, it, vi } from 'vitest';
import { loadBelovedFaceProfiles } from './faceProfiles';
import type { BelovedOverview, FacePhoto, SealedRecord } from './records';

const wife: FacePhoto = { blob: '1'.repeat(32), mime: 'image/jpeg' };
const wifeSecond: FacePhoto = { blob: '2'.repeat(32), mime: 'image/jpeg' };
const husband: FacePhoto = { blob: '3'.repeat(32), mime: 'image/jpeg' };
const outsider: FacePhoto = { blob: '4'.repeat(32), mime: 'image/jpeg' };

const couple: BelovedOverview['couple'] = [
  { username: 'sam', display_name: 'Sam', family_role: 'father', me: true },
  { username: 'alex', display_name: 'Alex', family_role: 'mother', me: false },
];

function record(id: string, updated_at: number): SealedRecord {
  return {
    id: id.padEnd(32, '0'),
    kind: 'face',
    at: updated_at,
    updated_at,
    by: 'alex',
    own: true,
    by_name: 'Alex',
    sealed: `seal:${id}`,
  };
}

function harness(raw: Record<string, unknown>) {
  const revoke = vi.fn();
  const fetchBlob = vi.fn(async () => new Uint8Array([1, 2, 3]));
  const pictureUrl = vi.fn(async (bytes: Uint8Array<ArrayBuffer>, mime: string) => `blob:${mime}:${bytes.length}`);
  const shrink = vi.fn(async (url: string, side?: number) => `data:image/jpeg;base64,${url}:${side}`);
  return {
    revoke,
    fetchBlob,
    pictureUrl,
    shrink,
    args: {
      openRecord: async (sealed: string) => raw[sealed] ?? null,
      fetchBlob,
      pictureUrl,
      revoke,
      shrink,
    },
  };
}

describe('loadBelovedFaceProfiles', () => {
  it('orders groups wife-first even when the husband updated most recently', async () => {
    const h = harness({
      'seal:wife': { b: 'face', who: 'alex', photos: [wife, wifeSecond] },
      'seal:husband': { b: 'face', who: 'sam', photos: [husband] },
    });
    // Husband's record is newer, so a previous recency-only loader put him first.
    const overview = {
      couple,
      records: [record('wife', 100), record('husband', 200)],
    };
    const groups = await loadBelovedFaceProfiles({ overview, ...h.args });
    expect(groups).toEqual([
      ['data:image/jpeg;base64,blob:image/jpeg:3:768', 'data:image/jpeg;base64,blob:image/jpeg:3:768'],
      ['data:image/jpeg;base64,blob:image/jpeg:3:768'],
    ]);
    expect(h.revoke).toHaveBeenCalledTimes(3);
  });

  it('uses the newest profile record per spouse and ignores unrelated face records', async () => {
    const h = harness({
      'seal:old': { b: 'face', who: 'alex', photos: [outsider] },
      'seal:new': { b: 'face', who: 'alex', photos: [wife] },
      'seal:husband': { b: 'face', who: 'sam', photos: [husband] },
      'seal:outsider': { b: 'face', who: 'other', photos: [outsider] },
    });
    const overview = {
      couple,
      records: [record('old', 100), record('new', 300), record('husband', 200), record('outsider', 500)],
    };
    const groups = await loadBelovedFaceProfiles({ overview, ...h.args });
    expect(groups[0]).toHaveLength(1);
    expect(groups[0][0]).toContain('image/jpeg:3:768');
    expect(h.fetchBlob).toHaveBeenCalledTimes(2);
  });

  it('returns no groups unless both spouses have a saved profile', async () => {
    const h = harness({
      'seal:wife': { b: 'face', who: 'alex', photos: [wife] },
    });
    const overview = { couple, records: [record('wife', 100)] };
    await expect(loadBelovedFaceProfiles({ overview, ...h.args })).resolves.toEqual([]);
    expect(h.fetchBlob).not.toHaveBeenCalled();
  });

  it('skips one unreadable face photo instead of dropping every profile', async () => {
    const h = harness({
      'seal:wife': { b: 'face', who: 'alex', photos: [wife, wifeSecond] },
      'seal:husband': { b: 'face', who: 'sam', photos: [husband] },
    });
    let calls = 0;
    h.args.pictureUrl = vi.fn(async (bytes, mime) => {
      calls += 1;
      if (calls === 1) throw new Error('cannot decode');
      return `blob:${mime}:${bytes.length}`;
    });
    const overview = {
      couple,
      records: [record('wife', 100), record('husband', 200)],
    };
    const groups = await loadBelovedFaceProfiles({ overview, ...h.args });
    expect(groups).toHaveLength(2);
    expect(groups[0]).toHaveLength(1);
    expect(groups[1]).toHaveLength(1);
    expect(h.revoke).toHaveBeenCalledTimes(2);
  });
});
