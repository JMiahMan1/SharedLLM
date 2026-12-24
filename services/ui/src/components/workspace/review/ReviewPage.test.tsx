import { describe, expect, it } from 'vitest';
import ReviewPage from './ReviewPage';
import WorkspaceReviewView from './WorkspaceReviewView';

describe('ReviewPage', () => {
  it('re-exports the workspace review view', () => {
    expect(ReviewPage).toBe(WorkspaceReviewView);
  });
});
