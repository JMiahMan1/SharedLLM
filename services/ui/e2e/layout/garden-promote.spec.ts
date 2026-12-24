import { test, expect as baseExpect, type TestInfo } from '@playwright/test';
import { mockGarden, defaultStarts } from '../fixtures/gardenMocks';
import { settle, shot } from '../fixtures/pageAudit';

const expect = baseExpect.configure({ timeout: 15_000 });

const state = { starts: defaultStarts(), promoteBodies: [] as Array<Record<string, unknown>>, nextId: 100 };

test.beforeEach(async ({ page }) => {
  state.starts = defaultStarts();
  state.promoteBodies = [];
  state.nextId = 100;
  await mockGarden(page, state);
  await page.goto('/garden');
  await settle(page);
  await page.getByRole('tab', { name: 'Seeds' }).click();
});

test('seedlings: promote with and without packet @layout', async ({ page }, testInfo: TestInfo) => {
  // Promote with a packet (transplanted batch with packet)
  const transplantCard = page.getByRole('button', { name: 'Add to my plants' }).first();
  await transplantCard.click();
  await settle(page);
  expect(state.promoteBodies.length).toBeGreaterThan(0);
  const withPacket = state.promoteBodies[0];
  expect(withPacket.species_ref).toBe('tomato-brandywine');
  expect(withPacket.category).toBe('vegetable');

  // Promote without a packet -> opens form
  const homeSavedCard = page.locator('div').filter({ has: page.getByRole('heading', { name: 'Home-saved' }) }).first();
  await homeSavedCard.getByRole('button', { name: 'Add to my plants' }).click();
  await page.getByRole('dialog', { name: 'Promote to Plant' }).waitFor({ state: 'visible', timeout: 5000 });
  await page.locator('#promote-species-search').fill('tom');
  await page.getByRole('dialog', { name: 'Promote to Plant' }).getByText('Tomato').first().click();
  await page.getByRole('dialog', { name: 'Promote to Plant' }).getByRole('button', { name: 'Add to my plants' }).click();
  await settle(page);
  expect(state.promoteBodies.length).toBeGreaterThan(1);
  const withoutPacket = state.promoteBodies[state.promoteBodies.length - 1];
  expect(withoutPacket.species_ref).toBeTruthy();
  expect(withoutPacket.category).toBe('vegetable');
  await shot(page, testInfo, 'seedlings-promote');
});