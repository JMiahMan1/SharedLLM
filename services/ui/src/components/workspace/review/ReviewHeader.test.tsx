import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import ReviewHeader from './ReviewHeader';

describe('ReviewHeader', () => {
  it('shows title, why, question, size and job id as small print', () => {
    render(
      <ReviewHeader
        jobId="job_abc123"
        review={{
          job_id: 'job_abc123',
          title: 'Fix the login button',
          state: 'waiting',
          kind: 'backend_agentic',
          branch: 'b',
          repo: 'r',
          why: 'A person needs to confirm the fix is safe.',
          question: 'Should this go in?',
          files_changed: 3,
          additions: 20,
          deletions: 5,
          head_sha: 'h',
          updated_at: '2026-01-01T00:00:00Z',
          rounds: 1,
        }}
        diff={null}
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
