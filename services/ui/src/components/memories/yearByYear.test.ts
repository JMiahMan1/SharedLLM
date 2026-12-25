import { expect, it } from 'vitest';
import { yearByYear } from './yearByYear';

const photo = (id: number, day: string, hearts?: number) => ({ id, source: 'family' as const, name: '', taken: Date.parse(day) / 1000, hearts });

it('takes one photo for each year, the loved one or the middle one, oldest first', () => {
  const found = yearByYear([
    photo(1, '2023-01-01'), photo(2, '2023-05-01'), photo(3, '2023-12-31T23:59:00Z'),
    photo(4, '2021-02-01'), photo(5, '2021-03-01', 2), photo(6, '2021-04-01', 1),
    photo(7, '2024-01-01'),
  ]);
  expect(found.map((one) => one.id)).toEqual([5, 2, 7]);
  expect(yearByYear([])).toEqual([]);
});
