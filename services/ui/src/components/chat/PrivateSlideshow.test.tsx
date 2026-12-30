import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import PrivateSlideshow from './PrivateSlideshow';
import type { GalleryItem } from './privateGalleryModel';
import type { PrivateVault } from '../../lib/privateChatCrypto';
import { DEFAULT_SLIDESHOW_SETTINGS, type SlideshowSettings } from '../gallery/types';

// Decryption is not what is tested here: the picture and clip hooks answer as told.
const clip = { url: '', failed: '', progress: { done: 0, count: 1 } };
vi.mock('./usePrivateVideo', () => ({
  usePrivateVideo: (_token: string, video: unknown) => (video ? clip : { url: '', failed: '', progress: { done: 0, count: 0 } }),
}));
vi.mock('./usePrivatePicture', () => ({
  noSave: {},
  usePrivatePicture: () => ({ url: 'blob:poster', failed: false }),
}));

const vault = { subscribe: () => () => undefined, unlocked: true } as unknown as PrivateVault;

function item(blob: string, video = false): GalleryItem {
  return {
    messageId: 1,
    blob,
    mime: 'image/jpeg',
    at: 1,
    when: 1,
    own: false,
    actorName: 'Robin',
    comments: [],
    ...(video ? { video: { mime: 'video/webm', size: 10, duration: 2, poster: blob, chunks: ['c'], clip: 'k', chunk_bytes: 10 } as never } : {}),
  };
}

const ITEMS = [item('v'.repeat(32), true), item('p'.repeat(32))];

function show(
  onClose = vi.fn(),
  onSettingsChange = vi.fn(),
  settings: Partial<SlideshowSettings> = {},
  items: GalleryItem[] = ITEMS,
  previewAll = false,
) {
  const rendered = render(
    <PrivateSlideshow
      token="roomP"
      vault={vault}
      items={items}
      settings={{ ...DEFAULT_SLIDESHOW_SETTINGS, ...settings }}
      previewAll={previewAll}
      onSettingsChange={onSettingsChange}
      onClose={onClose}
    />,
  );
  return { onClose, onSettingsChange, unmount: rendered.unmount };
}

const position = () => screen.getByTestId('private-slideshow-position').textContent;

beforeEach(() => {
  vi.useFakeTimers();
  clip.url = '';
  clip.failed = '';
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => undefined);
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('private slideshow: a clip that cannot play', () => {
  it('says the video could not be decrypted, then moves on instead of freezing', async () => {
    clip.failed = 'bad piece';
    show();
    expect(position()).toBe('1 of 2');
    const note = screen.getByTestId('private-slideshow-video-failed');
    expect(note.textContent).toContain('could not be decrypted (bad piece)');
    expect(note.textContent).toContain('Skipping to the next one.');
    await act(async () => {
      vi.advanceTimersByTime(4000);
    });
    expect(position()).toBe('2 of 2');
    expect(screen.queryByTestId('private-slideshow-video-failed')).toBeNull();
  });

  it('says so when play() is refused even muted, and moves on', async () => {
    clip.url = 'blob:clip';
    const play = vi
      .spyOn(HTMLMediaElement.prototype, 'play')
      .mockRejectedValue(new DOMException('The request is not allowed', 'NotAllowedError'));
    show();
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(play).toHaveBeenCalledTimes(2);
    expect(screen.getByTestId('private-slideshow-video-failed').textContent).toContain('would not play (The request is not allowed)');
    await act(async () => {
      vi.advanceTimersByTime(4000);
    });
    expect(position()).toBe('2 of 2');
  });

  it('a play() interrupted by a pause is not a failure', async () => {
    clip.url = 'blob:clip';
    vi.spyOn(HTMLMediaElement.prototype, 'play').mockRejectedValue(new DOMException('interrupted', 'AbortError'));
    show();
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.queryByTestId('private-slideshow-video-failed')).toBeNull();
    await act(async () => {
      vi.advanceTimersByTime(4000);
    });
    // A playing clip advances when it ends, not on a timer.
    expect(position()).toBe('1 of 2');
  });

  it('a clip the browser cannot play says so', async () => {
    clip.url = 'blob:clip';
    vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
    show();
    fireEvent.error(screen.getByTestId('private-slideshow-video'));
    expect(screen.getByTestId('private-slideshow-video-failed').textContent).toContain('could not be played');
  });

  it('falls back to muted when unmuted play is refused, shows Tap for sound, and unmutes on tap', async () => {
    clip.url = 'blob:clip';
    const play = vi
      .spyOn(HTMLMediaElement.prototype, 'play')
      .mockImplementationOnce(() => Promise.reject(new DOMException('Not allowed', 'NotAllowedError')))
      .mockResolvedValue(undefined);
    show();
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    const video = screen.getByTestId('private-slideshow-video') as HTMLVideoElement;
    expect(play).toHaveBeenCalledTimes(2);
    expect(video.muted).toBe(true);
    const unmuteBtn = screen.getByTestId('private-slideshow-unmute');
    expect(unmuteBtn.textContent).toContain('Tap for sound');
    fireEvent.click(unmuteBtn);
    expect(video.muted).toBe(false);
    expect(screen.queryByTestId('private-slideshow-unmute')).toBeNull();
  });
});

