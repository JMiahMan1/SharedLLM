import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import ReviewDiff from './ReviewDiff';

describe('ReviewDiff', () => {
  it('renders added and removed lines with plus/minus signs', () => {
    render(
      <ReviewDiff
        file={{ path: 'src/main.py', status: 'modified' }}
        fileDiff={{
          path: 'src/main.py',
          status: 'modified',
          too_large: false,
          binary: false,
          hunks: [
            {
              header: '@@ -1,2 +1,2 @@',
              old_start: 1,
              old_lines: 2,
              new_start: 1,
              new_lines: 2,
              lines: [
                { type: 'context', old: 1, new: 1, text: "print('hello')" },
                { type: 'del', old: 2, new: null, text: "print('old')" },
                { type: 'add', old: null, new: 2, text: "print('new')" },
              ],
            },
          ],
        }}
        isLoading={false}
        error={null}
        viewMode="unified"
        comments={[]}
        draftComments={{}}
        onSaveDraft={vi.fn()}
        onCancelDraft={vi.fn()}
        activeComment={null}
        onSetActiveComment={vi.fn()}
        onPrevFile={vi.fn()}
        onNextFile={vi.fn()}
        fileIndex={0}
        fileCount={1}
      />,
    );

    // The changed middle is highlighted, so match by text content across elements.
    expect(screen.getAllByText((_, el) => el?.textContent === "print('old')" || el?.textContent === "print('new')").length).toBeGreaterThan(0);
    expect(screen.getByText((_, el) => el?.tagName.toLowerCase() === 'span' && (el.textContent || '').includes("old") && (el.textContent || '').includes("print("))).toBeInTheDocument();
    expect(screen.getByText((_, el) => el?.tagName.toLowerCase() === 'span' && (el.textContent || '').includes("new") && (el.textContent || '').includes("print("))).toBeInTheDocument();
    // signs present
    expect(screen.getAllByText('+').length).toBeGreaterThan(0);
    expect(screen.getAllByText('−').length).toBeGreaterThan(0);
    // line number buttons exist for commenting
    expect(screen.getByLabelText('Comment on old line 2')).toBeInTheDocument();
    expect(screen.getByLabelText('Comment on new line 2')).toBeInTheDocument();
  });
});
