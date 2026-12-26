import { useLayoutEffect, type RefObject } from 'react';

/**
 * Publish as `--room-left` on the element how tall it can be so that it ends
 * where the visible page ends, above the bottom bar. The chat had a fixed
 * height: on a tablet lying down its newest message and the box to write in
 * were under the bottom bar, and on a large screen half the page stayed empty.
 */
export function useRoomLeft(ref: RefObject<HTMLElement | null>): void {
  useLayoutEffect(() => {
    const el = ref.current;
    const page = el?.closest('main');
    if (!el || !page || typeof ResizeObserver === 'undefined') return;
    const publish = () => {
      const top = el.getBoundingClientRect().top - page.getBoundingClientRect().top + page.scrollTop;
      const room = Math.floor(page.clientHeight - top - parseFloat(getComputedStyle(page).paddingBottom || '0'));
      const wanted = `${room}px`;
      if (el.style.getPropertyValue('--room-left') !== wanted) el.style.setProperty('--room-left', wanted);
    };
    publish();
    // What stands above it arrives later and changes height: the cards, a notice, larger text.
    const observer = new ResizeObserver(publish);
    observer.observe(page);
    if (page.firstElementChild) observer.observe(page.firstElementChild);
    for (let above = el.parentElement; above && above !== page; above = above.parentElement) {
      for (const child of above.children) if (!child.contains(el)) observer.observe(child);
      observer.observe(above);
    }
    return () => observer.disconnect();
  }, [ref]);
}
