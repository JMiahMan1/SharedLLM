import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import OnThisDayCard from './OnThisDayCard';

afterEach(() => {
  document.body.innerHTML = '';
});

const ENTRIES = [
  { yearsAgo: 5, picture: { id: 'a' } },
  { yearsAgo: 1, picture: { id: 'b' } },
];

describe('the on this day card', () => {
  it('names the day, says how many, and opens the first memory', () => {
    const onOpen = vi.fn();
    render(<OnThisDayCard entries={ENTRIES} onOpen={onOpen} onDismiss={() => {}} />);
    expect(screen.getByText('On this day')).toBeTruthy();
    expect(screen.getByTestId('gallery-on-this-day-line').textContent).toBe('2 pictures from earlier years');
    fireEvent.click(screen.getByTestId('gallery-on-this-day-open'));
    expect(onOpen).toHaveBeenCalledWith(ENTRIES[0].picture);
  });

  it('shows the pictures the caller renders and puts itself away', () => {
    const onDismiss = vi.fn();
    render(<OnThisDayCard entries={ENTRIES} thumb={(picture) => <img src={`blob:${picture.id}`} alt="" />} onOpen={() => {}} onDismiss={onDismiss} />);
    expect(screen.getByTestId('gallery-on-this-day-open')).toBeTruthy();
    fireEvent.click(screen.getByTestId('gallery-on-this-day-dismiss'));
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it('is nothing when there is nothing to remember', () => {
    render(<OnThisDayCard entries={[]} onOpen={() => {}} onDismiss={() => {}} />);
    expect(screen.queryByTestId('gallery-on-this-day')).toBeNull();
  });
});