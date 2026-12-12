import { describe, expect, test } from 'vitest';
import { gasPriceChipText } from '../lib/gasStations.ts';

describe('gasPriceChipText', () => {
  test('returns null when report is undefined', () => {
    expect(gasPriceChipText(undefined)).toBeNull();
  });

  test('returns null when report.prices is undefined', () => {
    const report = { source: 'Phoenix-Mesa' };
    expect(gasPriceChipText(report)).toBeNull();
  });

  test('returns null when report.prices.regular is not a finite number', () => {
    expect(gasPriceChipText({ prices: { regular: NaN } })).toBeNull();
    expect(gasPriceChipText({ prices: { regular: Infinity } })).toBeNull();
    expect(gasPriceChipText({ prices: { regular: 'abc' as unknown as number } })).toBeNull();
  });

  test('returns formatted string with source when source is provided', () => {
    const report = {
      source: 'Phoenix-Mesa',
      prices: { regular: 3.456 },
    };
    const result = gasPriceChipText(report);
    expect(result).toBe('Regular about $3.46 here (Phoenix-Mesa)');
  });

  test('returns formatted string without source when source is absent', () => {
    const report = {
      prices: { regular: 7.89 },
    };
    const result = gasPriceChipText(report);
    expect(result).toBe('Regular about $7.89 here');
  });
});