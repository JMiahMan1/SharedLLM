import { describe, expect, it } from 'vitest';
import {
  DASHBOARD_CARDS,
  DEFAULT_DASHBOARD,
  cardSpanClass,
  dashboardPayload,
  moveCard,
  moveCardBy,
  resolveDashboard,
  setCardSize,
  setHidden,
  visibleCards,
} from './healthDashboard';
import type { HealthDashboardItem } from '../types/api';

describe('healthDashboard layout', () => {
  it('resolves every known card once, in catalog order, when nothing is stored', () => {
    const layout = resolveDashboard(null);
    expect(layout.map((card) => card.key)).toEqual(DASHBOARD_CARDS.map((card) => card.key));
    expect(layout.every((card) => card.size === 'medium')).toBe(true);
    expect(layout.find((card) => card.key === 'rings')?.hidden).toBe(false);
    expect(layout.find((card) => card.key === 'coach')?.hidden).toBe(true);
  });

  it('keeps a stored order first and appends cards added by a later release', () => {
    const layout = resolveDashboard([
      { key: 'steps', hidden: false, size: 'large' },
      { key: 'rings', hidden: true, size: 'small' },
    ]);
    expect(layout[0]).toMatchObject({ key: 'steps', size: 'large' });
    expect(layout[1]).toMatchObject({ key: 'rings', hidden: true, size: 'small' });
    expect(layout).toHaveLength(DASHBOARD_CARDS.length);
  });

  it('drops duplicates, unknown cards and malformed sizes instead of breaking the grid', () => {
    const layout = resolveDashboard([
      { key: 'steps', hidden: false, size: 'huge' as never },
      { key: 'steps', hidden: true, size: 'small' },
      { key: 'weight_loss', hidden: false, size: 'medium' } as never,
    ]);
    const steps = layout.filter((card) => card.key === 'steps');
    expect(steps).toHaveLength(1);
    expect(steps[0].size).toBe('medium');
  });

  it('moves a card to another card position without mutating the input', () => {
    const before = resolveDashboard(null);
    const after = moveCard(before, 'steps', 'rings');
    expect(after.findIndex((card) => card.key === 'steps')).toBeLessThan(
      after.findIndex((card) => card.key === 'rings'),
    );
    expect(before.findIndex((card) => card.key === 'steps')).toBeGreaterThan(
      before.findIndex((card) => card.key === 'rings'),
    );
  });

  it('moves one place among visible cards and steps over hidden cards', () => {
    const layout = resolveDashboard(null).map((card) =>
      card.key === 'steps' || card.key === 'readiness' ? { ...card, hidden: true } : card,
    );
    const visible = new Set(layout.filter((card) => !card.hidden).map((card) => card.key));
    // Rings, hidden Steps, Active Minutes: moving Active up lands before Rings.
    const after = moveCardBy(layout, 'active_minutes', -1, visible);
    expect(after.findIndex((card) => card.key === 'active_minutes')).toBeLessThan(
      after.findIndex((card) => card.key === 'rings'),
    );
    expect(after.find((card) => card.key === 'steps')?.hidden).toBe(true);
    expect(after.findIndex((card) => card.key === 'steps')).toBeGreaterThan(
      after.findIndex((card) => card.key === 'rings'),
    );
    expect(moveCardBy(after, 'active_minutes', -1, visible)).toBe(after);
  });

  it('changes visibility and size immutably', () => {
    const layout = DEFAULT_DASHBOARD;
    const hidden = setHidden(layout, 'rings', true);
    expect(hidden.find((card) => card.key === 'rings')?.hidden).toBe(true);
    expect(layout.find((card) => card.key === 'rings')?.hidden).toBe(false);
    const large = setCardSize(layout, 'steps', 'large');
    expect(large.find((card) => card.key === 'steps')?.size).toBe('large');
    expect(layout.find((card) => card.key === 'steps')?.size).toBe('medium');
  });

  it('filters hidden cards and sends only the persisted fields', () => {
    const layout: HealthDashboardItem[] = [
      { key: 'rings', label: 'Rings', hidden: false, size: 'small' },
      { key: 'steps', label: 'Steps', hidden: true, size: 'large' },
    ];
    expect(visibleCards(layout).map((card) => card.key)).toEqual(['rings']);
    expect(dashboardPayload(layout)).toEqual([
      { key: 'rings', hidden: false, size: 'small' },
      { key: 'steps', hidden: true, size: 'large' },
    ]);
  });

  it('maps each size to a width that never leaves one stretched desktop column', () => {
    expect(cardSpanClass('small')).toContain('xl:col-span-1');
    expect(cardSpanClass('medium')).toContain('xl:col-span-2');
    expect(cardSpanClass('large')).toContain('xl:col-span-4');
    expect(cardSpanClass('large')).toContain('lg:col-span-2');
  });
});
