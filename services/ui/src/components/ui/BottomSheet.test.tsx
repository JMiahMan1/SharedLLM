import { useState } from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { SnapSheet, type SheetSnap } from './BottomSheet';

function Harness({ onClose }: { onClose?: () => void }) {
  const [snap, setSnap] = useState<SheetSnap>('peek');
  return (
    <>
      <output data-testid="snap">{snap}</output>
      <SnapSheet
        snap={snap}
        onSnapChange={setSnap}
        label="Test sheet"
        testId="test-sheet"
        onClose={onClose}
      >
        <p>Sheet content</p>
      </SnapSheet>
    </>
  );
}

describe('SnapSheet', () => {
  it('renders its content', () => {
    render(<Harness />);
    expect(screen.getByText('Sheet content')).toBeInTheDocument();
    expect(screen.getByTestId('test-sheet')).toHaveAttribute('data-snap', 'peek');
  });

  it('cycles peek, half, full and back to peek through the handle', async () => {
    const user = userEvent.setup();
    render(<Harness />);

    await user.click(screen.getByRole('button', { name: 'Show sheet at half height' }));
    expect(screen.getByTestId('snap')).toHaveTextContent('half');

    await user.click(screen.getByRole('button', { name: 'Show sheet at full height' }));
    expect(screen.getByTestId('snap')).toHaveTextContent('full');

    await user.click(screen.getByRole('button', { name: 'Show sheet at peek height' }));
    expect(screen.getByTestId('snap')).toHaveTextContent('peek');
  });

  it('calls onClose from its close button when one is given', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(<Harness onClose={onClose} />);

    await user.click(screen.getByRole('button', { name: 'Close sheet' }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('offers no close button when it cannot be dismissed', () => {
    render(<Harness />);
    expect(screen.queryByRole('button', { name: 'Close sheet' })).not.toBeInTheDocument();
  });
});
