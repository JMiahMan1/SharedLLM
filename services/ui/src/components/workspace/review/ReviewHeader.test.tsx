import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { CuratorDiffResponse } from '../../../types/curator';
import ReviewHeader from './ReviewHeader';

const diff: CuratorDiffResponse = {
  job_id: 'job_abc123',
  title: 'Fix the login button',
  brief: '',
  base_sha: 'b',
  head_sha: 'h',
  commits: [],
  files: [],
  totals: { files: 3, additions: 20, deletions: 5 },
  uncommitted: false,
};

describe('ReviewHeader', () => {
  it('shows title, why, question, size and job id as small print', () => {
    render(
      <ReviewHeader
        jobId="job_abc123"
        title="Fix the login button"
        why="A person needs to confirm the fix is safe."
        question="Should this go in?"
        diff={diff}
      />,
    );

    expect(screen.getByRole('heading', { name: 'Fix the login button' })).toBeInTheDocument();
    // Both mobile (sm:hidden) and desktop (hidden sm:grid) render the same content;
    // getByText would fail with multiple matches, so use getAllByText and verify at least one.
    expect(screen.getAllByText('A person needs to confirm the fix is safe.').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Should this go in?').length).toBeGreaterThan(0);
    expect(screen.getByText('3')).toBeInTheDocument();
    expect(screen.getByText('+20')).toBeInTheDocument();
    expect(screen.getByText('-5')).toBeInTheDocument();
    // Job number is present but small print (not a heading)
    const job = screen.getByText('job_abc123');
    expect(job.tagName.toLowerCase()).toBe('span');
    expect(screen.queryByRole('heading', { name: /job_abc123/i })).not.toBeInTheDocument();
  });
});