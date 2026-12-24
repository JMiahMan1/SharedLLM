import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import { useBackCloses } from './useBackCloses';

const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 30)); });

describe('useBackCloses', () => {
  beforeEach(() => window.history.replaceState({ page: 1 }, ''));
  afterEach(settle);

  it('closes on back, and only the newest callback is called', async () => {
    const first = vi.fn();
    const second = vi.fn();
    const { rerender, unmount } = renderHook(({ close }) => useBackCloses(close), { initialProps: { close: first } });
    rerender({ close: second });
    await settle();
    expect(second).not.toHaveBeenCalled();
    window.history.back();
    await settle();
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(1);
    unmount();
  });

  it('gives its entry back when the screen closes another way', async () => {
    const { unmount } = renderHook(() => useBackCloses(vi.fn()));
    expect(window.history.state).toMatchObject({ backCloses: true });
    unmount();
    await settle();
    expect(window.history.state).toEqual({ page: 1 });
  });

  it('lets the next screen take over without closing it', async () => {
    const close = vi.fn();
    renderHook(() => useBackCloses(vi.fn())).unmount();
    const { unmount } = renderHook(() => useBackCloses(close));
    await settle();
    expect(close).not.toHaveBeenCalled();
    expect(window.history.state).toMatchObject({ backCloses: true });
    unmount();
  });
});
