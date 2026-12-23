import { beforeEach, describe, expect, it, vi } from 'vitest';

const stopLoopingAlarm = vi.fn();
const startLoopingAlarm = vi.fn();
const stopAlarm = vi.fn().mockResolvedValue({ ringing: false });

vi.mock('../lib/chime', () => ({
  startLoopingAlarm,
  stopLoopingAlarm,
}));

vi.mock('../plugins/chatNotify', () => ({
  default: { stopAlarm },
}));

import { startRinging, stopRinging, stopAllRinging, listRingingAlarms, isRinging, handleRingEnded } from '../lib/ringingAlarms';

const flush = async () => {
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
};

describe('ringingAlarms', () => {
  beforeEach(async () => {
    // drain state
    stopAllRinging();
    await flush();
    stopLoopingAlarm.mockClear();
    startLoopingAlarm.mockClear();
    stopAlarm.mockClear();
  });

  it('stops native alarm even when id was never tracked in JS map', async () => {
    stopRinging('native-only-timer');
    await flush();
    expect(stopLoopingAlarm).toHaveBeenCalledWith('native-only-timer', undefined);
  });

  it('stopAllRinging stops native/web alarm even when JS map is empty', async () => {
    stopAllRinging();
    await flush();
    expect(stopLoopingAlarm).toHaveBeenCalledWith();
  });

  it('keeps web loop for remaining tracked ringers but still stops native for unknown id', async () => {
    startRinging({ id: 'a', title: 'A', type: 'timer' });
    await flush();
    startLoopingAlarm.mockClear();
    stopLoopingAlarm.mockClear();
    stopAlarm.mockClear();

    // stop an unknown id while 'a' is still tracked
    stopRinging('unknown');
    await flush();
    // must not kill shared web loop
    expect(stopLoopingAlarm).not.toHaveBeenCalled();
    // but must still stop native for that specific id
    expect(stopAlarm).toHaveBeenCalledWith({ id: 'unknown' });
  });

  it('stops web/native when last tracked ringer is removed', async () => {
    startRinging({ id: 'a', title: 'A', type: 'timer' });
    await flush();
    stopLoopingAlarm.mockClear();
    stopAlarm.mockClear();

    stopRinging('a');
    await flush();
    expect(stopLoopingAlarm).toHaveBeenCalledWith('a', undefined);
    expect(listRingingAlarms()).toHaveLength(0);
  });

  it('tracks multiple occurrences of the same timer id separately', async () => {
    startRinging({ id: 'timer1', title: 'Alarm', type: 'alarm', occurrence: '2026-01-01T10:00:00Z' });
    await flush();
    startRinging({ id: 'timer1', title: 'Alarm', type: 'alarm', occurrence: '2026-01-02T10:00:00Z' });
    await flush();

    expect(listRingingAlarms()).toHaveLength(2);
    expect(isRinging('timer1', '2026-01-01T10:00:00Z')).toBe(true);
    expect(isRinging('timer1', '2026-01-02T10:00:00Z')).toBe(true);
    expect(isRinging('timer1')).toBe(true); // without occurrence, matches any
  });

  it('stopRinging with occurrence stops only that occurrence', async () => {
    startRinging({ id: 'timer1', title: 'Alarm', type: 'alarm', occurrence: '2026-01-01T10:00:00Z' });
    await flush();
    startRinging({ id: 'timer1', title: 'Alarm', type: 'alarm', occurrence: '2026-01-02T10:00:00Z' });
    await flush();
    stopLoopingAlarm.mockClear();
    stopAlarm.mockClear();

    stopRinging('timer1', '2026-01-01T10:00:00Z');
    await flush();

    expect(stopLoopingAlarm).not.toHaveBeenCalled(); // other occurrence still ringing
    expect(stopAlarm).toHaveBeenCalledWith({ id: 'timer1', occurrence: '2026-01-01T10:00:00Z' });
    expect(listRingingAlarms()).toHaveLength(1);
    expect(isRinging('timer1', '2026-01-01T10:00:00Z')).toBe(false);
    expect(isRinging('timer1', '2026-01-02T10:00:00Z')).toBe(true);
  });

  it('stopRinging without occurrence stops all occurrences of that timer id', async () => {
    startRinging({ id: 'timer1', title: 'Alarm', type: 'alarm', occurrence: '2026-01-01T10:00:00Z' });
    await flush();
    startRinging({ id: 'timer1', title: 'Alarm', type: 'alarm', occurrence: '2026-01-02T10:00:00Z' });
    await flush();
    stopLoopingAlarm.mockClear();
    stopAlarm.mockClear();

    stopRinging('timer1'); // no occurrence
    await flush();

    expect(stopLoopingAlarm).toHaveBeenCalledWith('timer1', undefined);
    expect(listRingingAlarms()).toHaveLength(0);
    expect(isRinging('timer1')).toBe(false);
  });

  it('handleRingEnded calls stopRinging with id and occurrence', async () => {
    startRinging({ id: 'timer1', title: 'Alarm', type: 'alarm', occurrence: '2026-01-01T10:00:00Z' });
    await flush();
    stopLoopingAlarm.mockClear();
    stopAlarm.mockClear();

    handleRingEnded('timer1', '2026-01-01T10:00:00Z');
    await flush();

    // Last ringer removed: web loop stops with the timer's id and occurrence
    expect(stopLoopingAlarm).toHaveBeenCalledWith('timer1', '2026-01-01T10:00:00Z');
    expect(stopAlarm).toHaveBeenCalledWith({ id: 'timer1', occurrence: '2026-01-01T10:00:00Z' });
    expect(listRingingAlarms()).toHaveLength(0);
  });

  it('a ring ended elsewhere also ends one this page started without its occurrence', async () => {
    startRinging({ id: 'timer1', title: 'Alarm', type: 'alarm' });
    await flush();
    handleRingEnded('timer1', '2026-01-01T10:00:00Z');
    expect(listRingingAlarms()).toHaveLength(0);
  });

  it('isRinging without occurrence returns true if any occurrence is ringing', async () => {
    startRinging({ id: 'timer1', title: 'Alarm', type: 'alarm', occurrence: '2026-01-01T10:00:00Z' });
    await flush();

    expect(isRinging('timer1')).toBe(true);
    expect(isRinging('timer1', '2026-01-01T10:00:00Z')).toBe(true);
    expect(isRinging('timer1', '2026-01-02T10:00:00Z')).toBe(false);
  });
});
