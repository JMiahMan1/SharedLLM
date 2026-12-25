import { describe, expect, it } from 'vitest';
import { getLayout, layout2x1, layout2x2, layout3x1, layout3x3, layout5x1, LAYOUTS, collageDimensions } from './layouts';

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