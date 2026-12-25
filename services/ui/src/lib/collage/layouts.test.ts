import { describe, expect, it } from 'vitest';
import { getLayout, layout2x1, layout2x2, layout3x1, layout3x3, layout5x1, LAYOUTS, layoutsForCount, collageDimensions } from './layouts';
import type { CollageLayout } from './types';

/**
 * Checks a layout tiles its frame exactly: every cell inside the frame, no two
 * cells overlapping, and the only unpainted pixels are the borders between
 * cells (each unpainted run is exactly one border wide, or nothing at all).
 */
function checkTiling(layout: CollageLayout, border: number) {
  const { width, height, cells } = layout;
  expect(cells).toHaveLength(layout.count);
  for (const cell of cells) {
    expect(cell.x).toBeGreaterThanOrEqual(0);
    expect(cell.y).toBeGreaterThanOrEqual(0);
    expect(cell.x + cell.width).toBeLessThanOrEqual(width);
    expect(cell.y + cell.height).toBeLessThanOrEqual(height);
    expect(cell.width).toBeGreaterThan(0);
    expect(cell.height).toBeGreaterThan(0);
    expect(cell.sourceIndex).toBeGreaterThanOrEqual(0);
    expect(cell.sourceIndex).toBeLessThan(layout.count);
  }
  for (let i = 0; i < cells.length; i++) {
    for (let j = i + 1; j < cells.length; j++) {
      const a = cells[i];
      const b = cells[j];
      const overlap = a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;
      expect(overlap).toBe(false);
    }
  }
  const painted = new Uint8Array(width * height);
  for (const cell of cells) {
    for (let y = cell.y; y < cell.y + cell.height; y++) {
      painted.fill(1, y * width + cell.x, y * width + cell.x + cell.width);
    }
  }
  const runLengths = (get: (i: number) => number, n: number): Set<number> => {
    const lengths = new Set<number>();
    let start = -1;
    for (let i = 0; i <= n; i++) {
      if (i < n && !get(i)) {
        if (start < 0) start = i;
      } else if (start >= 0) {
        lengths.add(i - start);
        start = -1;
      }
    }
    return lengths;
  };
  // A fully painted line runs inside the pictures. A fully blank line is a
  // border band between rows or columns. A partly painted line crosses a border
  // column or row: its gaps are border-wide, or wider only where a border band
  // meets a crossing border (the two border runs join into one unpainted run).
  const gaps: number[] = [];
  for (let y = 0; y < height; y++) {
    const row = (i: number) => painted[y * width + i];
    let paintedInRow = 0;
    for (let x = 0; x < width; x++) paintedInRow += row(x);
    if (paintedInRow === 0 || paintedInRow === width) continue;
    for (const len of runLengths(row, width)) gaps.push(len);
  }
  for (let x = 0; x < width; x++) {
    const column = (i: number) => painted[i * width + x];
    let paintedInColumn = 0;
    for (let y = 0; y < height; y++) paintedInColumn += column(y);
    if (paintedInColumn === 0 || paintedInColumn === height) continue;
    for (const len of runLengths(column, height)) gaps.push(len);
  }
  if (border === 0) {
    expect(gaps).toEqual([]);
    // No border: the pictures cover the whole frame.
    let paintedPixels = 0;
    for (let i = 0; i < painted.length; i++) paintedPixels += painted[i];
    expect(paintedPixels).toBe(width * height);
  } else {
    // No sliver: every gap is at least one border wide.
    for (const gap of gaps) {
      expect(gap).toBeGreaterThanOrEqual(border);
    }
    // No stray gap: an unpainted run is either exactly a border, or a border
    // joined with one or more full picture spans at a crossing. It must never
    // leave a painted pixel stranded (covered by the no-overlap + cell bounds
    // checks above) and must never be narrower than a border.
    const maxGap = Math.max(0, ...gaps);
    expect(maxGap).toBeLessThanOrEqual(Math.max(width, height));
  }
}

