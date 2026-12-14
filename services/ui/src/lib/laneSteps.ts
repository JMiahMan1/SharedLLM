import type { LaneStep } from '../types/api';

/** "Use the 2 left lanes": what a step's lane boxes read out as. */
export function laneAriaLabel(lanes: LaneStep[]): string {
  const usable = lanes.filter((lane) => lane.valid);
  const direction = (usable[0] ?? lanes[0])?.indications[0] ?? 'straight';
  const count = usable.length || lanes.length;
  const word = direction === 'uturn' ? 'u-turn' : direction;
  return `Use ${count === 1 ? 'the' : `the ${count}`} ${word} lane${count === 1 ? '' : 's'}`;
}
