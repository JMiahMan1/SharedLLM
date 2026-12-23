import { describe, it, expect, beforeEach } from 'vitest';
import { readWeeklyTargets, writeWeeklyTargets } from '../lib/weeklyTargets';

describe('localStorage debug', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it('should persist across reads', () => {
    const initial = readWeeklyTargets('me');
    console.log('Initial:', initial);
    expect(initial).toEqual({ calories: '', protein: '' });

    writeWeeklyTargets('me', { calories: '450', protein: '30' });
    const afterWrite = readWeeklyTargets('me');
    console.log('After write:', afterWrite);
    expect(afterWrite).toEqual({ calories: '450', protein: '30' });

    // Simulate remount - new read
    const onRemount = readWeeklyTargets('me');
    console.log('On remount:', onRemount);
    expect(onRemount).toEqual({ calories: '450', protein: '30' });
  });
});