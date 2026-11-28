import { useState } from 'react';
import { act, fireEvent, render } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

// Match the workspace tests: keep the real module surface, but never touch the
// network when the editor saves.
vi.mock('../services/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../services/api')>()),
  api: { writeWorkspaceFile: vi.fn().mockResolvedValue({ status: 'SUCCESS' }) },
}));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));

import { MarkdownEditor } from '../components/workspace/viewers/MarkdownEditor';

/**
 * Reproduces the real wiring: the parent owns `dirty` in state and passes an
 * inline `onDirtyChange`, so the callback is a brand-new function on every
 * render. The editor must not reload its content when that happens.
 */
function Parent({ onDirtyChange }: { onDirtyChange: (dirty: boolean) => void }) {
  const [, setDirty] = useState(false);
  return (
    <MarkdownEditor
      workspaceId="ws1"
      path="notes/hello.md"
      initialMarkdown="# Hello"
      onDirtyChange={(dirty) => {
        onDirtyChange(dirty);
        setDirty(dirty);
      }}
    />
  );
}

describe('MarkdownEditor caret stability', () => {
  it('keeps typed text and reports dirty only once across keystrokes', () => {
    const onDirtyChange = vi.fn();
    const { container } = render(<Parent onDirtyChange={onDirtyChange} />);

    const editor = container.querySelector('[contenteditable="true"]') as HTMLDivElement | null;
    expect(editor).not.toBeNull();
    expect(editor!.textContent).toContain('Hello');

    act(() => {
      editor!.appendChild(document.createTextNode('world'));
      fireEvent.input(editor!);
    });

    // The re-render caused by reporting dirty must not wipe the typed text.
    expect(editor!.textContent).toContain('world');

    act(() => {
      editor!.appendChild(document.createTextNode('!'));
      fireEvent.input(editor!);
    });

    expect(editor!.textContent).toContain('world');
    expect(onDirtyChange).toHaveBeenCalledTimes(1);
    expect(onDirtyChange).toHaveBeenCalledWith(true);
  });
});
