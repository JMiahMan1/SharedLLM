import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import ReviewLine from './ReviewLine';

describe('ReviewLine', () => {
  it('renders add and del with signs', () => {
    const { rerender } = render(<ReviewLine kind="add" text="hello" />);
    expect(screen.getByText('+')).toBeInTheDocument();
    expect(screen.getByText('hello')).toBeInTheDocument();
    rerender(<ReviewLine kind="del" text="bye" />);
    expect(screen.getByText('−')).toBeInTheDocument();
    expect(screen.getByText('bye')).toBeInTheDocument();
  });
});
