import { describe, expect, it } from 'vitest';
import { PARTS, TRACKS, clock, freshTrack, orderLine, peaks, songLine, songName } from './songs';

describe('songs', () => {
  it('names a song after its file', () => {
    expect(songName('assets/coming-home--second_version.wav')).toBe('Coming home second version');
  });

  it('says how long, which key and how fast', () => {
    expect(clock(224.6)).toBe('3:44');
    expect(songLine({ path: 'assets/a.wav', details: { duration_s: 65, key: 'D major', bpm: 86 } } as never)).toBe('1:05 | D major | 86 beats a minute | WAV');
    expect(songLine({ path: 'assets/a.mp3' } as never)).toBe('MP3');
  });

  it('says where an order is, and why one failed', () => {
    expect(orderLine({ status: 'queued', position: 3 } as never)).toBe('Waiting, 2 before it');
    expect(orderLine({ status: 'queued', position: 1 } as never)).toBe('Up next');
    expect(orderLine({ status: 'running' } as never)).toBe('Being made now');
    expect(orderLine({ status: 'error', error: 'no words' } as never)).toBe('no words');
  });

  it('draws silence flat and the loudest place full', () => {
    const sound = new Float32Array(1600);
    sound.fill(0.25, 800);
    expect(peaks(sound, 2)).toEqual([0, 1]);
    expect(peaks(new Float32Array(0), 3)).toEqual([0, 0, 0]);
  });

  it('starts a track on the mixing desk without changing it', () => {
    expect(freshTrack('a.wav')).toMatchObject({ path: 'a.wav', gain_db: 0, tempo: 1, semitones: 0 });
  });

  it('offers everything but the voices only for taking a song apart', () => {
    expect(PARTS.map((part) => part.id)).toContain('instruments');
    expect(TRACKS.map((track) => track.id)).not.toContain('instruments');
  });
});
