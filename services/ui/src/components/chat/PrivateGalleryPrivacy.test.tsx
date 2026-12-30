import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { PrivateVault } from '../../lib/privateChatCrypto';
import type { GalleryItem } from './privateGalleryModel';

const getPrivateBlob = vi.fn();
vi.mock('../../services/api', () => ({
  api: { getPrivateBlob: (...a: unknown[]) => getPrivateBlob(...a) },
}));

vi.mock('./usePrivatePicture', () => ({
  noSave: {},
  usePrivatePicture: () => ({ url: 'blob:poster', failed: false }),
}));

vi.mock('./usePrivateVideo', () => ({
  usePrivateVideo: () => ({ url: 'blob:video', failed: '', progress: { done: 1, count: 1 } }),
}));

const downloadBlobUrl = vi.fn();
vi.mock('../../lib/artifactKinds', () => ({
  downloadBlobUrl: (...a: unknown[]) => downloadBlobUrl(...a),
}));

const toastError = vi.fn();
vi.mock('react-hot-toast', () => {
  const toast = Object.assign(vi.fn(), { error: (...a: unknown[]) => toastError(...a), success: vi.fn() });
  return { default: toast };
});

import PrivateGalleryViewer from './PrivateGalleryViewer';

const PHOTO = 'a'.repeat(32);
const EDIT = 'b'.repeat(32);
const VIDEO_POSTER = 'c'.repeat(32);
const VIDEO_CHUNK = 'd'.repeat(32);

function photo(extra: Partial<GalleryItem> = {}): GalleryItem {
  return { messageId: 1, blob: PHOTO, mime: 'image/jpeg', at: 1, when: 1, own: true, actorName: 'Alex', comments: [], ...extra };
}

function video(extra: Partial<GalleryItem> = {}): GalleryItem {
  return {
    messageId: 2,
    blob: VIDEO_POSTER,
    mime: 'image/jpeg',
    name: 'Beach Clip.mov',
    at: 2,
    when: 2,
    own: true,
    actorName: 'Alex',
    comments: [],
    video: {
      t: 'video',
      mime: 'video/mp4',
      size: 10,
      duration: 2,
      poster: VIDEO_POSTER,
      chunks: [VIDEO_CHUNK],
      clip: 'AAAAAAAAAAAAAAAAAAAAAA==',
      chunk_bytes: 10,
    },
    ...extra,
  };
}

function makeVault() {
  return {
    unlocked: true,
    epoch: 0,
    subscribe: () => () => undefined,
    pictureUrl: vi.fn(async () => 'blob:download-photo'),
    videoUrl: vi.fn(async () => 'blob:download-video'),
    revoke: vi.fn(),
    seal: vi.fn(async () => 'sealed-tag'),
    open: vi.fn(async () => null),
  };
}

function renderViewer(
  items: GalleryItem[],
  options: {
    vault?: ReturnType<typeof makeVault>;
    previewAll?: boolean;
    revealed?: boolean;
    onReveal?: (item: GalleryItem) => void;
    onToggleEyesOnly?: (item: GalleryItem, next: boolean) => Promise<void> | void;
  } = {},
) {
  const vault = options.vault ?? makeVault();
  const onReveal = options.onReveal ?? vi.fn();
  const onToggleEyesOnly = options.onToggleEyesOnly ?? vi.fn();
  render(
    <PrivateGalleryViewer
      token="tok"
      vault={vault as unknown as PrivateVault}
      items={items}
      index={0}
      onIndex={() => undefined}
      onClose={() => undefined}
      onChanged={() => undefined}
      onDelete={async () => undefined}
      onRemoveEntry={() => undefined}
      onSlideshow={() => undefined}
      previewAll={options.previewAll}
      revealed={options.revealed}
      onReveal={onReveal}
      onToggleEyesOnly={onToggleEyesOnly}
    />,
  );
  return { vault, onReveal, onToggleEyesOnly };
}

