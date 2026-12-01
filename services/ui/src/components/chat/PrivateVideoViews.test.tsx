import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { PrivateVideoBubble, PrivateVideoPlayer } from './PrivateVideo';
import PrivateGalleryViewer from './PrivateGalleryViewer';
import type { PrivateVault, VideoPayload } from '../../lib/privateChatCrypto';
import type { GalleryItem } from './privateGalleryModel';

vi.mock('./usePrivatePicture', () => ({
  noSave: {},
  usePrivatePicture: () => ({ url: 'blob:poster', failed: false }),
}));

vi.mock('./usePrivateVideo', () => ({
  usePrivateVideo: () => ({ url: 'blob:video', failed: '', progress: { done: 1, count: 1 } }),
}));

const vault = {
  unlocked: true,
  seal: vi.fn(async () => 'sealed'),
  open: vi.fn(async () => null),
} as unknown as PrivateVault;

const video: VideoPayload = {
  t: 'video',
  poster: 'p'.repeat(32),
  chunks: ['c'.repeat(32)],
  clip: 'k'.repeat(24),
  chunk_bytes: 1024,
  mime: 'video/mp4',
  size: 1024,
  duration: 12,
};

afterEach(() => {
  cleanup();
});

describe('PrivateVideo view & save status', () => {
  it('fires onViewed when PrivateVideoPlayer opens a partner video, never for own', () => {
    const onViewedPartner = vi.fn();
    render(
      <PrivateVideoPlayer
        token="tok"
        vault={vault}
        video={video}
        title="Clip"
        own={false}
        onViewed={onViewedPartner}
        onClose={() => undefined}
      />,
    );
    expect(onViewedPartner).toHaveBeenCalledTimes(1);

    const onViewedOwn = vi.fn();
    render(
      <PrivateVideoPlayer
        token="tok"
        vault={vault}
        video={video}
        title="Own clip"
        own={true}
        onViewed={onViewedOwn}
        onClose={() => undefined}
      />,
    );
    expect(onViewedOwn).not.toHaveBeenCalled();
  });

  it('renders viewed and saved status badge only when mediaStats are provided', () => {
    const { rerender } = render(
      <PrivateVideoBubble
        token="tok"
        video={video}
        vault={vault}
        onOpen={() => undefined}
        mediaStats={{ views: 3, first_viewed_at: 10, last_viewed_at: 20, saved: true, saved_at: 15 }}
      />,
    );
    expect(screen.getByTestId('private-video-status-badge').textContent).toBe('Viewed | 3× | Saved');

    rerender(
      <PrivateVideoBubble
        token="tok"
        video={video}
        vault={vault}
        onOpen={() => undefined}
      />,
    );
    expect(screen.queryByTestId('private-video-status-badge')).toBeNull();
  });
});

describe('PrivateGalleryViewer views & favourites', () => {
  const item: GalleryItem = {
    messageId: 7,
    blob: 'b'.repeat(32),
    mime: 'image/jpeg',
    at: 1_760_000_000,
    when: 1_760_000_000,
    own: false,
    actorName: 'Sam',
    comments: [],
  };

  it('records a view on open, shows view count, and toggles favourite', async () => {
    const onViewed = vi.fn();
    const onToggleFavourite = vi.fn();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <PrivateGalleryViewer
          token="tok"
          vault={vault}
          items={[item]}
          index={0}
          onIndex={() => undefined}
          onClose={() => undefined}
          onChanged={() => undefined}
          onDelete={async () => undefined}
          onRemoveEntry={() => undefined}
          onSlideshow={() => undefined}
          myUser="alex"
          stats={{
            views: { alex: { count: 2, last_viewed_at: 10 }, sam: { count: 3, last_viewed_at: 20 } },
            favourites: { alex: false, sam: true },
            total_views: 5,
            favourited: true,
          }}
          onViewed={onViewed}
          onToggleFavourite={onToggleFavourite}
        />
      </QueryClientProvider>,
    );

    await waitFor(() => expect(onViewed).toHaveBeenCalledWith('b'.repeat(32)));
    expect(screen.getByTestId('private-gallery-views').textContent).toContain('Viewed 5×');

    const favBtn = screen.getByTestId('private-gallery-favourite');
    expect(favBtn.getAttribute('aria-pressed')).toBe('false');
    fireEvent.click(favBtn);
    expect(onToggleFavourite).toHaveBeenCalledWith('b'.repeat(32), true);
  });
});
