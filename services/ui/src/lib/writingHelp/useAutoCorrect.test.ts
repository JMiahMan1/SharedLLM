import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { useAutoCorrect } from './useAutoCorrect';

vi.mock('./index', () => ({
  autoCorrectOn: vi.fn(() => false),
  setAutoCorrectOn: vi.fn(),
  myWords: vi.fn(() => []),
  checkSpelling: vi.fn(),
}));

vi.mock('./editorText', () => ({
  readEditor: vi.fn(),
  rangeOf: vi.fn(),
  place: vi.fn(),
}));

import { checkSpelling, autoCorrectOn, myWords } from './index';
import { readEditor, rangeOf, place } from './editorText';

const mockedCheckSpelling = vi.mocked(checkSpelling);
const mockedReadEditor = vi.mocked(readEditor);
const mockedRangeOf = vi.mocked(rangeOf);
const mockedPlace = vi.mocked(place);
const mockedAutoCorrectOn = vi.mocked(autoCorrectOn);
const mockedMyWords = vi.mocked(myWords);

function makeRange(text: string): Range {
  return {
    toString: () => text,
  } as unknown as Range;
}

type Setup = { root: HTMLDivElement; textNode: Text; getExecCalls: () => string[][] };

function setupEditor(
  text: string,
  mistakes: Array<{ word: string; start: number; end: number; instead: string[] }>,
  cursorOffset: number,
  protectedSpans: Array<{ start: number; end: number }> = [],
): Setup {
  const root = document.createElement('div');
  root.tabIndex = 0;
  const textNode = document.createTextNode(text);
  root.appendChild(textNode);
  document.body.appendChild(root);
  root.focus();
  mockedReadEditor.mockReturnValue({
    text,
    nodes: [{ node: textNode, start: 0 }],
    protectedSpans,
  });
  mockedCheckSpelling.mockResolvedValue(mistakes);
  mockedRangeOf.mockImplementation((_: unknown, span: { start: number; end: number }) => {
    const m = mistakes.find((one) => one.start === span.start && one.end === span.end);
    if (!m) return null;
    return makeRange(m.word);
  });
  mockedPlace.mockReturnValue({ node: textNode, offset: cursorOffset });

  const range = {
    startContainer: textNode,
    endContainer: textNode,
    startOffset: cursorOffset,
    endOffset: cursorOffset,
    collapsed: true,
  } as unknown as Range;
  const sel = {
    rangeCount: 1,
    getRangeAt: () => range,
    removeAllRanges: vi.fn(),
    addRange: vi.fn(),
  } as unknown as Selection;
  vi.spyOn(window, 'getSelection').mockReturnValue(sel);

  const execCalls: string[][] = [];
  (document as unknown as { execCommand: (...args: string[]) => boolean }).execCommand = vi.fn((...args: string[]) => {
    execCalls.push(args);
    return true;
  });
  return { root, textNode, getExecCalls: () => execCalls };
}

