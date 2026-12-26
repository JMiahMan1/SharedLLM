import { expect, it } from 'vitest';
import { changedFiles } from './gitChanges';

it('says what happened to each file in words', () => {
  expect(changedFiles(['## main...origin/main', ' M a.md', '?? songs/new verse.txt', 'A  b.csv', ' D old.py', 'R  x.md -> y.md', 'UU both.md', ''])).toEqual([
    { path: 'a.md', what: 'Changed' },
    { path: 'songs/new verse.txt', what: 'New' },
    { path: 'b.csv', what: 'New' },
    { path: 'old.py', what: 'Deleted' },
    { path: 'y.md', what: 'Renamed' },
    { path: 'both.md', what: 'Conflict' },
  ]);
  expect(changedFiles(undefined)).toEqual([]);
});
