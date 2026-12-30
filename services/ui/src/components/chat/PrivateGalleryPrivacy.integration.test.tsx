import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import type { PrivateVault } from '../../lib/privateChatCrypto';
import { GALLERY_RECORD_BYTES } from './privateGalleryModel';

const getPrivateGallery = vi.fn();
const getPrivateMessages = vi.fn();
const addPrivateGalleryEntry = vi.fn();
const getPrivateBlob = vi.fn();
vi.mock('../../services/api', () => ({
  api: {
    getPrivateGallery: (...a: unknown[]) => getPrivateGallery(...a),
    getPrivateMessages: (...a: unknown[]) => getPrivateMessages(...a),
    addPrivateGalleryEntry: (...a: unknown[]) => addPrivateGalleryEntry(...a),
    getPrivateBlob: (...a: unknown[]) => getPrivateBlob(...a),
    deletePrivateGalleryEntry: vi.fn(async () => undefined),
    deletePrivateBlob: vi.fn(async () => undefined),
  },
}));

vi.mock('./usePrivatePicture', () => ({
  noSave: {},
  useNearScreen: () => [() => undefined, true],
  usePrivatePicture: () => ({ url: 'blob:sealed', failed: false }),
}));

vi.mock('./usePrivateVideo', () => ({
  usePrivateVideo: () => ({ url: '', failed: '', progress: { done: 0, count: 0 } }),
}));

vi.mock('react-hot-toast', () => {
  const toast = Object.assign(vi.fn(), { error: vi.fn(), success: vi.fn() });
  return { default: toast };
});

import PrivateGallery from './PrivateGallery';

const TAGGED = 'a'.repeat(32);
const PLAIN = 'b'.repeat(32);

const START_ENTRY = { id: '1'.repeat(32), at: 100, own: true, by_name: 'Alex', sealed: 'start' };
const TAGGED_ADDED = { id: '2'.repeat(32), at: 110, own: true, by_name: 'Alex', sealed: 'added-tagged' };
const TAGGED_TAG = { id: '3'.repeat(32), at: 120, own: false, by_name: 'Sam', sealed: 'tag-tagged' };
const PLAIN_ADDED = { id: '4'.repeat(32), at: 130, own: true, by_name: 'Alex', sealed: 'added-plain' };
const ENTRIES = [START_ENTRY, TAGGED_ADDED, TAGGED_TAG, PLAIN_ADDED];

const PAYLOADS: Record<string, unknown> = {
  start: { t: 'gallery_start', kept: [] },
  'added-tagged': { t: 'added', blob: TAGGED, mime: 'image/jpeg', name: 'private.jpg', added_at: 1_700_000_000 },
  'tag-tagged': { t: 'gallery_tag', blob: TAGGED, eyes_only: true, tagged_at: 1_700_000_001 },
  'added-plain': { t: 'added', blob: PLAIN, mime: 'image/jpeg', name: 'plain.jpg', added_at: 1_700_000_002 },
};

function makeVault() {
  return {
    unlocked: true,
    epoch: 0,
    subscribe: () => () => undefined,
    open: vi.fn(async (raw: string) => PAYLOADS[raw] ?? null),
    seal: vi.fn(async (payload: unknown) => `sealed:${JSON.stringify(payload)}`),
    pictureUrl: vi.fn(async () => 'blob:sealed'),
    revoke: vi.fn(),
    encrypt: vi.fn(async () => new Uint8Array([1])),
  };
}

function renderGallery(token: string, vault: ReturnType<typeof makeVault>) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrap = (node: ReactNode) => <QueryClientProvider client={client}>{node}</QueryClientProvider>;
  return render(
    wrap(
      <PrivateGallery
        token={token}
        vault={vault as unknown as PrivateVault}
        messages={[]}
        myActorIds={new Set()}
        onClose={() => undefined}
        onChanged={() => undefined}
        onDelete={async () => undefined}
      />,
    ),
  );
}

function tileFor(blob: string): HTMLElement {
  const tile = screen.getAllByTestId('private-gallery-tile').find((el) => el.dataset.blob === blob);
  if (!tile) throw new Error(`No tile for ${blob}`);
  return tile;
}

