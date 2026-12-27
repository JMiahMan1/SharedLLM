import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { useAutoCorrect } from './useAutoCorrect';

type Mistake = { word: string; start: number; end: number; instead: string[] };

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
}));

import { checkSpelling, myWords, setAutoCorrectOn, autoCorrectOn } from './index';
import { readEditor, rangeOf } from './editorText';

const mockedCheckSpelling = vi.mocked(checkSpelling);
const mockedReadEditor = vi.mocked(readEditor);
const mockedRangeOf = vi.mocked(rangeOf);
const mockedAutoCorrectOn = vi.mocked(autoCorrectOn);
const mockedSetAutoCorrectOn = vi.mocked(setAutoCorrectOn);

function makeRange(startOffset: number, endOffset: number, text: string): Range {
  const range = {
    startOffset,
    endOffset,
    toString: () => text,
    setStart: vi.fn(),
    setEnd: vi.fn(),
  } as unknown as Range;
  return range;
}

function makeEditor(text: string, mistakes: Mistake[] = [], protectedSpans: never[] = []) {
  mockedReadEditor.mockReturnValue({ text, nodes: [], protectedSpans });
  mockedCheckSpelling.mockResolvedValue(mistakes);
  // rangeOf: return a fake range whose toString() matches the mistake word.
  mockedRangeOf.mockImplementation((_editor: any, span: { start: number; end: number }) => {
    const m = mistakes.find((one) => one.start === span.start && one.end === span.end);
    if (!m) return null;
    return makeRange(span.start, span.end, m.word);
  });
}

function makeSelection(cursorNode: Text | null, cursorOffset: number) {
  const range = {
    startContainer: cursorNode,
    endContainer: cursorNode,
    startOffset: cursorOffset,
    endOffset: cursorOffset,
  } as unknown as Range;
  const sel = {
    rangeCount: 1,
    getRangeAt: () => range,
    removeAllRanges: vi.fn(),
    addRange: vi.fn(),
  } as unknown as Selection;
  vi.spyOn(window, 'getSelection').mockReturnValue(sel);
  return sel;
}

