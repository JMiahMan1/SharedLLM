import { describe, expect, it } from 'vitest';

import { PLAN_DAYS, buildMealPlan, emptyPlan, parseMealPlan, planLevel, planShareText } from '../lib/mealPlan';

const STORED = [
  '# Meal plan',
  'Category: Recipes',
  'Tags: #meal-plan',
  '',
  '- [ ] Mon \u00b7 Chicken Chili',
  '- [x] Tue \u00b7 Pancakes',
  '- [ ] Wed',
  '',
  'Some stray line',
].join('\n');

describe('mealPlan', () => {
  it('parses day lines and ignores everything else', () => {
    const plan = parseMealPlan(STORED);
    expect(plan.Mon).toEqual({ title: 'Chicken Chili', cooked: false });
    expect(plan.Tue).toEqual({ title: 'Pancakes', cooked: true });
    expect(plan.Wed).toEqual({ title: null, cooked: false });
    for (const day of PLAN_DAYS.slice(3)) {
      expect(plan[day]).toEqual({ title: null, cooked: false });
    }
  });

  it('round-trips through buildMealPlan', () => {
    const plan = parseMealPlan(STORED);
    const body = buildMealPlan(plan);
    expect(body.startsWith('#meal-plan')).toBe(true);
    expect(body).toContain('- [ ] Mon \u00b7 Chicken Chili');
    expect(body).toContain('- [x] Tue \u00b7 Pancakes');
    expect(parseMealPlan(body)).toEqual(plan);
  });

  it('reads pipe-separated day lines as well as middle-dot saved plans', () => {
    const pipePlan = [
      '# Meal plan',
      'Tags: #meal-plan',
      '',
      '- [x] Mon | Chicken Chili',
      '- [ ] Tue | Beef tacos',
      '- [ ] Wed',
    ].join('\n');
    const plan = parseMealPlan(pipePlan);
    expect(plan.Mon).toEqual({ title: 'Chicken Chili', cooked: true });
    expect(plan.Tue).toEqual({ title: 'Beef tacos', cooked: false });
    expect(plan.Wed).toEqual({ title: null, cooked: false });

    // Saved notes keep the original middle-dot format and still round-trip.
    const body = buildMealPlan(plan);
    expect(body).toContain('- [ ] Tue \u00b7 Beef tacos');
    expect(parseMealPlan(body)).toEqual(plan);
  });

  it('reads the exact pipe-formatted meal plan used by the library E2E mock', () => {
    // Mirrors services/ui/e2e/fixtures/libraryPagesMocks.ts MEAL_PLAN: the recipes
    // "This week" view reads titles through parseMealPlan, so Beef tacos must survive.
    const mockBody = [
      '# Meal plan', 'Category: Recipes', '', '#meal-plan', '',
      '- [x] Mon | Roast chicken with garden herbs and a very long note about how to make it properly',
      '- [ ] Tue | Beef tacos',
      '- [ ] Wed',
      '- [ ] Thu | A-recipe-name-so-long-it-has-no-place-to-break-and-would-push-a-row-wide',
      '- [ ] Fri | Pancakes',
      '- [ ] Sat',
      '- [ ] Sun',
    ].join('\n');

    const plan = parseMealPlan(mockBody);
    expect(plan.Tue).toEqual({ title: 'Beef tacos', cooked: false });
    expect(plan.Mon.cooked).toBe(true);
    expect(plan.Mon.title).toContain('Roast chicken');
    expect(plan.Thu.title).toContain('no-place-to-break');
  });

  it('reads the level tag from a stored recipe', () => {
    const body = '# Pancakes\nCategory: Recipes\nTags: #level-2 #30-minutes\n\nflour';
    expect(planLevel(body)).toBe('2');
    expect(planLevel('no tags here')).toBe('');
  });

  it('starts from an empty plan', () => {
    const plan = emptyPlan();
    for (const day of PLAN_DAYS) {
      expect(plan[day]).toEqual({ title: null, cooked: false });
    }
  });

  it('writes a shareable week of dinners with an optional note', () => {
    const plan = emptyPlan();
    plan.Mon = { title: 'Chicken Chili', cooked: false };
    plan.Tue = { title: 'Pancakes', cooked: true };

    const text = planShareText(plan, 'dinner vote?');
    expect(text.startsWith('dinner vote?\n\n')).toBe(true);
    expect(text).toContain("🍽 This week's dinners:");
    expect(text).toContain('- Mon | Chicken Chili');
    expect(text).toContain('- Tue | Pancakes (cooked)');

    expect(planShareText(emptyPlan())).toBe('🍽 This week has no dinners planned yet.');
  });
});
