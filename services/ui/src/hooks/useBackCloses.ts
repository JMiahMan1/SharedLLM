import { useEffect, useRef } from 'react';

/** The step back a closed screen still owes the history, unless another screen takes its entry over first. */
let owedBack: number | undefined;

/**
 * The phone's back button closes only the screen that uses this, not the page
 * under it. The screen gets one history entry for as long as it is open; the
 * entry is given back when it closes any other way.
 */
export function useBackCloses(onBack: () => void): void {
  const latest = useRef(onBack);
  useEffect(() => {
    latest.current = onBack;
  });
  useEffect(() => {
    if (owedBack !== undefined) {
      window.clearTimeout(owedBack);
      owedBack = undefined;
    } else {
      window.history.pushState({ ...(window.history.state as object | null), backCloses: true }, '');
    }
    const ours = () => Boolean((window.history.state as { backCloses?: boolean } | null)?.backCloses);
    const onPop = () => {
      if (!ours()) latest.current();
    };
    window.addEventListener('popstate', onPop);
    return () => {
      window.removeEventListener('popstate', onPop);
      if (!ours()) return;
      owedBack = window.setTimeout(() => {
        owedBack = undefined;
        if (ours()) window.history.back();
      }, 0);
    };
  }, []);
}