describe('useAutoCorrect', () => {
  let realExecCommand: typeof document.execCommand;

  beforeEach(() => {
    vi.useFakeTimers();
    mockedAutoCorrectOn.mockReturnValue(false);
    mockedMyWords.mockReturnValue([]);
    mockedCheckSpelling.mockReset();
    mockedReadEditor.mockReset();
    mockedRangeOf.mockReset();
    mockedPlace.mockReset();
    realExecCommand = document.execCommand;
  });

  afterEach(() => {
    (document as unknown as { execCommand: typeof document.execCommand }).execCommand = realExecCommand;
    vi.useRealTimers();
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('is off by default', () => {
    mockedAutoCorrectOn.mockReturnValue(false);
    const root = document.createElement('div');
    const { result } = renderHook(() => useAutoCorrect({ current: root as HTMLElement | null }, true, vi.fn()));
    expect(result.current.on).toBe(false);
    expect(result.current.available).toBe(true);
  });

  it('is available when the editor is a plain div', () => {
    const root = document.createElement('div');
    const { result } = renderHook(() => useAutoCorrect({ current: root as HTMLElement | null }, true, vi.fn()));
    expect(result.current.available).toBe(true);
  });

  it('is not available for an input', () => {
    const root = document.createElement('input');
    const { result } = renderHook(() => useAutoCorrect({ current: root as HTMLInputElement | null }, true, vi.fn()));
    expect(result.current.available).toBe(false);
  });

  it('is not available for a textarea', () => {
    const root = document.createElement('textarea');
    const { result } = renderHook(() => useAutoCorrect({ current: root as HTMLTextAreaElement | null }, true, vi.fn()));
    expect(result.current.available).toBe(false);
  });

  it('corrects a plain spelling mistake once and writes the correction via execCommand', async () => {
    mockedAutoCorrectOn.mockReturnValue(true);
    const { root, getExecCalls } = setupEditor('I recieve it.', [{ word: 'recieve', start: 2, end: 9, instead: ['receive'] }], 13);
    const corrected = vi.fn();
    renderHook(() => useAutoCorrect({ current: root as HTMLElement | null }, true, corrected));

    await act(async () => {
      root.dispatchEvent(new Event('input', { bubbles: true }));
      await vi.advanceTimersByTimeAsync(600);
    });

    const insertCalls = getExecCalls().filter((c) => c[0] === 'insertText');
    expect(insertCalls).toHaveLength(1);
    expect(insertCalls[0]).toEqual(['insertText', false, 'receive']);
    expect(corrected).toHaveBeenCalledTimes(1);
    // Surrounding text node was not mutated by the hook itself (correction is via execCommand only).
    expect(root.textContent).toBe('I recieve it.');
  });

  it('never corrects a capital word (a name)', async () => {
    mockedAutoCorrectOn.mockReturnValue(true);
    const { root, getExecCalls } = setupEditor('Aubreigh came.', [{ word: 'Aubreigh', start: 0, end: 8, instead: ['Aubrey'] }], 14);
    const corrected = vi.fn();
    renderHook(() => useAutoCorrect({ current: root as HTMLElement | null }, true, corrected));

    await act(async () => {
      root.dispatchEvent(new Event('input', { bubbles: true }));
      await vi.advanceTimersByTimeAsync(600);
    });

    expect(getExecCalls().filter((c) => c[0] === 'insertText')).toHaveLength(0);
    expect(corrected).not.toHaveBeenCalled();
  });

  it('never corrects a number', async () => {
    mockedAutoCorrectOn.mockReturnValue(true);
    // The checker flags the number, but the hook must not correct it.
    const { root, getExecCalls } = setupEditor('Call 1234 now.', [{ word: '1234', start: 5, end: 9, instead: ['1235'] }], 14);
    const corrected = vi.fn();
    renderHook(() => useAutoCorrect({ current: root as HTMLElement | null }, true, corrected));

    await act(async () => {
      root.dispatchEvent(new Event('input', { bubbles: true }));
      await vi.advanceTimersByTimeAsync(600);
    });

    expect(getExecCalls().filter((c) => c[0] === 'insertText')).toHaveLength(0);
    expect(corrected).not.toHaveBeenCalled();
  });

  it('never corrects a link', async () => {
    mockedAutoCorrectOn.mockReturnValue(true);
    // The checker flags the link, but it is a protected span so the hook must not correct it.
    const { root, getExecCalls } = setupEditor(
      'See http://exmaple.com here.',
      [{ word: 'http://exmaple.com', start: 4, end: 22, instead: ['http://example.com'] }],
      28,
      [{ start: 4, end: 22 }],
    );
    const corrected = vi.fn();
    renderHook(() => useAutoCorrect({ current: root as HTMLElement | null }, true, corrected));

    await act(async () => {
      root.dispatchEvent(new Event('input', { bubbles: true }));
      await vi.advanceTimersByTimeAsync(600);
    });

    expect(getExecCalls().filter((c) => c[0] === 'insertText')).toHaveLength(0);
    expect(corrected).not.toHaveBeenCalled();
  });
});
