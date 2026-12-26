import { describe, expect, it } from 'vitest';
import { addNote, changeNote, chordTones, chordsOf, noteLength, notesOfBar, pitchName, sheetChanges, type Score } from './sheets';

const score: Score = {
  title: 'Home', key: 'G', bpm: 82, names: ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B'], starts: [0, 16, 32],
  changes: [[[0, 7, ''], [2, 4, 'm7']], []], sections: { 0: 'Verse 1' },
  notes: [{ start: 0, stop: 4, pitch: 60, text: 'I', word: 0 }, { start: 4, stop: 8, pitch: 62, text: 'took', word: 1 }, { start: 14, stop: 18, pitch: 64, text: 'my', word: 2 }],
};
const now = { title: 'Home', bpm: 82, transpose: 0, chords: {}, sections: {}, notes: score.notes };

describe('sheet music', () => {
  it('names chords, notes and lengths', () => {
    expect(chordsOf(score, 0)).toBe('G Em7');
    expect(chordsOf(score, 1)).toBe('');
    expect(pitchName(score, 60)).toBe('C4');
    expect([1, 2, 4, 6, 8].map(noteLength)).toEqual(['1/4 beat', '1/2 beat', '1 beat', '1 1/2 beats', '2 beats']);
    expect(notesOfBar(score, score.notes, 0)).toHaveLength(3);
    expect(notesOfBar(score, score.notes, 1)).toHaveLength(0);
  });

  it('never lets two notes sound at once or leave the song', () => {
    expect(changeNote(score.notes, 0, 'longer', 32)).toBeNull();
    expect(changeNote(score.notes, 0, 'earlier', 32)).toBeNull();
    expect(changeNote(score.notes, 0, 'higher', 32)?.[0].pitch).toBe(61);
    expect(changeNote(score.notes, 1, 'later', 32)?.[1]).toMatchObject({ start: 5, stop: 9 });
    expect(changeNote([{ start: 0, stop: 1, pitch: 60 }], 0, 'shorter', 32)).toBeNull();
    expect(changeNote([{ start: 28, stop: 32, pitch: 60 }], 0, 'longer', 32)).toBeNull();
  });

  it('puts one more note into free room only', () => {
    expect(addNote(score, score.notes, 0)?.[2]).toEqual({ start: 8, stop: 12, pitch: 62, text: '', word: null });
    expect(addNote(score, score.notes, 1)?.[3]).toMatchObject({ start: 18, stop: 22 });
    expect(addNote(score, [], 1)?.[0]).toMatchObject({ start: 16, stop: 20, pitch: 60 });
    expect(addNote(score, [{ start: 10, stop: 40, pitch: 60 }], 1)).toBeNull();
  });

  it('sends only what is different, with bars counted from 1', () => {
    expect(sheetChanges(score, now)).toEqual({});
    expect(sheetChanges(score, { ...now, chords: { 0: 'G Em7', 1: ' Am ' }, sections: { 0: 'Verse 1', 1: 'Chorus' }, transpose: -2, bpm: 90 }))
      .toEqual({ bars: { 2: 'Am' }, sections: { 2: 'Chorus' }, transpose: -2, bpm: 90 });
    expect(sheetChanges(score, { ...now, chords: { 0: '' } })).toEqual({ bars: { 1: '' } });
    expect(sheetChanges(score, { ...now, notes: [{ start: 0, stop: 2, pitch: 60, text: ' ' }] }).notes).toEqual([{ start: 0, stop: 2, pitch: 60, text: null, word: null }]);
  });

  it('knows the notes of a chord', () => {
    expect(chordTones('C')).toEqual([48, 52, 55]);
    expect(chordTones('Em7')).toEqual([52, 55, 59, 62]);
    expect(chordTones('Cmaj7')).toEqual([48, 52, 55, 59]);
    expect(chordTones('Bb')).toEqual([58, 62, 65]);
    expect(chordTones('Csus2')).toEqual([48, 50, 55]);
    expect(chordTones('what')).toEqual([]);
  });
});