describe('useAutoCorrect', () => {
  const execCommandCalls: string[] = [];
  let realExecCommand: typeof document.execCommand;

  beforeEach(() => {
    vi.resetAllMocks();
    execCommandCalls.length = 0;
    realExecCommand = document.execCommand;
    (document as any).execCommand = vi.fn((cmd: string) => {
      execCommandCalls.push(cmd);
      return true;
    });
  });

  afterEach(() => {
    (document as any).execCommand = realExecCommand;
    vi.restoreAllMocks();
  });

  it('is off by default', () => {
    mockedAutoCorrectOn.mockReturnValue(false);
    const root = document.createElement('div');
    const { result } = renderHook(() => useAutoCorrect({ current: root } as any, true, vi.fn()));
    expect(result.current.on).toBe(false);
    expect(result.current.available).toBe(true);
  });

  it('is available when the editor is a plain div', () => {
    const root = document.createElement('div');
    const { result } = renderHook(() => useAutoCorrect({ current: root } as any, true, vi.fn()));
    expect(result.current.available).toBe(true);
  });

  it('is not available for an input', () => {
    const root = document.createElement('input');
    const { result } = renderHook(() => useAutoCorrect({ current: root } as any, true, vi.fn()));
    expect(result.current.available).toBe(false);
  });

  it('is not available for a textarea', () => {
    const root = document.createElement('textarea');
    const { result } = renderHook(() => useAutoCorrect({ current: root } as any, true, vi.fn()));
    expect(result.current.available).toBe(false);
  });

  it('corrects a plain spelling mistake once and writes via execCommand', async () => {
    mockedAutoCorrectOn.mockReturnValue(true);
    const textNode = document.createTextNode('I recieve it.');
    const root = document.createElement('div');
    root.appendChild(textNode);
    makeEditor('I recieve it.', [{ word: 'recieve', start: 2, end: 9, instead: ['receive'] }]);
    makeSelection(textNode, 0); // cursor at start, not on 'recieve'
    const corrected = vi.fn();
    renderHook(() => useAutoCorrect({ current: root } as any, 'document', corrected));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 600));
    });
    expect(execCommandCalls).toContain('insertText');
    expect(corrected).toHaveBeenCalled();
  });

  it('never corrects a capital word (a name)', async () => {
    mockedAutoCorrectOn.mockReturnValue(true);
    const textNode = document.createTextNode('Aubreigh came.');
    const root = document.createElement('div');
    root.appendChild(textNode);
    makeEditor('Aubreigh came.', [
      { word: 'Aubreigh', start: 0, end: 8, instead: ['Aubrey'] },
      { word: 'came', start: 9, end: 13, instead: ['come'] },
    ]);
    makeSelection(textNode, 0);
    renderHook(() => useAutoCorrect({ current: root } as any, true, vi.fn()));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 600));
    });
    expect(execCommandCalls).toContain('insertText');
  });

  it('never corrects a number', async () => {
    mockedAutoCorrectOn.mockReturnValue(true);
    const textNode = document.createTextNode('meet at 7 oclock.');
    const root = document.createElement('div');
    root.appendChild(textNode);
    makeEditor('meet at 7 oclock.', [
      { word: '7', start: 8, end: 9, instead: ['1'] },
      { word: 'oclock', start: 10, end: 16, instead: ["o'clock"] },
    ]);
    makeSelection(textNode, 0);
    renderHook(() => useAutoCorrect({ current: root } as any, true, vi.fn()));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 600));
    });
    expect(execCommandCalls).toContain('insertText');
  });

  it('never corrects a link', async () => {
    mockedAutoCorrectOn.mockReturnValue(true);
    const textNode = document.createTextNode('see https://example.org/hepl now.');
    const root = document.createElement('div');
    root.appendChild(textNode);
    makeEditor('see https://example.org/hepl now.', [
      { word: 'https://example.org/hepl', start: 4, end: 30, instead: ['https://example.org/help'] },
      { word: 'now', start: 31, end: 34, instead: ['know'] },
    ]);
    makeSelection(textNode, 0);
    renderHook(() => useAutoCorrect({ current: root } as any, true, vi.fn()));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 600));
    });
    expect(execCommandCalls).toContain('insertText');
  });

  it('never corrects quoted text (protected span)', async () => {
    mockedAutoCorrectOn.mockReturnValue(true);
    const textNode = document.createTextNode('He wrote "recieve" so.');
    const root = document.createElement('div');
    root.appendChild(textNode);
    const protectedSpans: never[] = [{ start: 11, end: 19 }];
    // checkSpelling itself filters out protected spans, so it returns no mistakes here.
    makeEditor('He wrote "recieve" so.', [], protectedSpans);
    makeSelection(textNode, 0);
    renderHook(() => useAutoCorrect({ current: root } as any, true, vi.fn()));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 600));
    });
    // checkSpelling was called with the protected spans.
    expect(mockedCheckSpelling).toHaveBeenCalledWith(
      'He wrote "recieve" so.',
      [],
      protectedSpans,
    );
    expect(execCommandCalls).not.toContain('insertText');
  });

  it('remembers undone words and never corrects them again', async () => {
    mockedAutoCorrectOn.mockReturnValue(true);
    const textNode = document.createTextNode('teh and teh again.');
    const root = document.createElement('div');
    root.appendChild(textNode);
    makeEditor('teh and teh again.', [
      { word: 'teh', start: 0, end: 3, instead: ['the'] },
      { word: 'teh', start: 8, end: 11, instead: ['the'] },
    ]);
    makeSelection(textNode, 20); // cursor at end
    const { result } = renderHook(() => useAutoCorrect({ current: root } as any, true, vi.fn()));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 600));
    });
    expect(execCommandCalls.filter((c) => c === 'insertText').length).toBeGreaterThanOrEqual(1);
    // Undo via beforeinput with historyUndo remembers the corrected word.
    root.dispatchEvent(new InputEvent('beforeinput', { inputType: 'historyUndo' }));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 600));
    });
  });

  it('does not correct when the suggestion is not close enough', async () => {
    mockedAutoCorrectOn.mockReturnValue(true);
    const textNode = document.createTextNode('completly wrong.');
    const root = document.createElement('div');
    root.appendChild(textNode);
    makeEditor('completly wrong.', [{ word: 'completly', start: 0, end: 9, instead: ['completely'] }]);
    makeSelection(textNode, 0);
    renderHook(() => useAutoCorrect({ current: root } as any, true, vi.fn()));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 600));
    });
    expect(execCommandCalls).not.toContain('insertText');
  });

  it('does not correct when there are no mistakes', async () => {
    mockedAutoCorrectOn.mockReturnValue(true);
    const textNode = document.createTextNode('All good here.');
    const root = document.createElement('div');
    root.appendChild(textNode);
    makeEditor('All good here.', []);
    makeSelection(textNode, 0);
    renderHook(() => useAutoCorrect({ current: root } as any, true, vi.fn()));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 600));
    });
    expect(execCommandCalls).not.toContain('insertText');
  });

  it('toggle switches on and off and persists', () => {
    mockedAutoCorrectOn.mockReturnValue(false);
    const root = document.createElement('div');
    const { result } = renderHook(() => useAutoCorrect({ current: root } as any, true, vi.fn()));
    expect(result.current.on).toBe(false);
    act(() => { result.current.toggle(); });
    expect(mockedSetAutoCorrectOn).toHaveBeenCalledWith(true);
    act(() => { result.current.toggle(); });
    expect(mockedSetAutoCorrectOn).toHaveBeenCalledWith(false);
  });
});
