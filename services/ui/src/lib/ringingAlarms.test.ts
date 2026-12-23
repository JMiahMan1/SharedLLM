import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('./chime', () => ({
  startLoopingAlarm: vi.fn(),
  stopLoopingAlarm: vi.fn(),
}));

import { startLoopingAlarm, stopLoopingAlarm } from './chime';
import {
  isRinging,
  listRingingAlarms,
  startRinging,
  stopAllRinging,
  stopRinging,
  subscribeRingingAlarms,
} from './ringingAlarms';

const startMock = vi.mocked(startLoopingAlarm);
const stopMock = vi.mocked(stopLoopingAlarm);

/** The chime calls go through a dynamic import; let those promises settle. */
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

describe('ringingAlarms', () => {
  beforeEach(async () => {
    stopAllRinging();
    await settle();
    startMock.mockClear();
    stopMock.mockClear();
  });

  it('rings a new alarm once and shares the banner for the same id', async () => {
    startRinging({ id: 'a1', title: 'Wake up', type: 'alarm', emoji: '⏰' });
    startRinging({ id: 'a1', title: 'Wake up', type: 'alarm', emoji: '⏰' });
    await settle();

    expect(listRingingAlarms()).toHaveLength(1);
    expect(isRinging('a1')).toBe(true);
    expect(startMock).toHaveBeenCalledTimes(1);
    expect(startMock).toHaveBeenCalledWith(undefined, '⏰', 'Wake up', { id: 'a1', occurrence: undefined });
  });

  it('stops the audible loop only when nothing rings any more', async () => {
    startRinging({ id: 'a1', title: 'One', type: 'alarm' });
    startRinging({ id: 'a2', title: 'Two', type: 'alarm' });
    await settle();
    stopMock.mockClear();

    stopRinging('a1');
    expect(isRinging('a2')).toBe(true);
    expect(stopMock).not.toHaveBeenCalled();

    stopRinging('a2');
    await settle();
    expect(listRingingAlarms()).toHaveLength(0);
    expect(stopMock).toHaveBeenCalledTimes(1);
  });

  it('notifies subscribers and keeps a stable snapshot between changes', () => {
    const seen: number[] = [];
    const unsubscribe = subscribeRingingAlarms(() => seen.push(listRingingAlarms().length));

    const before = listRingingAlarms();
    expect(listRingingAlarms()).toBe(before); // stable identity while nothing changed

    startRinging({ id: 'a1', title: 'Wake up', type: 'alarm' });
    expect(seen).toEqual([1]);

    stopRinging('a1');
    expect(seen).toEqual([1, 0]);

    unsubscribe();
    startRinging({ id: 'a2', title: 'Later', type: 'alarm' });
    expect(seen).toEqual([1, 0]); // no longer notified

    stopAllRinging();
  });

  it('stopAllRinging silences everything at once', async () => {
    startRinging({ id: 'a1', title: 'One', type: 'alarm' });
    startRinging({ id: 'a2', title: 'Two', type: 'alarm' });
    await settle();
    stopMock.mockClear();

    stopAllRinging();
    await settle();
    expect(listRingingAlarms()).toHaveLength(0);
    expect(stopMock).toHaveBeenCalledTimes(1);
  });
});
