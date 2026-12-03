import { describe, it, expect, beforeEach, vi } from 'vitest';
import {
  EMPTY_NOTES_INDEX,
  TRASH_PREFIX,
  archivedPathFor,
  arrangeNotes,
  hasStoredHeader,
  clearLegacyMeta,
  extractTags,
  forgetIndexEntry,
  forgetNoteMeta,
  getNoteMeta,
  hasTag,
  indexEntry,
  placeReminderText,
  isArchivedPath,
  isTrashedPath,
  matchesNoteQuery,
  mergeLegacyMeta,
  noteKind,
  notePreview,
  noteSizeLabel,
  parseChecklist,
  parseNoteQuery,
  parseNotesIndex,
  readNoteMetaMap,
  readNotesLayout,
  readNotesSnapshot,
  setIndexEntry,
  setNoteMeta,
  sortNotes,
  sortNotesByIndex,
  topTags,
  writeNotesLayout,
  writeNotesSnapshot,
} from '../lib/notesMeta';

describe('notesMeta', () => {
  beforeEach(() => localStorage.clear());

  it('parses checklist items in both states', () => {
    const items = parseChecklist('- [ ] milk\n- [x] eggs\nplain line');
    expect(items).toEqual([
      { text: 'milk', checked: false },
      { text: 'eggs', checked: true },
    ]);
  });

  it('strips the stored header from previews', () => {
    const preview = notePreview('# My note\nCategory: Notes\n\nBody text here');
    expect(preview).toBe('Body text here');
  });

  it('truncates long previews', () => {
    const preview = notePreview('x'.repeat(500), 10);
    expect(preview).toBe('xxxxxxxxxx...');
  });

  it('persists pin and colour per note', () => {
    setNoteMeta('Notes/a.md', { pinned: true, color: 'rose' });
    expect(getNoteMeta('Notes/a.md')).toMatchObject({ pinned: true, color: 'rose' });
    forgetNoteMeta('Notes/a.md');
    expect(getNoteMeta('Notes/a.md')).toEqual({});
  });

  it('sorts pinned notes first', () => {
    const notes = [
      { title: 'B', path: 'Notes/b.md' },
      { title: 'A', path: 'Notes/a.md' },
    ];
    setNoteMeta('Notes/b.md', { pinned: true });
    expect(sortNotes(notes).map((n) => n.title)).toEqual(['B', 'A']);
  });

  it('sorts from a metadata map read once', () => {
    const notes = [
      { title: 'B', path: 'Notes/b.md' },
      { title: 'A', path: 'Notes/a.md' },
    ];
    setNoteMeta('Notes/a.md', { pinned: true, color: 'sky' });
    const meta = readNoteMetaMap();
    expect(meta['Notes/a.md']).toEqual({ pinned: true, color: 'sky' });
    expect(sortNotes(notes, meta).map((n) => n.title)).toEqual(['A', 'B']);
  });

  it('parses the server index from an object or JSON text and rejects junk', () => {
    const index = { version: 1, notes: { 'Notes/a.md': { pinned: true } } };
    expect(parseNotesIndex(index)).toEqual(index);
    expect(parseNotesIndex(JSON.stringify(index))).toEqual(index);
    expect(parseNotesIndex('not json')).toBeNull();
    expect(parseNotesIndex({ version: 1, notes: [] })).toBeNull();
  });

  it('keeps entries only while they carry a pin, colour or origin', () => {
    const index = setIndexEntry(EMPTY_NOTES_INDEX, 'Notes/a.md', { pinned: true, color: 'rose' });
    expect(indexEntry(index, 'Notes/a.md')).toMatchObject({ pinned: true, color: 'rose' });

    const cleared = setIndexEntry(index, 'Notes/a.md', { pinned: false, color: 'default' });
    expect(cleared.notes['Notes/a.md']).toBeUndefined();

    const archived = setIndexEntry(cleared, 'Notes/a.md', { previousPath: 'Notes/a.md' });
    expect(indexEntry(archived, 'Notes/a.md')?.previousPath).toBe('Notes/a.md');
    expect(forgetIndexEntry(archived, 'Notes/a.md').notes['Notes/a.md']).toBeUndefined();
  });

  it('recognises archive and trash paths and targets their folders', () => {
    expect(archivedPathFor('Notes/Trip ideas.md')).toBe('Notes/Archive/Trip ideas.md');
    expect(archivedPathFor('Notes/Work/Plan.md')).toBe('Notes/Archive/Work/Plan.md');
    expect(archivedPathFor('Notes/Archive/Trip ideas.md')).toBe('Notes/Archive/Trip ideas.md');
    expect(archivedPathFor('Notes/Trip ideas.md', TRASH_PREFIX)).toBe('Notes/Trash/Trip ideas.md');
    expect(isArchivedPath('Notes/Archive/Trip ideas.md')).toBe(true);
    expect(isTrashedPath('Notes/Trash/Trip ideas.md')).toBe(true);
    expect(isArchivedPath('Notes/Trip ideas.md')).toBe(false);
  });

  it('migrates the on-device pins into the server index exactly once', () => {
    setNoteMeta('Notes/a.md', { pinned: true, color: 'amber' });
    setNoteMeta('Notes/b.md', { pinned: true });
    const notes = [
      { title: 'A', path: 'Notes/a.md' },
      { title: 'B', path: 'Notes/b.md' },
      { title: 'C', path: 'Notes/c.md' },
    ];
    const merged = mergeLegacyMeta(
      { version: 1, notes: { 'Notes/a.md': { color: 'sky' } } },
      notes,
    );
    // An entry already in the index wins; the other local pin is preserved.
    expect(merged.notes['Notes/a.md']).toEqual({ color: 'sky' });
    expect(merged.notes['Notes/b.md']).toEqual({ pinned: true });
    expect(merged.notes['Notes/c.md']).toBeUndefined();

    clearLegacyMeta();
    expect(localStorage.getItem('jarvis_notes_meta_v1')).toBeNull();
  });

  it('sorts the server index with pinned notes first', () => {
    const notes = [
      { title: 'B', path: 'Notes/b.md' },
      { title: 'A', path: 'Notes/a.md' },
    ];
    const index = setIndexEntry(EMPTY_NOTES_INDEX, 'Notes/b.md', { pinned: true });
    expect(sortNotesByIndex(notes, index).map((n) => n.title)).toEqual(['B', 'A']);
  });

  it('reads inline #labels, lowercased and deduped', () => {
    expect(extractTags('# Trip\n\nVisit #Sedona, #sedona and (C#) code')).toEqual(['sedona']);
    expect(extractTags(undefined)).toEqual([]);
    expect(hasTag('- [ ] milk #groceries', 'GROCERIES')).toBe(true);
  });

  it('tells checklists from prose', () => {
    expect(noteKind('- [ ] milk')).toBe('list');
    expect(noteKind('just words')).toBe('note');
    expect(noteKind(undefined)).toBe('note');
  });

  it('shows a note\'s size as a card reads it, never as NaN KB', () => {
    expect(noteSizeLabel(2048)).toBe('2 KB');
    expect(noteSizeLabel(1024)).toBe('1 KB');
    expect(noteSizeLabel(10)).toBe('1 KB'); // a short note still says 1 KB, not 0
    expect(noteSizeLabel(undefined)).toBe('');
    expect(noteSizeLabel(NaN)).toBe('');
    expect(noteSizeLabel(0)).toBe('');
    expect(noteSizeLabel(-5)).toBe('');
  });

  it('parses Keep-style search operators', () => {
    expect(parseNoteQuery('tag:Travel label:food colour:rose type:list beach')).toEqual({
      text: 'beach',
      tags: ['travel', 'food'],
      colors: ['rose'],
      kinds: ['list'],
    });
  });

  it('matches notes on labels, colour, kind and text', () => {
    const note = { title: 'Packing' };
    const content = '# Packing\nCategory: Notes\n\n- [ ] socks #travel';
    expect(matchesNoteQuery(note, content, parseNoteQuery('tag:travel'), 'sky')).toBe(true);
    expect(matchesNoteQuery(note, content, parseNoteQuery('type:list'), 'sky')).toBe(true);
    expect(matchesNoteQuery(note, content, parseNoteQuery('type:note'), 'sky')).toBe(false);
    expect(matchesNoteQuery(note, content, parseNoteQuery('colour:sky'), 'sky')).toBe(true);
    expect(matchesNoteQuery(note, content, parseNoteQuery('colour:rose'), 'sky')).toBe(false);
    expect(matchesNoteQuery(note, content, parseNoteQuery('socks'), 'sky')).toBe(true);
    expect(matchesNoteQuery(note, content, parseNoteQuery('umbrella'), 'sky')).toBe(false);
  });

  it('counts labels per shelf, most used first', () => {
    const notes = [{ path: 'a' }, { path: 'b' }];
    const contents = { a: '#x #y', b: '#x' };
    expect(topTags(notes, contents)).toEqual([
      { tag: 'x', count: 2 },
      { tag: 'y', count: 1 },
    ]);
  });

  it('keeps a visit in a snapshot for the next visit to paint', () => {
    const index = setIndexEntry(EMPTY_NOTES_INDEX, 'Notes/A.md', { pinned: true });
    writeNotesSnapshot('me', [{ title: 'A', path: 'Notes/A.md', content: '# A\nCategory: Notes\n\nbody' }], index);

    const snapshot = readNotesSnapshot('me');
    expect(snapshot).not.toBeNull();
    expect(snapshot?.notes).toHaveLength(1);
    expect(indexEntry(snapshot?.index, 'Notes/A.md').pinned).toBe(true);
    expect(typeof snapshot?.savedAt).toBe('number');
    // The admin "send as" switch keeps its own snapshot.
    expect(readNotesSnapshot('admin')).toBeNull();
  });

  it('ignores a corrupt snapshot', () => {
    localStorage.setItem('jarvis_notes_snapshot_v1:me', '{oops');
    expect(readNotesSnapshot('me')).toBeNull();
    localStorage.setItem(
      'jarvis_notes_snapshot_v1:me',
      JSON.stringify({ savedAt: 1, notes: [], index: { version: 1, notes: [] } }),
    );
    expect(readNotesSnapshot('me')).toBeNull();
  });

  it('drops the note bodies when storage is full', () => {
    const setItem = vi.spyOn(localStorage, 'setItem');
    setItem.mockImplementationOnce(() => {
      throw new Error('quota');
    });
    writeNotesSnapshot('me', [{ title: 'A', path: 'Notes/A.md', content: 'big' }], EMPTY_NOTES_INDEX);
    setItem.mockRestore();

    const snapshot = readNotesSnapshot('me');
    expect(snapshot?.notes).toEqual([{ title: 'A', path: 'Notes/A.md' }]);
  });

  it('keeps a valid reminder in the index and drops a malformed one', () => {
    const parsed = parseNotesIndex({
      version: 1,
      notes: {
        'Notes/A.md': { reminder: { at: '2099-01-01T09:00:00+00:00', timerId: 't1' } },
        'Notes/B.md': { pinned: true, reminder: { at: 'soon', timerId: 't2' } },
      },
    });
    expect(parsed?.notes['Notes/A.md']).toEqual({ reminder: { at: '2099-01-01T09:00:00+00:00', timerId: 't1' } });
    expect(parsed?.notes['Notes/B.md']).toEqual({ pinned: true });

    // Clearing the only thing an entry held drops the entry.
    const cleared = setIndexEntry(parsed!, 'Notes/A.md', { reminder: undefined });
    expect(cleared.notes['Notes/A.md']).toBeUndefined();
  });

  it('keeps a valid place reminder and drops one with an unknown movement', () => {
    const place = { id: 'p1', zone: 'zone.home', zoneName: 'Home', on: 'arrive' };
    const parsed = parseNotesIndex({
      version: 1,
      notes: {
        'Notes/A.md': { placeReminder: place },
        'Notes/B.md': { pinned: true, placeReminder: { ...place, on: 'nearby' } },
      },
    });
    expect(parsed?.notes['Notes/A.md']).toEqual({ placeReminder: place });
    expect(parsed?.notes['Notes/B.md']).toEqual({ pinned: true });
    expect(placeReminderText({ ...place, on: 'leave' } as const)).toBe('Leaving Home');
    expect(setIndexEntry(parsed!, 'Notes/A.md', { placeReminder: undefined }).notes['Notes/A.md']).toBeUndefined();
  });

  it('remembers the shelf layout and falls back to grid when storage fails', () => {
    expect(readNotesLayout()).toBe('grid');
    writeNotesLayout('list');
    expect(readNotesLayout()).toBe('list');

    const get = vi.spyOn(localStorage, 'getItem').mockImplementation(() => {
      throw new Error('SecurityError');
    });
    const set = vi.spyOn(localStorage, 'setItem').mockImplementation(() => {
      throw new Error('SecurityError');
    });
    expect(readNotesLayout()).toBe('grid');
    expect(() => writeNotesLayout('grid')).not.toThrow();
    get.mockRestore();
    set.mockRestore();
  });
});

