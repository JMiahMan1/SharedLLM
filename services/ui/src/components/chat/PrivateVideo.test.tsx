import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { PrivateVideoBubble, PrivateVideoPlayer } from './PrivateVideo';
import type { PrivateVault, VideoPayload } from '../../lib/privateChatCrypto';

const clip = { url: 'blob:clip', failed: '', progress: { done: 1, count: 1 } };
vi.mock('./usePrivateVideo', () => ({
  usePrivateVideo: () => clip,
}));
vi.mock('./usePrivatePicture', () => ({
  noSave: {},
  usePrivatePicture: () => ({ url: 'blob:poster', failed: false }),
}));

const vault = { subscribe: () => () => undefined, unlocked: true } as unknown as PrivateVault;

const baseVideo: VideoPayload = {
  t: 'video',
  mime: 'video/mp4',
  size: 100,
  duration: 5,
  poster: 'a'.repeat(32),
  chunks: ['b'.repeat(32)],
  clip: 'k'.repeat(24),
  chunk_bytes: 100,
};

beforeEach(() => {
  clip.url = 'blob:clip';
  clip.failed = '';
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('PrivateVideoBubble', () => {
  it('shows the No sound badge only when hasAudio is false', () => {
    const { rerender } = render(
      <PrivateVideoBubble token="t" video={baseVideo} vault={vault} onOpen={vi.fn()} />,
    );
    expect(screen.queryByTestId('private-video-no-sound')).toBeNull();

    rerender(
      <PrivateVideoBubble token="t" video={{ ...baseVideo, hasAudio: false }} vault={vault} onOpen={vi.fn()} />,
    );
    expect(screen.getByTestId('private-video-no-sound').textContent).toContain('No sound');
  });
});

describe('PrivateVideoPlayer', () => {
  it('shows Tap for sound when unmuted play() is refused and unmutes on tap', async () => {
    const play = vi
      .spyOn(HTMLMediaElement.prototype, 'play')
      .mockImplementationOnce(() => Promise.reject(new DOMException('Not allowed', 'NotAllowedError')))
      .mockResolvedValue(undefined);

    render(
      <PrivateVideoPlayer token="t" vault={vault} video={baseVideo} title="Clip" onClose={vi.fn()} />,
    );
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    const video = screen.getByTestId('private-video-playing') as HTMLVideoElement;
    expect(play).toHaveBeenCalledTimes(2);
    expect(video.muted).toBe(true);
    const unmuteBtn = screen.getByTestId('private-video-unmute');
    expect(unmuteBtn.textContent).toContain('Tap for sound');

    fireEvent.click(unmuteBtn);
    expect(video.muted).toBe(false);
    expect(screen.queryByTestId('private-video-unmute')).toBeNull();
  });
});