beforeEach(() => {
  window.localStorage.clear();
  getPrivateGallery.mockReset();
  getPrivateGallery.mockResolvedValue({ entries: ENTRIES });
  getPrivateMessages.mockReset();
  getPrivateMessages.mockResolvedValue({ detail: { messages: [] } });
  addPrivateGalleryEntry.mockReset();
  addPrivateGalleryEntry.mockResolvedValue({ id: '5'.repeat(32), at: 140 });
  getPrivateBlob.mockReset();
  getPrivateBlob.mockResolvedValue(new Uint8Array([1, 2, 3]));
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

describe('gallery thumbnails and Preview ALL', () => {
  it('blurs tagged tiles until tapped, and remembers Preview ALL per chat token on this device only', async () => {
    const vault = makeVault();
    const rendered = renderGallery('roomP', vault);
    await waitFor(() => expect(screen.getAllByTestId('private-gallery-tile')).toHaveLength(2));

    const taggedTile = tileFor(TAGGED);
    expect(taggedTile).toHaveAttribute('data-eyes-only', 'true');
    expect(taggedTile).toHaveAttribute('data-hidden', 'true');
    expect(taggedTile.querySelector('[data-testid="private-gallery-tile-hidden"]')).toBeTruthy();
    const plainTile = tileFor(PLAIN);
    expect(plainTile).not.toHaveAttribute('data-hidden');

    // First tap reveals; it does not open the viewer.
    fireEvent.click(taggedTile);
    expect(tileFor(TAGGED)).not.toHaveAttribute('data-hidden');
    expect(screen.queryByTestId('private-gallery-viewer')).toBeNull();

    // Preview ALL photos starts off, turns everything unblurred, and persists for this chat only.
    const previewAll = screen.getByTestId('private-gallery-preview-all') as HTMLInputElement;
    expect(previewAll.checked).toBe(false);
    fireEvent.click(previewAll);
    expect(previewAll.checked).toBe(true);
    expect(window.localStorage.getItem('private-gallery-preview-all:roomP')).toBe('1');
    expect(window.localStorage.getItem('private-gallery-preview-all:roomQ')).toBeNull();
    rendered.unmount();

    // Still on for the same chat on this device, and it reveals newly mounted tagged tiles without a tap.
    const again = renderGallery('roomP', makeVault());
    await waitFor(() => expect(screen.getAllByTestId('private-gallery-tile')).toHaveLength(2));
    expect((screen.getByTestId('private-gallery-preview-all') as HTMLInputElement).checked).toBe(true);
    expect(tileFor(TAGGED)).not.toHaveAttribute('data-hidden');
    again.unmount();

    // Another chat starts with the default (off).
    renderGallery('roomQ', makeVault());
    await waitFor(() => expect(screen.getAllByTestId('private-gallery-tile')).toHaveLength(2));
    expect((screen.getByTestId('private-gallery-preview-all') as HTMLInputElement).checked).toBe(false);
    expect(tileFor(TAGGED)).toHaveAttribute('data-hidden', 'true');
  });

  it('blurs a tagged On this day thumb until tapped, without opening the viewer', async () => {
    const now = new Date();
    const lastYear = Math.floor(new Date(now.getFullYear() - 1, now.getMonth(), now.getDate(), 12).getTime() / 1000);
    const blob = 'c'.repeat(32);
    PAYLOADS['added-otd'] = { t: 'added', blob, mime: 'image/jpeg', added_at: lastYear };
    PAYLOADS['tag-otd'] = { t: 'gallery_tag', blob, eyes_only: true, tagged_at: lastYear + 1 };
    getPrivateGallery.mockResolvedValue({
      entries: [
        START_ENTRY,
        { id: '6'.repeat(32), at: lastYear + 2, own: true, by_name: 'Alex', sealed: 'added-otd' },
        { id: '7'.repeat(32), at: lastYear + 3, own: false, by_name: 'Sam', sealed: 'tag-otd' },
      ],
    });
    try {
      renderGallery('roomP', makeVault());
      const hidden = await screen.findByTestId('private-gallery-on-this-day-hidden');
      fireEvent.click(hidden);
      expect(screen.queryByTestId('private-gallery-on-this-day-hidden')).toBeNull();
      expect(screen.queryByTestId('private-gallery-viewer')).toBeNull();
    } finally {
      delete PAYLOADS['added-otd'];
      delete PAYLOADS['tag-otd'];
    }
  });

  it('writes a sealed padded "our eyes only" tag record from the viewer action', async () => {
    const vault = makeVault();
    renderGallery('roomP', vault);
    await waitFor(() => expect(screen.getAllByTestId('private-gallery-tile')).toHaveLength(2));

    // The plain photo opens straight to the viewer.
    fireEvent.click(tileFor(PLAIN));
    const viewer = await screen.findByTestId('private-gallery-viewer');
    expect(viewer).toBeTruthy();
    const tagButton = screen.getByTestId('private-gallery-eyes-only');
    expect(tagButton).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(tagButton);

    await waitFor(() =>
      expect(vault.seal).toHaveBeenCalledWith(
        expect.objectContaining({ t: 'gallery_tag', blob: PLAIN, eyes_only: true, tagged_at: expect.any(Number) }),
      ),
    );
    await waitFor(() => expect(addPrivateGalleryEntry).toHaveBeenCalledWith('roomP', expect.stringContaining('gallery_tag')));
    const record = vault.seal.mock.calls.find(([payload]) => (payload as { t?: string }).t === 'gallery_tag')?.[0] as { p?: string };
    expect(record.p).toBeTypeOf('string');
    expect(new TextEncoder().encode(JSON.stringify(record)).length).toBe(GALLERY_RECORD_BYTES);
  });
});
