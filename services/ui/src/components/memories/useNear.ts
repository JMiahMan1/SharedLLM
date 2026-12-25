import { useEffect, useRef, useState } from 'react';

/** Load a little before a tile comes into view, and let it go well after. */
const NEAR = '900px 0px';

export function useNear<T extends Element>(margin = NEAR): [React.RefObject<T | null>, boolean] {
  const ref = useRef<T>(null);
  const [near, setNear] = useState(typeof IntersectionObserver === 'undefined');
  useEffect(() => {
    if (!ref.current || typeof IntersectionObserver === 'undefined') return undefined;
    const watch = new IntersectionObserver((entries) => setNear(entries[entries.length - 1].isIntersecting), { rootMargin: margin });
    watch.observe(ref.current);
    return () => watch.disconnect();
  }, [margin]);
  return [ref, near];
}