async function flush() {
  for (let i = 0; i < 6; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

beforeEach(() => {
  getPrivateBlob.mockReset();
  getPrivateBlob.mockResolvedValue(new Uint8Array([1, 2, 3]));
  downloadBlobUrl.mockReset();
  toastError.mockReset();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('gallery viewer: "our eyes only" blur and reveal', () => {
  it('blurs a tagged photo until tapped, and reveals it', () => {
    const { onReveal } = renderViewer([photo({ eyesOnly: true })]);
    expect(screen.getByTestId('private-gallery-stage')).toHaveAttribute('data-hidden', 'true');
    expect(screen.getByTestId('private-gallery-photo').className).toContain('blur-2xl');
    const reveal = screen.getByTestId('private-gallery-reveal');
    expect(reveal).toHaveAccessibleName(/our eyes only/i);
    fireEvent.click(reveal);
    expect(screen.queryByTestId('private-gallery-reveal')).toBeNull();
    expect(screen.getByTestId('private-gallery-stage')).not.toHaveAttribute('data-hidden');
    expect(screen.getByTestId('private-gallery-photo').className).not.toContain('blur-2xl');
    expect(onReveal).toHaveBeenCalledWith(expect.objectContaining({ blob: PHOTO }));
  });

  it('shows a tagged photo without blur when Preview ALL photos is on or it was already revealed', () => {
    renderViewer([photo({ eyesOnly: true })], { previewAll: true });
    expect(screen.getByTestId('private-gallery-stage')).not.toHaveAttribute('data-hidden');
    expect(screen.queryByTestId('private-gallery-reveal')).toBeNull();
    cleanup();
    renderViewer([photo({ eyesOnly: true })], { revealed: true });
    expect(screen.getByTestId('private-gallery-stage')).not.toHaveAttribute('data-hidden');
    expect(screen.queryByTestId('private-gallery-reveal')).toBeNull();
  });

  it('never blurs an untagged photo', () => {
    renderViewer([photo()]);
    expect(screen.getByTestId('private-gallery-stage')).not.toHaveAttribute('data-hidden');
    expect(screen.queryByTestId('private-gallery-reveal')).toBeNull();
  });
});

describe('gallery viewer: downloads', () => {
  it('downloads an untagged photo immediately, with no warning, a safe filename and a revoked object URL', async () => {
    vi.useFakeTimers();
    const { vault } = renderViewer([photo({ name: '../Our Trip/photo?.JPG' })]);
    fireEvent.click(screen.getByTestId('private-gallery-download'));
    expect(screen.queryByTestId('private-gallery-download-warning')).toBeNull();
    await flush();
    expect(getPrivateBlob).toHaveBeenCalledWith('tok', PHOTO);
    expect(vault.pictureUrl).toHaveBeenCalledWith(expect.any(Uint8Array), 'image/jpeg');
    expect(downloadBlobUrl).toHaveBeenCalledWith('blob:download-photo', 'Our Trip photo.jpg');
    act(() => {
      vi.advanceTimersByTime(30_000);
    });
    expect(vault.revoke).toHaveBeenCalledWith('blob:download-photo');
  });

  it('downloads the shown edit of an edited photo', async () => {
    vi.useFakeTimers();
    const edited = photo({
      name: 'picture.png',
      edit: { entryId: 'edit-1', blob: EDIT, mime: 'image/png', width: 10, height: 10, at: 2, own: true, byName: 'Alex' },
    });
    const { vault } = renderViewer([edited]);
    fireEvent.click(screen.getByTestId('private-gallery-download'));
    await flush();
    expect(getPrivateBlob).toHaveBeenCalledWith('tok', EDIT);
    expect(vault.pictureUrl).toHaveBeenCalledWith(expect.any(Uint8Array), 'image/png');
    expect(downloadBlobUrl).toHaveBeenCalledWith('blob:download-photo', 'picture.png');
  });

  it('warns explicitly before downloading a tagged photo, and downloads only after confirming', async () => {
    vi.useFakeTimers();
    const { vault } = renderViewer([photo({ eyesOnly: true, name: 'private.jpg' })]);
    fireEvent.click(screen.getByTestId('private-gallery-download'));
    const warning = screen.getByTestId('private-gallery-download-warning');
    expect(warning.textContent).toMatch(/outside Beloved/i);
    expect(screen.getByTestId('private-gallery-download-confirm')).toBeTruthy();
    expect(getPrivateBlob).not.toHaveBeenCalled();
    expect(downloadBlobUrl).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('private-gallery-download-cancel'));
    expect(screen.queryByTestId('private-gallery-download-warning')).toBeNull();
    expect(downloadBlobUrl).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('private-gallery-download'));
    fireEvent.click(screen.getByTestId('private-gallery-download-confirm'));
    expect(screen.queryByTestId('private-gallery-download-warning')).toBeNull();
    await flush();
    expect(getPrivateBlob).toHaveBeenCalledWith('tok', PHOTO);
    expect(vault.pictureUrl).toHaveBeenCalled();
    expect(downloadBlobUrl).toHaveBeenCalledWith('blob:download-photo', 'private.jpg');
  });

  it('downloads an untagged video immediately as a video file', async () => {
    vi.useFakeTimers();
    const { vault } = renderViewer([video()]);
    fireEvent.click(screen.getByTestId('private-gallery-download'));
    expect(screen.queryByTestId('private-gallery-download-warning')).toBeNull();
    await flush();
    expect(vault.videoUrl).toHaveBeenCalledWith(
      expect.objectContaining({ t: 'video', mime: 'video/mp4' }),
      expect.any(Function),
    );
    expect(downloadBlobUrl).toHaveBeenCalledWith('blob:download-video', 'Beach Clip.mp4');
    act(() => {
      vi.advanceTimersByTime(30_000);
    });
    expect(vault.revoke).toHaveBeenCalledWith('blob:download-video');
  });

  it('warns before downloading a tagged video too', () => {
    renderViewer([video({ eyesOnly: true })]);
    fireEvent.click(screen.getByTestId('private-gallery-download'));
    expect(screen.getByTestId('private-gallery-download-warning').textContent).toMatch(/outside Beloved/i);
    expect(downloadBlobUrl).not.toHaveBeenCalled();
  });
});

describe('gallery viewer: tagging "our eyes only"', () => {
  it('toggles the tag through the header action', async () => {
    const onToggleEyesOnly = vi.fn(async () => undefined);
    renderViewer([photo()], { onToggleEyesOnly });
    const button = screen.getByTestId('private-gallery-eyes-only');
    expect(button).toHaveAttribute('aria-pressed', 'false');
    expect(button).toHaveAccessibleName(/tag as 'our eyes only'/i);
    fireEvent.click(button);
    await waitFor(() => expect(onToggleEyesOnly).toHaveBeenCalledWith(expect.objectContaining({ blob: PHOTO }), true));
    await waitFor(() => expect(button).not.toBeDisabled());

    cleanup();
    renderViewer([photo({ eyesOnly: true })], { onToggleEyesOnly });
    const tagged = screen.getByTestId('private-gallery-eyes-only');
    expect(tagged).toHaveAttribute('aria-pressed', 'true');
    expect(tagged).toHaveAccessibleName(/remove 'our eyes only' tag/i);
    fireEvent.click(tagged);
    await waitFor(() => expect(onToggleEyesOnly).toHaveBeenLastCalledWith(expect.objectContaining({ blob: PHOTO }), false));
  });
});
