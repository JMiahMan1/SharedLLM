import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook } from '@testing-library/react';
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
  place: vi.fn(),
}));

import { checkSpelling, myWords, setAutoCorrectOn, autoCorrectOn } from './index';
import { readEditor, rangeOf, place } from './editorText';

const mockedCheckSpelling = vi.mocked(checkSpelling);
const mockedReadEditor = vi.mocked(readEditor);
const mockedRangeOf = vi.mocked(rangeOf);
const mockedPlace = vi.mocked(place);
const mockedAutoCorrectOn = vi.mocked(autoCorrectOn);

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

  it('corrects a plain spelling mistake once and writes via execCommand', async () => {
    mockedAutoCorrectOn.mockReturnValue(true);
    const root = document.createElement('div');
    const textNode = document.createTextNode('I recieve it.');
    root.appendChild(textNode);
    mockedReadEditor.mockReturnValue({
      text: 'I recieve it.',
      nodes: [{ node: textNode, start: 0 }],
      protectedSpans: [],
    });
    mockedCheckSpelling.mockResolvedValue([{ word: 'recieve', start: 2, end: 9, instead: ['receive'] }]);
    mockedRangeOf.mockImplementation((_editor: any, span: { start: number; end: number }) => {
      const m = [{ word: 'recieve', start: 2, end: 9, instead: ['receive'] }].find((one) => one.start === span.start && one.end === span.end);
      if (!m) return null;
      return makeRange(span.start, span.end, m.word);
    });
    mockedPlace.mockReturnValue({ node: textNode, offset: 0 });

    const corrected = vi.fn();
    renderHook(() => useAutoCorrect({ current: root } as any, true, corrected));
    await new Promise((r) => setTimeout(r, 600));
    expect(execCommandCalls).toContain('insertText');
    expect(corrected).toHaveBeenCalled();
  });
});

