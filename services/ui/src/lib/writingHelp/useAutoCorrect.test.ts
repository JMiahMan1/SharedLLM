import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook } from '@testing-library/react';
import { useAutoCorrect } from './useAutoCorrect';

vi.mock('./index', () => ({
  autoCorrectOn: vi.fn(() => false),
  setAutoCorrectOn: vi.fn(),
  myWords: vi.fn(() => []),
  checkSpelling: vi.fn(),
  spellingOn: vi.fn(),
  setSpellingOn: vi.fn(),
  addMyWord: vi.fn(),
  useTextareaSpelling: vi.fn(),
  useEditorImprove: vi.fn(),
  useAutoCorrect: vi.fn(),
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

function setupEditor(text: string, mistakes: Array<{ word: string; start: number; end: number; instead: string[] }>, cursorOffset: number) {
  const root = document.createElement('div');
  root.tabIndex = 0;
  const textNode = document.createTextNode(text);
  root.appendChild(textNode);
  document.body.appendChild(root);
  root.focus();
  mockedReadEditor.mockReturnValue({
    text,
    nodes: [{ node: textNode, start: 0 }],
    protectedSpans: [],
  });
  mockedCheckSpelling.mockResolvedValue(mistakes);
  mockedRangeOf.mockImplementation((_ : unknown, span: { start: number; end: number }) => {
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
  return { root, textNode, sel };
}

describe('useAutoCorrect', () => {
  const execCommandCalls: string[] = [];
  let realExecCommand: typeof document.execCommand;

  beforeEach(() => {
    vi.resetAllMocks();
    mockedMyWords.mockReturnValue([]);
    execCommandCalls.length = 0;
    realExecCommand = document.execCommand;
    (document as unknown as { execCommand: typeof document.execCommand }).execCommand = vi.fn((cmd: string) => {
      execCommandCalls.push(cmd);
      return true;
    });
  });

  afterEach(() => {
    (document as unknown as { execCommand: typeof document.execCommand }).execCommand = realExecCommand;
    vi.restoreAllMocks();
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

  it('corrects a plain spelling mistake once and writes via execCommand', async () => {
    mockedAutoCorrectOn.mockReturnValue(true);
    const { root } = setupEditor('I recieve it.', [{ word: 'recieve', start: 2, end: 9, instead: ['receive'] }], 13);
    const corrected = vi.fn();
    renderHook(() => useAutoCorrect({ current: root as HTMLElement | null }, true, corrected));
    // Trigger input event so hook schedules check
    root.dispatchEvent(new Event('input', { bubbles: true }));
    await new Promise((r) => setTimeout(r, 700));
    expect(execCommandCalls).toContain('insertText');
    expect(corrected).toHaveBeenCalled();
  });

  it('never corrects a capital word (a name)', async () => {
    mockedAutoCorrectOn.mockReturnValue(true);
    const { root } = setupEditor('Aubreigh came.', [{ word: 'Aubreigh', start: 0, end: 8, instead: ['Aubrey'] }], 14);
    const corrected = vi.fn();
    renderHook(() => useAutoCorrect({ current: root as HTMLElement | null }, true, corrected));
    root.dispatchEvent(new Event('input', { bubbles: true }));
    await new Promise((r) => setTimeout(r, 700));
    expect(execCommandCalls).not.toContain('insertText');
  });

  it('never corrects a number', async () => {
    mockedAutoCorrectOn.mockReturnValue(true);
    // The spelling checker does not flag numbers; hook must not correct them.
    const { root } = setupEditor('Call 1234 now.', [], 14);
    const corrected = vi.fn();
    renderHook(() => useAutoCorrect({ current: root as HTMLElement | null }, true, corrected));
    root.dispatchEvent(new Event('input', { bubbles: true }));
    await new Promise((r) => setTimeout(r, 700));
    expect(execCommandCalls).not.toContain('insertText');
  });

  it('never corrects a link', async () => {
    mockedAutoCorrectOn.mockReturnValue(true);
    // Links are protected spans; the spelling checker does not flag them.
    const { root } = setupEditor('See http://exmaple.com here.', [], 28);
    const corrected = vi.fn();
    renderHook(() => useAutoCorrect({ current: root as HTMLElement | null }, true, corrected));
    root.dispatchEvent(new Event('input', { bubbles: true }));
    await new Promise((r) => setTimeout(r, 700));
    expect(execCommandCalls).not.toContain('insertText');
  });
});
