import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import SlideshowStartSheet from './SlideshowStartSheet';
import { defaultChoices } from './slideshowModel';
import type { GalleryPicture } from './types';

function picture(id: string, over: Partial<GalleryPicture> = {}): GalleryPicture {
  return {
    id,
    blob: id,
    mime: 'image/jpeg',
    addedAt: 100,
    isVideo: false,
    isAudio: false,
    own: false,
    actorName: 'Robin',
    favourited: false,
    viewCount: 0,
    ...over,
  };
}

const PICTURES = [picture('a', { favourited: true }), picture('b'), picture('c')];

function sheet(over: Partial<Parameters<typeof SlideshowStartSheet>[0]> = {}) {
  const onStart = vi.fn();
  const onClose = vi.fn();
  render(
    <SlideshowStartSheet
      pictures={PICTURES}
      initial={defaultChoices()}
      onStart={onStart}
      onClose={onClose}
      {...over}
    />,
  );
  return { onStart, onClose };
}

afterEach(() => {
  document.body.innerHTML = '';
});

describe('the slideshow start sheet', () => {
  it('says how many pictures and about how long, and plays what was chosen', () => {
    const { onStart } = sheet();
    expect(screen.getByTestId('gallery-start-count').textContent).toBe('3 pictures, about 15 seconds');
    fireEvent.click(screen.getByTestId('gallery-start-play'));
    expect(onStart).toHaveBeenCalledWith(expect.objectContaining({ source: 'all', order: 'newest', settings: expect.objectContaining({ interval: 5 }) }));
  });

  it('hides a source that holds nothing and the album source when there are no albums', () => {
    sheet({ selectedIds: [] });
    expect(screen.queryByTestId('gallery-start-source-selected')).toBeNull();
    expect(screen.queryByTestId('gallery-start-source-album')).toBeNull();
    expect(screen.getByTestId('gallery-start-source-favourites')).toBeTruthy();
    fireEvent.click(screen.getByTestId('gallery-start-source-favourites'));
    expect(screen.getByTestId('gallery-start-count').textContent).toBe('1 picture, about 5 seconds');
  });

  it('shows the album source with its albums and plays the chosen album', () => {
    const { onStart } = sheet({ albums: [{ id: 'alb1', name: 'Beach days', coverBlob: 'a', pictureIds: ['a', 'b'], createdAt: 1, updatedAt: 1 }] });
    fireEvent.click(screen.getByTestId('gallery-start-source-album'));
    fireEvent.click(screen.getByTestId('gallery-start-album-alb1'));
    fireEvent.click(screen.getByTestId('gallery-start-play'));
    expect(onStart).toHaveBeenCalledWith(expect.objectContaining({ source: 'album', albumId: 'alb1' }));
  });

  it('offers From this picture only when the show started from one', () => {
    sheet();
    expect(screen.queryByTestId('gallery-start-order-from-current')).toBeNull();
    document.body.innerHTML = '';
    const { onStart } = sheet({ fromPicture: { id: 'b', label: 'The two of us' } });
    expect(screen.getByTestId('gallery-start-order-from-current')).toBeTruthy();
    fireEvent.click(screen.getByTestId('gallery-start-order-from-current'));
    fireEvent.click(screen.getByTestId('gallery-start-play'));
    expect(onStart).toHaveBeenCalledWith(expect.objectContaining({ order: 'from-current' }));
  });

  it('moves the time per photo with the slider and says the seconds', () => {
    sheet();
    const slider = screen.getByTestId('gallery-start-interval') as HTMLInputElement;
    fireEvent.change(slider, { target: { value: '30' } });
    expect(screen.getByTestId('gallery-start-interval-label').textContent).toBe('30 seconds');
    expect(slider.min).toBe('2');
    expect(slider.max).toBe('30');
  });

  it('lets a clip play to the end or stop after chosen seconds', () => {
    sheet();
    fireEvent.click(screen.getByTestId('gallery-start-video-after'));
    expect(screen.getByTestId('gallery-start-video-seconds')).toBeTruthy();
    const seconds = screen.getByTestId('gallery-start-video-seconds') as HTMLInputElement;
    fireEvent.change(seconds, { target: { value: '60' } });
    expect(screen.getByTestId('gallery-start-video-seconds-label').textContent).toBe('60 seconds');
    fireEvent.click(screen.getByTestId('gallery-start-video-to-end'));
    expect(screen.queryByTestId('gallery-start-video-seconds')).toBeNull();
  });

  it('keeps only the fade when the device asks for less motion', () => {
    sheet({ reducedMotion: true });
    const slide = screen.getByTestId('gallery-start-transition-slide') as HTMLButtonElement;
    expect(slide.disabled).toBe(true);
    const fade = screen.getByTestId('gallery-start-transition-fade') as HTMLButtonElement;
    expect(fade.disabled).toBe(false);
    expect(screen.getByText('Your phone asks for less motion, so pictures fade.')).toBeTruthy();
  });

  it('closes on Escape and hides the play button when nothing can be played', () => {
    const { onClose } = sheet({ pictures: [] });
    expect(screen.getByTestId('gallery-start-count').textContent).toBe('Nothing to play yet');
    const play = screen.getByTestId('gallery-start-play') as HTMLButtonElement;
    expect(play.disabled).toBe(true);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});