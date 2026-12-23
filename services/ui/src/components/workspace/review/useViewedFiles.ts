import { useEffect, useRef, useState } from 'react';

export function useViewedFiles(selectedPath: string | null): Set<string> {

  const [viewed, setViewed] = useState<Set<string>>(new Set());
  const lastRef = useRef<string | null>(null);
  const timeoutRef = useRef<number | null>(null);

  // When selectedPath changes, mark the PREVIOUS path as viewed (moved-on rule)
  useEffect(() => {
    if (lastRef.current && lastRef.current !== selectedPath && lastRef.current?.trim()) {
      setViewed((prev) => new Set(prev).add(lastRef.current));
    }
    lastRef.current = selectedPath;
  }, [selectedPath]);

  // When selectedPath changes, set a 2s timeout to mark the current path as viewed
  useEffect(() => {
    // Cleanup any existing timeout
    if (timeoutRef.current !== null) {
      clearTimeout(timeoutRef.current);
    }
    // Mark current path after 2 seconds (only if path is not empty)
    if (selectedPath?.trim()) {
      timeoutRef.current = window.setTimeout(() => {
        setViewed((prev) => new Set(prev).add(selectedPath));
        timeoutRef.current = null;
      }, 2000);
    }
    return () => {
      if (timeoutRef.current !== null) {
        clearTimeout(timeoutRef.current);
        timeoutRef.current = null;
      }
    };
  }, [selectedPath]);

  return viewed;
}
