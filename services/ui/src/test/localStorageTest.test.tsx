import { describe, it, expect, beforeEach } from 'vitest';
import { readWeeklyTargets, writeWeeklyTargets } from '../lib/weeklyTargets';

describe('localStorage test', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it('should persist across reads', () => {
    writeWeeklyTargets('me', { calories: '450', protein: '30' });
    const result = readWeeklyTargets('me');
    expect(result).toEqual({ calories: '450', protein: '30' });
  });
});
