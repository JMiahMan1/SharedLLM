import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import ReviewFileList from './ReviewFileList';

const files = [
  { path: 'src/app.ts', status: 'modified' as const, additions: 10, deletions: 2 },
  { path: 'src/util.ts', status: 'added' as const, additions: 5, deletions: 0 },
  { path: 'tests/app.test.ts', status: 'modified' as const, additions: 3, deletions: 1 },
  { path: 'generated/out.ts', status: 'modified' as const, additions: 1, deletions: 1, generated: true },
];

describe('ReviewFileList', () => {
  it('shows viewed count and folds tests/generated files', () => {
    render(
      <ReviewFileList
        files={files}
        selectedPath="src/app.ts"
        viewed={new Set(['src/app.ts', 'src/util.ts'])}
        onSelect={() => {}}
        showFolded={false}
        onToggleFolded={() => {}}
      />,
    );

    expect(screen.getByText((_, el) => el?.tagName.toLowerCase() === 'p' && /2 of 4 files viewed/i.test(el.textContent || '') )).toBeInTheDocument();
    expect(screen.getByText('app.ts')).toBeInTheDocument();
    expect(screen.getByText('util.ts')).toBeInTheDocument();
    // folded away by default
    expect(screen.queryByText('app.test.ts')).not.toBeInTheDocument();
    expect(screen.getByText(/Tests and generated files \(2\)/i)).toBeInTheDocument();
  });

  it('selects a file when clicked', () => {
    const onSelect = vi.fn();
    render(
      <ReviewFileList
        files={files}
        selectedPath="src/app.ts"
        viewed={new Set()}
        onSelect={onSelect}
        showFolded={false}
        onToggleFolded={() => {}}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: /util\.ts/i }));
    expect(onSelect).toHaveBeenCalledWith('src/util.ts');
  });
});
