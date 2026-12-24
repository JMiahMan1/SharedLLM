import { describe, expect, it } from 'vitest';
import {
  estimateShowSeconds,
  formatShowLength,
  loadChoices,
  orderPictures,
  picturesForSource,
  saveChoices,
  sourceCounts,
  surpriseTransition,
} from './slideshowModel';
import { DEFAULT_SLIDESHOW_SETTINGS, type GalleryPicture } from './types';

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

describe('slideshowModel: order', () => {
  const pictures = [
    picture('a', { addedAt: 300 }),
    picture('b', { addedAt: 100, favourited: true, viewCount: 7 }),
    picture('c', { addedAt: 200, viewCount: 9 }),
  ];

  it('plays newest first and oldest first', () => {
    expect(orderPictures(pictures, 'newest').map((p) => p.id)).toEqual(['a', 'c', 'b']);
    expect(orderPictures(pictures, 'oldest').map((p) => p.id)).toEqual(['b', 'c', 'a']);
  });

  it('puts favourites first, then the rest by age', () => {
    expect(orderPictures(pictures, 'favourites-first').map((p) => p.id)).toEqual(['b', 'a', 'c']);
  });

  it('puts the most viewed first', () => {
    expect(orderPictures(pictures, 'most-viewed').map((p) => p.id)).toEqual(['c', 'b', 'a']);
  });

  it('keeps the picture on screen first for from-current, then plays newest first', () => {
    expect(orderPictures(pictures, 'from-current', 'b').map((p) => p.id)).toEqual(['b', 'a', 'c']);
    expect(orderPictures(pictures, 'from-current', 'missing').map((p) => p.id)).toEqual(['a', 'c', 'b']);
  });

  it('deals a repeatable shuffle', () => {
    const makeRandom = () => {
      let step = 0;
      return () => {
        step += 1;
        return (step % 3) / 3;
      };
    };
    const first = orderPictures(pictures, 'shuffled', undefined, makeRandom());
    const again = orderPictures(pictures, 'shuffled', undefined, makeRandom());
    expect(first.map((p) => p.id).sort()).toEqual(['a', 'b', 'c']);
    expect(first.map((p) => p.id)).toEqual(again.map((p) => p.id));
  });

  it('never changes the pictures themselves', () => {
    const copy = [...pictures];
    orderPictures(pictures, 'oldest');
    expect(pictures).toEqual(copy);
  });
});

describe('slideshowModel: length', () => {
  it('counts each photo at its time and a clip at its stop', () => {
    const clips = [picture('a'), picture('v', { isVideo: true, videoDuration: 40 })];
    expect(estimateShowSeconds(clips, DEFAULT_SLIDESHOW_SETTINGS)).toBe(45);
    expect(estimateShowSeconds(clips, { ...DEFAULT_SLIDESHOW_SETTINGS, videoMaxSeconds: 15 })).toBe(20);
  });

  it('says the length in plain words', () => {
    expect(formatShowLength(0)).toBe('no pictures yet');
    expect(formatShowLength(20)).toBe('about 20 seconds');
    expect(formatShowLength(150)).toBe('about 3 minutes');
    expect(formatShowLength(3600)).toBe('about 1 hour');
    expect(formatShowLength(3660)).toBe('about 1 h 1 min');
  });
});

describe('slideshowModel: sources', () => {
  const pictures = [
    picture('a', { favourited: true, addedAt: 10 }),
    picture('b', { addedAt: 2000 }),
    picture('c', { addedAt: 30 }),
  ];

  it('counts every source honestly', () => {
    const counts = sourceCounts(pictures, { selectedIds: ['a', 'c'], currentFilterCount: 2 });
    expect(counts.all).toBe(3);
    expect(counts.favourites).toBe(1);
    expect(counts['current-filter']).toBe(2);
    expect(counts.selected).toBe(2);
  });

  it('plays only what a source names', () => {
    expect(picturesForSource(pictures, 'favourites', {}).map((p) => p.id)).toEqual(['a']);
    expect(picturesForSource(pictures, 'selected', { selectedIds: ['b'] }).map((p) => p.id)).toEqual(['b']);
    expect(
      picturesForSource(pictures, 'date-range', { dateRange: { from: 0, to: 100 } }).map((p) => p.id),
    ).toEqual(['a', 'c']);
    expect(picturesForSource(pictures, 'all', {}).length).toBe(3);
  });
});

describe('slideshowModel: surprise', () => {
  it('picks a real transition, the same every time', () => {
    const pick = surpriseTransition('some-picture');
    expect(pick).toBe(surpriseTransition('some-picture'));
    expect(['fade', 'kenburns', 'slide', 'page-turn']).toContain(pick);
  });
});

describe('slideshowModel: remembered choices', () => {
  it('remembers and gives back the choices', () => {
    saveChoices('test-slideshow-choices', { source: 'favourites', order: 'oldest', settings: { ...DEFAULT_SLIDESHOW_SETTINGS, interval: 9 } });
    const choices = loadChoices('test-slideshow-choices');
    expect(choices?.source).toBe('favourites');
    expect(choices?.order).toBe('oldest');
    expect(choices?.settings.interval).toBe(9);
    window.localStorage.removeItem('test-slideshow-choices');
  });

  it('answers null for nothing remembered or nonsense', () => {
    window.localStorage.setItem('test-slideshow-choices', '{broken');
    expect(loadChoices('test-slideshow-choices')).toBeNull();
    window.localStorage.setItem('test-slideshow-choices', JSON.stringify({ source: 'favourites', order: 'oldest', settings: { interval: 4000 } }));
    const choices = loadChoices('test-slideshow-choices');
    expect(choices?.settings.interval).toBe(DEFAULT_SLIDESHOW_SETTINGS.interval);
    window.localStorage.removeItem('test-slideshow-choices');
  });
});