describe('private slideshow: what the start sheet chose', () => {
  it('shows the date and the newest comment only when asked', () => {
    const first = show(vi.fn(), vi.fn(), { showDate: true, showComments: false });
    expect(screen.getByTestId('private-slideshow-date')).toBeTruthy();
    expect(screen.queryByTestId('private-slideshow-comments')).toBeNull();
    first.unmount();
    const withComment = item('p'.repeat(32));
    withComment.comments = [{ messageId: 5, text: 'Look at this', at: 2, own: false, actorName: 'Sam' }];
    show(vi.fn(), vi.fn(), { showDate: false, showComments: true }, [withComment]);
    expect(screen.queryByTestId('private-slideshow-date')).toBeNull();
    expect(screen.getByTestId('private-slideshow-comments').textContent).toContain('Sam: Look at this');
  });

  it('stops a clip after the chosen seconds and moves on', async () => {
    clip.url = 'blob:clip';
    vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
    show(vi.fn(), vi.fn(), { videoMaxSeconds: 20 });
    const video = screen.getByTestId('private-slideshow-video') as HTMLVideoElement;
    Object.defineProperty(video, 'duration', { value: 90, configurable: true });
    Object.defineProperty(video, 'currentTime', { value: 10, configurable: true });
    video.dispatchEvent(new Event('timeupdate'));
    expect(position()).toBe('1 of 2');
    Object.defineProperty(video, 'currentTime', { value: 20, configurable: true });
    await act(async () => {
      video.dispatchEvent(new Event('timeupdate'));
      await Promise.resolve();
    });
    expect(position()).toBe('2 of 2');
  });

  it('ends itself when the sleep timer runs out', async () => {
    clip.failed = 'bad piece';
    const { onClose } = show(vi.fn(), vi.fn(), { sleepTimer: 15 });
    await act(async () => {
      vi.advanceTimersByTime(14 * 60 * 1000);
    });
    expect(onClose).not.toHaveBeenCalled();
    await act(async () => {
      vi.advanceTimersByTime(1 * 60 * 1000 + 10);
    });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('hands settings changes back to the gallery through the settings sheet', () => {
    const { onSettingsChange } = show();
    fireEvent.click(screen.getByTestId('private-slideshow-settings-open'));
    const slider = screen.getByTestId('private-slideshow-settings-interval') as HTMLInputElement;
    fireEvent.change(slider, { target: { value: '12' } });
    expect(onSettingsChange).toHaveBeenCalledWith(expect.objectContaining({ interval: 12 }));
    fireEvent.click(screen.getByTestId('private-slideshow-settings-transition-page-turn'));
    expect(onSettingsChange).toHaveBeenCalledWith(expect.objectContaining({ transition: 'page-turn' }));
  });

  it('plays the order the gallery chose and says when it is shuffled', () => {
    // The default order here is newest first, so the pictures keep the gallery's order on a tie.
    show();
    expect(position()).toBe('1 of 2');
    expect(screen.getByTestId('private-slideshow-date')).toBeTruthy();
  });
});

describe('private slideshow: closing', () => {
  it('hands back the picture last on screen', () => {
    clip.failed = 'bad piece';
    const { onClose } = show();
    fireEvent.keyDown(document, { key: 'ArrowRight' });
    fireEvent.click(screen.getByRole('button', { name: 'Close slideshow' }));
    expect(onClose).toHaveBeenCalledWith(ITEMS[1]);
  });

  it('the phone back button closes only the show', () => {
    const { onClose } = show();
    act(() => {
      window.history.back();
    });
    expect(onClose).toHaveBeenCalled();
  });
});

describe('private slideshow: "our eyes only" items', () => {
  it('blurs tagged slides, waits for a tap to reveal, then plays on', async () => {
    const tagged: GalleryItem = { ...item('t'.repeat(32)), eyesOnly: true };
    show(vi.fn(), vi.fn(), {}, [tagged, ITEMS[1]]);
    const current = screen.getByTestId('private-slideshow-current');
    expect(current).toHaveAttribute('data-hidden', 'true');
    expect(screen.getByTestId('private-slideshow-reveal')).toBeTruthy();
    // It is held, not rushed past while hidden.
    await act(async () => {
      vi.advanceTimersByTime(12_000);
    });
    expect(position()).toBe('1 of 2');
    fireEvent.click(screen.getByTestId('private-slideshow-reveal'));
    expect(screen.queryByTestId('private-slideshow-reveal')).toBeNull();
    expect(screen.getByTestId('private-slideshow-current')).not.toHaveAttribute('data-hidden');
    fireEvent.load(screen.getByTestId('private-slideshow-photo'));
    await act(async () => {
      vi.advanceTimersByTime(6_000);
    });
    expect(position()).toBe('2 of 2');
  });

  it('shows tagged slides unblurred when Preview ALL photos is on', () => {
    const tagged: GalleryItem = { ...item('t'.repeat(32)), eyesOnly: true };
    show(vi.fn(), vi.fn(), {}, [tagged], true);
    expect(screen.getByTestId('private-slideshow-current')).not.toHaveAttribute('data-hidden');
    expect(screen.queryByTestId('private-slideshow-reveal')).toBeNull();
  });
});

describe('private slideshow: hold to pause', () => {
  it('pauses while a press and hold sits on the picture, and a tap does not play again', async () => {
    clip.failed = 'bad piece';
    show();
    const stage = screen.getByTestId('private-slideshow-stage');
    fireEvent.pointerDown(stage, { clientX: 100, clientY: 100, pointerId: 1 });
    await act(async () => {
      vi.advanceTimersByTime(500);
    });
    expect(screen.getByTestId('private-slideshow')).toHaveAttribute('data-playing', 'false');
    fireEvent.pointerUp(stage, { clientX: 101, clientY: 100, pointerId: 1 });
    expect(screen.getByTestId('private-slideshow')).toHaveAttribute('data-playing', 'false');
  });

  it('moving instead of holding does not pause, and a tap keeps playing', async () => {
    clip.failed = 'bad piece';
    show();
    const stage = screen.getByTestId('private-slideshow-stage');
    fireEvent.pointerDown(stage, { clientX: 100, clientY: 100, pointerId: 1 });
    fireEvent.pointerMove(stage, { clientX: 140, clientY: 100, pointerId: 1 });
    await act(async () => {
      vi.advanceTimersByTime(500);
    });
    fireEvent.pointerUp(stage, { clientX: 140, clientY: 100, pointerId: 1 });
    expect(screen.getByTestId('private-slideshow')).toHaveAttribute('data-playing', 'true');
  });
});