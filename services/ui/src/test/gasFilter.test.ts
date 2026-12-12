import { describe, expect, test } from 'vitest';
import { gasFilter, gasStationName } from '../lib/gasStations.ts';

describe('gasFilter', () => {
  test('returns correct filter expression for fuel class', () => {
    const filter = gasFilter();
    expect(filter).toEqual(['==', ['get', 'class'], 'fuel']);
  });

  test('returns empty array when no filter is needed', () => {
    // This test is just to ensure the function always returns an array
    const filter = gasFilter();
    expect(Array.isArray(filter)).toBe(true);
    expect(filter.length).toBeGreaterThan(0);
  });
});

describe('gasStationName', () => {
  test('returns trimmed name when name:latin exists', () => {
    const properties = { 'name:latin': '  My Station  ' };
    expect(gasStationName(properties)).toBe('My Station');
  });

  test('returns trimmed name when name exists', () => {
    const properties = { name: '  Another Station ' };
    expect(gasStationName(properties)).toBe('Another Station');
  });

  test('returns fallback when name is missing', () => {
    const properties = {};
    expect(gasStationName(properties)).toBe('Gas station');
  });

  test('returns fallback when name is empty string', () => {
    const properties = { name: '' };
    expect(gasStationName(properties)).toBe('Gas station');
  });

  test('returns fallback when properties is null', () => {
    const properties = null;
    expect(gasStationName(properties)).toBe('Gas station');
  });
});