import { useEffect, useRef, useState } from 'react';

/**
 * Tracks which files the person has actually looked at.
 *
 * A file only counts as viewed after the person has been on it for two
 * seconds, or after they moved on to another file — opening the page and
 * landing on a file does not count on its own.
 */
export function useViewedFiles(selectedPath: string): Set<string> {
  const [viewed, setViewed] = useState<Set<string>>(() => new Set());
  const lastPathRef = useRef<string>('');

  // Moving from one file to another means the file left behind was seen.
  useEffect(() => {
    const previous = lastPathRef.current;
    lastPathRef.current = selectedPath;
    if (!previous || previous === selectedPath) return;
    setViewed((prev) => {
      if (prev.has(previous)) return prev;
      const next = new Set(prev);
      next.add(previous);
      return next;
    });
  }, [selectedPath]);

  // Staying on a file for two seconds counts as seen, too.
  useEffect(() => {
    if (!selectedPath) return;
    const timer = window.setTimeout(() => {
      setViewed((prev) => {
        if (prev.has(selectedPath)) return prev;
        const next = new Set(prev);
        next.add(selectedPath);
        return next;
      });
    }, 2000);
    return () => window.clearTimeout(timer);
  }, [selectedPath]);

  return viewed;
}