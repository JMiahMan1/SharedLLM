import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import { useViewedFiles } from './useViewedFiles';

describe('useViewedFiles', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('does not count a file as viewed when the page just opens on it', () => {
    const { result } = renderHook(() => useViewedFiles('src/main.py'));
    expect(result.current.has('src/main.py')).toBe(false);
    // Just under the two-second mark it still does not count.
    act(() => {
      vi.advanceTimersByTime(1999);
    });
    expect(result.current.has('src/main.py')).toBe(false);
  });

  it('counts a file as viewed after the person has been on it for two seconds', () => {
    const { result } = renderHook(() => useViewedFiles('src/main.py'));
    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(result.current.has('src/main.py')).toBe(true);
  });

  it('counts the file left behind as viewed when the person moves on', () => {
    const { result, rerender } = renderHook(({ path }) => useViewedFiles(path), {
      initialProps: { path: 'src/main.py' },
    });
    // Move on before the two seconds are up: the file left behind still counts.
    rerender({ path: 'src/old.ts' });
    expect(result.current.has('src/main.py')).toBe(true);
    expect(result.current.has('src/old.ts')).toBe(false);
    // The new file needs its own two seconds (or a further move) to count.
    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(result.current.has('src/old.ts')).toBe(true);
  });

  it('ignores an empty selection', () => {
    const { result } = renderHook(() => useViewedFiles(''));
    act(() => {
      vi.advanceTimersByTime(5000);
    });
    expect(result.current.size).toBe(0);
  });
});