describe('arranging the shelf', () => {
  const notes = ['A', 'B', 'C', 'D'].map((t) => ({ title: t, path: `Notes/${t}.md` }));
  const paths = (list: { path: string }[]) => list.map((n) => n.path.slice(6, 7)).join('');

  it('keeps pins first, new notes next, then the arranged order', () => {
    let index = arrangeNotes(EMPTY_NOTES_INDEX, notes.map((n) => n.path), 'Notes/D.md', 'Notes/A.md');
    expect(paths(sortNotesByIndex(notes, index))).toBe('DABC');
    // A note arranged later comes after; a new one (no order yet) comes first.
    const withNew = [...notes, { title: 'E', path: 'Notes/E.md' }];
    expect(paths(sortNotesByIndex(withNew, index))).toBe('EDABC');
    index = setIndexEntry(index, 'Notes/C.md', { pinned: true });
    expect(paths(sortNotesByIndex(notes, index))).toBe('CDAB');
  });

  it('drops a card after the one it was dragged down onto', () => {
    const index = arrangeNotes(EMPTY_NOTES_INDEX, notes.map((n) => n.path), 'Notes/A.md', 'Notes/C.md');
    expect(paths(sortNotesByIndex(notes, index))).toBe('BCAD');
  });

  it('survives a reload of the index', () => {
    const index = arrangeNotes(EMPTY_NOTES_INDEX, notes.map((n) => n.path), 'Notes/D.md', 'Notes/A.md');
    expect(parseNotesIndex(JSON.parse(JSON.stringify(index)))).toEqual(index);
  });
});

describe('the Jarvis header', () => {
  it('is told apart from a note written in Nextcloud Notes', () => {
    expect(hasStoredHeader('# Plan\nCategory: Notes\n\nbody')).toBe(true);
    expect(hasStoredHeader('Plan\n\n  indented line')).toBe(false);
    expect(hasStoredHeader('# Plan\n\nno category line')).toBe(false);
  });
});
