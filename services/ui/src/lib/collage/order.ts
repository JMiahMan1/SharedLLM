/** The order pictures appear in the collage: position -> source picture index. */
export function firstOrder(count: number): number[] {
  return Array.from({ length: count }, (_, i) => i);
}

/** Swap two positions in the order, returning a new array. */
export function swapPositions(order: number[], a: number, b: number): number[] {
  if (a === b) return order.slice();
  if (a < 0 || b < 0 || a >= order.length || b >= order.length) return order.slice();
  const next = order.slice();
  [next[a], next[b]] = [next[b], next[a]];
  return next;
}

/** Move one position to another, shifting the rest. */
export function movePosition(order: number[], from: number, to: number): number[] {
  if (from === to || from < 0 || to < 0 || from >= order.length || to >= order.length) return order.slice();
  const next = order.slice();
  const [item] = next.splice(from, 1);
  next.splice(to, 0, item);
  return next;
}
