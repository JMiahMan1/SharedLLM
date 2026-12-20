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

import { startRinging, stopRinging, stopAllRinging, listRingingAlarms } from '../lib/ringingAlarms';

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
    expect(stopLoopingAlarm).toHaveBeenCalledWith('native-only-timer');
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
    expect(stopLoopingAlarm).toHaveBeenCalledWith('a');
    expect(listRingingAlarms()).toHaveLength(0);
  });
});
