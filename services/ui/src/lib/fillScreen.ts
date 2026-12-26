import { useLayoutEffect, type RefObject } from 'react';

/**
 * Publish as `--room-left` on the element how tall it can be so that it ends
 * where the visible page ends, above the bottom bar. The chat had a fixed
 * height: on a tablet lying down its newest message and the box to write in
 * were under the bottom bar, and on a large screen half the page stayed empty.
 *
 * With large text the cards above can fill the screen by themselves. What is
 * left is then too little, or even negative, which a browser ignores: the chat
 * grew to the length of all its messages. It gets one screenful instead, below
 * whatever stays at the top while the page scrolls.
 */
const TOO_LITTLE = 400;

export function useRoomLeft(ref: RefObject<HTMLElement | null>): void {
  useLayoutEffect(() => {
    const el = ref.current;
    const page = el?.closest('main');
    if (!el || !page || typeof ResizeObserver === 'undefined') return;
    const publish = () => {
      const top = el.getBoundingClientRect().top - page.getBoundingClientRect().top + page.scrollTop;
      const screen = page.clientHeight - parseFloat(getComputedStyle(page).paddingBottom || '0');
      let room = Math.floor(screen - top);
      if (room < TOO_LITTLE) {
        let pinned = 0;
        for (let above = el.parentElement; above && above !== page; above = above.parentElement) {
          for (const child of above.children) {
            if (!child.contains(el) && getComputedStyle(child).position === 'sticky') pinned += child.getBoundingClientRect().height + 16;
          }
        }
        room = Math.max(room, Math.floor(screen - pinned), 0);
      }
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

/**
 * Scroll the page just far enough that the element's end shows above the
 * bottom bar. What stands above it may still be loading and push it down
 * again, so it is followed for a moment, until the reader scrolls themselves.
 * Returns what stops that.
 */
export function showEndOf(el: HTMLElement | null): () => void {
  const page = el?.closest('main');
  if (!el || !page || typeof ResizeObserver === 'undefined') return () => undefined;
  const show = () => {
    const screenEnd = page.getBoundingClientRect().bottom - parseFloat(getComputedStyle(page).paddingBottom || '0');
    const below = el.getBoundingClientRect().bottom - screenEnd;
    if (below > 1) page.scrollTop += below;
  };
  show();
  const observer = new ResizeObserver(show);
  if (page.firstElementChild) observer.observe(page.firstElementChild);
  const stop = () => {
    observer.disconnect();
    window.clearTimeout(timer);
    page.removeEventListener('wheel', stop);
    page.removeEventListener('touchmove', stop);
  };
  const timer = window.setTimeout(stop, 1500);
  page.addEventListener('wheel', stop, { passive: true });
  page.addEventListener('touchmove', stop, { passive: true });
  return stop;
}
