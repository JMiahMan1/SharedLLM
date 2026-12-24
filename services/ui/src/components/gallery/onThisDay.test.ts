import { describe, expect, it } from 'vitest';
import { onThisDay, onThisDayLine } from './onThisDay';

interface Memory {
  id: string;
  takenAt?: number;
  addedAt?: number;
}

/** 2026-12-23, midday. */
const NOW = Date.UTC(2026, 11, 23, 12, 0, 0) / 1000;

function utc(year: number, month: number, day: number): number {
  return Date.UTC(year, month, day, 9, 0, 0) / 1000;
}

const memories: Memory[] = [
  { id: 'last-year', addedAt: utc(2025, 11, 23) },
  { id: 'five-years', takenAt: utc(2021, 11, 23) },
  { id: 'same-month-wrong-day', addedAt: utc(2024, 11, 24) },
  { id: 'today', addedAt: utc(2026, 11, 23) },
  { id: 'right-day-wrong-month', addedAt: utc(2023, 5, 23) },
];

describe('on this day', () => {
  it('finds the pictures of this day in earlier years, longest ago first', () => {
    const found = onThisDay(memories, NOW);
    expect(found.map((entry) => entry.picture.id)).toEqual(['five-years', 'last-year']);
    expect(found.map((entry) => entry.yearsAgo)).toEqual([5, 1]);
  });

  it('leaves today alone and an empty gallery empty', () => {
    expect(onThisDay([{ id: 'today', addedAt: utc(2026, 11, 23) }], NOW)).toEqual([]);
    expect(onThisDay([], NOW)).toEqual([]);
  });

  it('says the line in plain words', () => {
    expect(onThisDayLine([])).toBe('');
    expect(onThisDayLine(onThisDay([{ id: 'a', addedAt: utc(2025, 11, 23) }], NOW))).toBe('1 picture from last year');
    expect(onThisDayLine(onThisDay(memories, NOW))).toBe('2 pictures from earlier years');
  });
});