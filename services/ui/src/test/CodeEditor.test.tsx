import { render, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { CodeEditor } from '../components/editor/CodeEditor';

describe('CodeEditor content attributes', () => {
  it('marks non-prose editors with data-no-writing-help on the key-receiving .cm-content', async () => {
    const { container } = render(<CodeEditor value="x = 1" language="python" />);
    await waitFor(() => {
      const content = container.querySelector('.cm-content');
      expect(content).not.toBeNull();
      expect(content).toHaveAttribute('data-no-writing-help', 'true');
      expect(content).toHaveAttribute('spellcheck', 'false');
      expect(content).toHaveAttribute('autocorrect', 'off');
      expect(content).toHaveAttribute('autocapitalize', 'off');
    });
  });

  it('does not mark prose editors with data-no-writing-help', async () => {
    const { container } = render(<CodeEditor value="# Hello" language="markdown" />);
    await waitFor(() => {
      const content = container.querySelector('.cm-content');
      expect(content).not.toBeNull();
      expect(content).not.toHaveAttribute('data-no-writing-help');
      expect(content).toHaveAttribute('spellcheck', 'true');
    });
  });
});
