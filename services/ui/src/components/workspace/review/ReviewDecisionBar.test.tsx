import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import ReviewDecisionBar from './ReviewDecisionBar';

describe('ReviewDecisionBar', () => {
  it('shows exactly the four choices', () => {
    render(
      <ReviewDecisionBar
        canAct
        busy={false}
        openComments={[]}
        onApprove={() => {}}
        onChangeCode={() => {}}
        onSendBack={() => {}}
        onDisapprove={() => {}}
      />,
    );

    expect(screen.getByRole('button', { name: 'Approve' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Change the code myself' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Send back to AI' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Disapprove' })).toBeInTheDocument();
  });

  it('asks for reason and confirmation before disapproving', () => {
    const onDisapprove = vi.fn();
    render(
      <ReviewDecisionBar
        canAct
        busy={false}
        openComments={[]}
        onApprove={() => {}}
        onChangeCode={() => {}}
        onSendBack={() => {}}
        onDisapprove={onDisapprove}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Disapprove' }));
    const reason = screen.getByLabelText('Reason for disapproving');
    fireEvent.change(reason, { target: { value: 'Not safe' } });
    fireEvent.click(screen.getByRole('button', { name: 'Disapprove' }));
    expect(onDisapprove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Yes, disapprove' }));
    expect(onDisapprove).toHaveBeenCalledWith('Not safe');
  });
});
