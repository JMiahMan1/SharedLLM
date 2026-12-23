import { describe, it, expect } from 'vitest';
import { computeLineDiff, type DiffRow } from './diffUtils';

describe('computeLineDiff', () => {
  it('computes basic diff correctly', () => {
    const oldText = 'line 1\nline 2\nline 3';
    const newText = 'line 1\nline 2 modified\nline 3';

    const diff = computeLineDiff(oldText, newText);

    expect(diff.length).toBeGreaterThan(0);
    const contextLines = diff.filter(r => r.type === 'context');
    expect(contextLines.length).toBeGreaterThan(0);
    const addedLines = diff.filter(r => r.type === 'add');
    const deletedLines = diff.filter(r => r.type === 'del');
    expect(addedLines.length + deletedLines.length).toBeGreaterThan(0);
  });

  it('handles empty strings', () => {
    const diff = computeLineDiff('', '');
    // The implementation adds a context line for the empty line
    expect(diff.length).toBe(1);
    expect(diff[0].type).toBe('context');
    expect(diff[0].old).toBe(1);
    expect(diff[0].new).toBe(1);
    expect(diff[0].text).toBe('');
  });

  it('handles only additions', () => {
    const diff = computeLineDiff('', 'new line 1\nnew line 2');
    // Empty old text means all lines are additions
    const addLines = diff.filter(r => r.type === 'add');
    expect(addLines.length).toBe(2);
    expect(addLines[0].old).toBeNull();
    expect(addLines[0].new).toBe(1);
  });

  it('handles only deletions', () => {
    const diff = computeLineDiff('old line 1\nold line 2', '');
    // Empty new text means all lines are deletions
    const delLines = diff.filter(r => r.type === 'del');
    expect(delLines.length).toBe(2);
    expect(delLines[0].old).toBe(1);
    expect(delLines[0].new).toBeNull();
  });

  it('preserves line numbers correctly', () => {
    const oldText = 'a\nb\nc';
    const newText = 'a\nx\nc';

    const diff = computeLineDiff(oldText, newText);

    const aLine = diff.find(r => r.text === 'a');
    expect(aLine?.type).toBe('context');
    expect(aLine?.old).toBe(1);
    expect(aLine?.new).toBe(1);

    const bLine = diff.find(r => r.text === 'b');
    expect(bLine?.type).toBe('del');
    expect(bLine?.old).toBe(2);
    expect(bLine?.new).toBeNull();

    const xLine = diff.find(r => r.text === 'x');
    expect(xLine?.type).toBe('add');
    expect(xLine?.old).toBeNull();
    expect(xLine?.new).toBe(2);

    const cLine = diff.find(r => r.text === 'c');
    expect(cLine?.type).toBe('context');
    expect(cLine?.old).toBe(3);
    expect(cLine?.new).toBe(3);
  });

  it('handles large middle sections efficiently', () => {
    const oldText = 'prefix\n' + 'old '.repeat(3000) + '\nsuffix';
    const newText = 'prefix\n' + 'new '.repeat(3000) + '\nsuffix';

    const diff = computeLineDiff(oldText, newText);
    // Should fall back to showing whole middle as delete + add
    const delCount = diff.filter(r => r.type === 'del').length;
    const addCount = diff.filter(r => r.type === 'add').length;
    expect(delCount).toBeGreaterThan(0);
    expect(addCount).toBeGreaterThan(0);
  });

  it('handles single line changes', () => {
    const oldText = 'single line';
    const newText = 'modified line';

    const diff = computeLineDiff(oldText, newText);

    expect(diff.length).toBe(2);
    expect(diff[0].type).toBe('del');
    expect(diff[0].old).toBe(1);
    expect(diff[1].type).toBe('add');
    expect(diff[1].new).toBe(1);
  });

  it('handles multiple hunks', () => {
    const oldText = 'a\nb\nc\nd\ne';
    const newText = 'a\nx\nc\ny\ne';

    const diff = computeLineDiff(oldText, newText);

    // Should have context, del, add, context, del, add, context
    const contextLines = diff.filter(r => r.type === 'context');
    const delLines = diff.filter(r => r.type === 'del');
    const addLines = diff.filter(r => r.type === 'add');

    expect(contextLines.length).toBe(3); // a, c, e
    expect(delLines.length).toBe(2); // b, d
    expect(addLines.length).toBe(2); // x, y
  });
});
