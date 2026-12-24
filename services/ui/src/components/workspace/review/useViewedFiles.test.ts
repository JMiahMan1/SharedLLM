import { renderHook, act } from '@testing-library/react';
import { useViewedFiles } from './useViewedFiles';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

describe('useViewedFiles', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  test('is not viewed on open (no timer advance)', () => {
    const { result } = renderHook(() => useViewedFiles(''));
    expect(result.current.size).toBe(0);
    // Advance 1999ms - should still not be viewed
    act(() => { vi.advanceTimersByTime(1999); });
    expect(result.current.size).toBe(0);
  });

  test('is viewed after 2000ms', () => {
    const { result } = renderHook(() => useViewedFiles('src/main.py'));
    // Advance 2000ms - should be viewed now
    act(() => { vi.advanceTimersByTime(2000); });
    expect(result.current.size).toBe(1);
    expect(result.current.has('src/main.py')).toBe(true);
  });

  test('rerender to other path marks previous immediately, current after timeout', () => {
    const { result, rerender } = renderHook(
      ({ initialPath }: { initialPath: string }) => useViewedFiles(initialPath),
      { initialProps: { initialPath: 'src/alpha.ts' } }
    );
    // Rerender to a different path - previous should be marked viewed immediately
    act(() => { rerender({ initialPath: 'src/beta.ts' }); });
    // At this point, alpha should be viewed (moved-on rule), beta should not (timer not elapsed)
    expect(result.current.size).toBe(1);
    expect(result.current.has('src/alpha.ts')).toBe(true);
    expect(result.current.has('src/beta.ts')).toBe(false);
    // Advance 2000ms - beta should now be viewed
    act(() => { vi.advanceTimersByTime(2000); });
    expect(result.current.size).toBe(2);
    expect(result.current.has('src/beta.ts')).toBe(true);
  });

  test('empty path is never viewed', () => {
    const { result } = renderHook(() => useViewedFiles(''));
    expect(result.current.size).toBe(0);
    act(() => { vi.advanceTimersByTime(5000); });
    expect(result.current.size).toBe(0);
  });
});
