import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import ReviewCommentBox from './ReviewComment';

describe('ReviewCommentBox', () => {
  it('saves a comment and can suggest a change filled with the line', () => {
    const onSave = vi.fn();
    render(<ReviewCommentBox lineText="print('old')" onSave={onSave} onCancel={() => {}} />);

    fireEvent.change(screen.getByLabelText('Comment'), { target: { value: 'Please fix this' } });
    fireEvent.click(screen.getByRole('button', { name: /Suggest a change/i }));
    const suggestion = screen.getByLabelText('Suggested change') as HTMLTextAreaElement;
    expect(suggestion.value).toBe("print('old')");
    fireEvent.change(suggestion, { target: { value: "print('new')" } });
    fireEvent.click(screen.getByRole('button', { name: 'Save comment' }));

    expect(onSave).toHaveBeenCalledWith('Please fix this', "print('new')");
  });
});