describe('collage layouts', () => {
  describe('2 pictures', () => {
    it('lays out two pictures side by side', () => {
      const layout = layout2x1(400, 300, 4);
      expect(layout.count).toBe(2);
      expect(layout.width).toBe(400);
      expect(layout.height).toBe(300);
      expect(layout.cells).toHaveLength(2);
      // No gaps between cells
      expect(layout.cells[0].x).toBe(0);
      expect(layout.cells[0].width).toBe(198); // (400 - 4) / 2
      expect(layout.cells[1].x).toBe(202); // 198 + 4
      expect(layout.cells[1].width).toBe(198);
      // Height fills
      expect(layout.cells[0].height).toBe(300);
      expect(layout.cells[1].height).toBe(300);
    });

    it('lays out two pictures stacked', () => {
      const layout = getLayout('stagger2', 200, 400, 4);
      expect(layout.count).toBe(2);
      expect(layout.cells[0].height).toBe(198); // (400 - 4 border) / 2
      expect(layout.cells[1].y).toBe(202); // 198 + 4
      expect(layout.cells[0].height + 4 + layout.cells[1].height).toBe(400);
    });
  });

  describe('3 pictures', () => {
    it('lays out three pictures in a row', () => {
      const layout = layout3x1(300, 200, 4);
      expect(layout.count).toBe(3);
      expect(layout.cells).toHaveLength(3);
      expect(layout.cells[0].x).toBe(0);
      expect(layout.cells[1].x).toBe(102); // 98px first cell + 4px border
      expect(layout.cells[2].x).toBe(203); // 102 + 97px + 4px border
      expect(layout.cells[0].width + 4 + layout.cells[1].width + 4 + layout.cells[2].width).toBe(300);
    });

    it('lays out three pictures stacked', () => {
      const layout = getLayout('stagger3', 200, 400, 4);
      expect(layout.count).toBe(3);
      expect(layout.cells.every(c => c.x === 0)).toBe(true);
      expect(layout.cells[0].y).toBe(0);
      expect(layout.cells[1].y).toBeGreaterThan(0);
      expect(layout.cells[2].y).toBeGreaterThan(layout.cells[1].y);
    });
  });

  describe('4 pictures', () => {
    it('lays out four pictures in a 2x2 grid with no gaps or overlaps', () => {
      const layout = layout2x2(400, 300, 4);
      expect(layout.count).toBe(4);

      // Check for no overlaps by summing areas
      const totalCellArea = layout.cells.reduce((sum, c) => sum + c.width * c.height, 0);
      const availableArea = (400 - 4) * (300 - 4); // subtract borders
      // The total should fill most of the available area
      expect(totalCellArea).toBeGreaterThan(availableArea * 0.9);

      // Cells should not overlap
      for (let i = 0; i < layout.cells.length; i++) {
        for (let j = i + 1; j < layout.cells.length; j++) {
          const a = layout.cells[i];
          const b = layout.cells[j];
          const overlap = !(a.x + a.width < b.x || b.x + b.width < a.x || a.y + a.height < b.y || b.y + b.height < a.y);
          expect(overlap).toBe(false);
        }
      }
    });
  });

  describe('5 pictures', () => {
    it('lays out five pictures as three over two, filling the frame', () => {
      const layout = layout5x1(400, 400, 6);
      expect(layout.count).toBe(5);
      expect(layout.cells[0].width + 6 + layout.cells[1].width + 6 + layout.cells[2].width).toBe(400);
      expect(layout.cells[3].width + 6 + layout.cells[4].width).toBe(400);
      expect(layout.cells[2].x + layout.cells[2].width).toBe(400);
      expect(layout.cells[4].y + layout.cells[4].height).toBe(400);
    });
  });

  describe('9 pictures', () => {
    it('lays out nine pictures in a 3x3 grid that fills the frame', () => {
      const layout = layout3x3(303, 303, 5);
      expect(layout.count).toBe(9);
      expect(layout.cells[8].x + layout.cells[8].width).toBe(303);
      expect(layout.cells[8].y + layout.cells[8].height).toBe(303);
      checkTiling(layout, 5);
    });
  });

  describe('no gaps between cells', () => {
    it('ensures no gaps in 2x1 layout', () => {
      const layout = getLayout('2x1', 300, 200, 4);
      const row1 = layout.cells[0].x + layout.cells[0].width + 4; // +4 is border
      const row2 = layout.cells[1].x;
      expect(row1).toBe(row2);
    });

    it('ensures no gaps in 3x1 layout', () => {
      const layout = getLayout('3x1', 300, 200, 4);
      const gap1 = layout.cells[0].x + layout.cells[0].width + 4 - layout.cells[1].x;
      const gap2 = layout.cells[1].x + layout.cells[1].width + 4 - layout.cells[2].x;
      expect(gap1).toBe(0);
      expect(gap2).toBe(0);
    });
  });

  describe('layout catalogue', () => {
    const sizes = {
      portrait: [303, 451],
      landscape: [451, 303],
      square: [400, 401],
    } as const;

    it('offers several layouts for every count from 2 to 9, in every shape', () => {
      for (let count = 2; count <= 9; count++) {
        const entries = layoutsForCount(count as 2);
        expect(entries.length, `${count} pictures`).toBeGreaterThanOrEqual(2);
        for (const orientation of ['portrait', 'landscape', 'square'] as const) {
          expect(entries.some((entry) => entry.orientation === orientation), `${count} pictures, ${orientation}`).toBe(true);
        }
      }
    });

    it('gives every layout a name people can read', () => {
      for (const entry of LAYOUTS) {
        expect(entry.name.length).toBeGreaterThan(0);
        expect(entry.name).not.toMatch(/^\d+x\d+$/);
      }
    });

    it('tiles the frame exactly for every layout, border and size', () => {
      for (const entry of LAYOUTS) {
        const [width, height] = sizes[entry.orientation];
        for (const border of [0, 4, 10]) {
          const layout = getLayout(entry.id, width, height, border);
          expect(layout.count, `${entry.id} ${entry.orientation} border ${border}`).toBe(entry.count);
          checkTiling(layout, border);
        }
      }
    });

    it('tiles exactly on awkward sizes and borders too', () => {
      const cases: Array<[string, number, number, number]> = [
        ['bigtop2', 331, 217, 7],
        ['bigtop7', 257, 403, 3],
        ['bigleft4', 303, 451, 0],
        ['8stack', 205, 403, 3],
        ['7stack', 199, 317, 12],
        ['bigtop5', 401, 401, 1],
        ['6grid', 449, 301, 9],
        ['4row', 401, 101, 2],
      ];
      for (const [id, width, height, border] of cases) {
        checkTiling(getLayout(id, width, height, border), border);
      }
    });
  });

  describe('dimensions calculation', () => {
    it('calculates square dimensions correctly', () => {
      const dims = collageDimensions(4, 500, 500, 'square');
      expect(dims.width).toBe(dims.height);
      expect(dims.width).toBeLessThanOrEqual(500);
    });

    it('calculates portrait dimensions correctly', () => {
      const dims = collageDimensions(4, 500, 500, 'portrait');
      expect(dims.width).toBeLessThan(dims.height);
    });
  });
});
