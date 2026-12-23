import { describe, it, expect, beforeEach } from 'vitest';
import {
  readTarget,
  readWeeklyTargets,
  writeWeeklyTargets,
  clearWeeklyTargets,
  NO_TARGETS,
} from '../lib/weeklyTargets';

// Mock localStorage to isolate tests
const localStorageMock = (() => {
  let store: Record<string, string> = {};
  return {
    getItem: (key: string) => store[key] || null,
    setItem: (key: string, value: string) => { store[key] = value; },
    removeItem: (key: string) => { delete store[key]; },
    clear: () => { store = {}; },
  };
})();

Object.defineProperty(window, 'localStorage', {
  value: localStorageMock,
  writable: true,
});

describe('weeklyTargets', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  describe('readTarget', () => {
    it('returns null value and hint for empty string', () => {
      const result = readTarget('', 'kcal');
      expect(result).toEqual({ value: null, hint: null });
    });

    it('returns right value and null hint for a positive number', () => {
      const result = readTarget('450', 'kcal');
      expect(result).toEqual({ value: 450, hint: null });
    });

    it('returns null for zero', () => {
      const result = readTarget('0', 'kcal');
      expect(result).toEqual({ value: null, hint: expect.any(String) });
    });

    it('returns null for negative number', () => {
      const result = readTarget('-50', 'protein');
      expect(result).toEqual({ value: null, hint: expect.any(String) });
    });

    it('returns null for non-numeric string', () => {
      const result = readTarget('abc', 'kcal');
      expect(result).toEqual({ value: null, hint: expect.any(String) });
    });

    it('returns rounded value for decimal', () => {
      const result = readTarget('455.5', 'kcal');
      expect(result).toEqual({ value: 456, hint: null });
    });

    it('returns right hint for protein', () => {
      const result = readTarget('0', 'protein');
      expect(result.hint).toMatch(/protein/);
    });

    it('returns right hint for calories', () => {
      const result = readTarget('0', 'kcal');
      expect(result.hint).toMatch(/calories/);
    });

    it('trims whitespace', () => {
      const result = readTarget('  450  ', 'kcal');
      expect(result.value).toBe(450);
    });
  });

  describe('readWeeklyTargets', () => {
    it('returns NO_TARGETS for missing account', () => {
      const result = readWeeklyTargets('other-account');
      expect(result).toEqual({ calories: '', protein: '' });
    });

    it('returns stored targets for given account', () => {
      writeWeeklyTargets('test-account', { calories: '400', protein: '30' });
      const result = readWeeklyTargets('test-account');
      expect(result).toEqual({ calories: '400', protein: '30' });
    });

    it('returns empty strings when values are empty', () => {
      writeWeeklyTargets('test-account', { calories: '', protein: '' });
      const result = readWeeklyTargets('test-account');
      expect(result.calories).toBe('');
      expect(result.protein).toBe('');
    });

    it('converts numbers to strings', () => {
      writeWeeklyTargets('test-account', { calories: '400', protein: '30' });
      const result = readWeeklyTargets('test-account');
      expect(result).toEqual({ calories: '400', protein: '30' });
    });
  });

  describe('writeWeeklyTargets', () => {
    it('stores targets for an account', () => {
      writeWeeklyTargets('test-account', { calories: '500', protein: '40' });
      const result = readWeeklyTargets('test-account');
      expect(result).toEqual({ calories: '500', protein: '40' });
    });

    it('overwrites targets for same account', () => {
      writeWeeklyTargets('test-account', { calories: '400', protein: '30' });
      writeWeeklyTargets('test-account', { calories: '500', protein: '40' });
      const result = readWeeklyTargets('test-account');
      expect(result).toEqual({ calories: '500', protein: '40' });
    });
  });

  describe('clearWeeklyTargets', () => {
    it('clears targets for an account', () => {
      writeWeeklyTargets('test-account', { calories: '400', protein: '30' });
      clearWeeklyTargets('test-account');
      expect(readWeeklyTargets('test-account')).toEqual({ calories: '', protein: '' });
    });
  });
});
