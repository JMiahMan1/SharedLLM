import { act, fireEvent, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// Match the workspace tests: keep the real module surface, but never touch the
// network when the editor saves.
vi.mock('../services/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../services/api')>()),
  api: { writeWorkspaceFile: vi.fn().mockResolvedValue({ status: 'SUCCESS' }) },
}));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));

import { MarkdownEditor } from '../components/workspace/viewers/MarkdownEditor';

describe('MarkdownEditor caret stability', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('keeps typed text and reports the real markdown once per debounce', () => {
    const onChange = vi.fn();
    const { container } = render(
      <MarkdownEditor workspaceId="ws1" path="notes/hello.md" initialMarkdown="# Hello" onChange={onChange} />,
    );

    const editor = container.querySelector('[contenteditable="true"]') as HTMLDivElement | null;
    expect(editor).not.toBeNull();
    expect(editor!.textContent).toContain('Hello');

    act(() => {
      editor!.appendChild(document.createTextNode('world'));
      fireEvent.input(editor!);
    });

    // The debounce must not wipe the DOM text, and the parent's new callback
    // (from its own re-render) must not retrigger the loading effect.
    expect(editor!.textContent).toContain('world');
    expect(onChange).not.toHaveBeenCalled();

    act(() => vi.advanceTimersByTime(300));
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange.mock.calls[0][0]).toContain('world');

    act(() => {
      editor!.appendChild(document.createTextNode('!'));
      fireEvent.input(editor!);
      vi.advanceTimersByTime(300);
    });

    expect(editor!.textContent).toContain('world!');
    expect(onChange).toHaveBeenCalledTimes(2);
    expect(onChange.mock.calls[1][0]).toContain('world!');
  });
});
