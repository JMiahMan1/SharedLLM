/**
 * The shopping list for the week's plan.
 *
 * Recipes are Notes-compatible markdown and their ingredients are checkbox
 * lines. The list is generated from the planned recipes, merging identical
 * items; regenerating keeps whatever was already ticked off (matched by item
 * text) so a mid-week refresh does not lose progress.
 */

import { withShareNote } from './verseShare';

export const SHOPPING_TITLE = 'Shopping list';
export const SHOPPING_PATH = 'Recipes/Shopping list.md';
/** Where saves once went by mistake (see shoppingListStore). */
export const LEGACY_SHOPPING_PATH = 'Recipes/Shopping-list.md';

const CHECKBOX = /^-\s*\[([ xX])\]\s*(.+?)\s*$/;
const PLAIN = /^-\s+(?!\[)(.+?)\s*$/;

export interface ShoppingItem {
  text: string;
  checked: boolean;
}

export function normalizeItem(text: string): string {
  return text.trim().toLowerCase().replace(/\s+/g, ' ');
}

/** The ingredient lines of a recipe note (checkbox or plain bullets). */
export function ingredientLines(body: string): string[] {
  const out: string[] = [];
  for (const line of body.split('\n')) {
    const checkbox = CHECKBOX.exec(line);
    if (checkbox) {
      const text = checkbox[2].trim();
      if (text) out.push(text);
      continue;
    }
    const plain = PLAIN.exec(line);
    if (plain) {
      const text = plain[1].trim();
      if (text) out.push(text);
    }
  }
  return out;
}

/** The rows of a shopping list note. */
export function parseShoppingList(body: string): ShoppingItem[] {
  const out: ShoppingItem[] = [];
  for (const line of body.split('\n')) {
    const checkbox = CHECKBOX.exec(line);
    if (checkbox) {
      const text = checkbox[2].trim();
      if (text) out.push({ text, checked: checkbox[1].toLowerCase() === 'x' });
      continue;
    }
    const plain = PLAIN.exec(line);
    if (plain) {
      const text = plain[1].trim();
      if (text) out.push({ text, checked: false });
    }
  }
  return out;
}

/**
 * Build the list: ingredients merged by text, ticks kept by text, and
 * anything already ticked that dropped off the plan stays, still ticked.
 */
export function buildShoppingList(previousBody: string, ingredientTexts: string[]): string {
  const previous = parseShoppingList(previousBody);
  const ticked = new Map<string, boolean>();
  for (const item of previous) ticked.set(normalizeItem(item.text), item.checked);

  const rows: ShoppingItem[] = [];
  const seen = new Set<string>();
  for (const raw of ingredientTexts) {
    const key = normalizeItem(raw);
    if (!key || seen.has(key)) continue;
    seen.add(key);
    rows.push({ text: raw.trim(), checked: ticked.get(key) ?? false });
  }
  for (const item of previous) {
    const key = normalizeItem(item.text);
    if (item.checked && key && !seen.has(key)) {
      seen.add(key);
      rows.push({ text: item.text, checked: true });
    }
  }

  const lines = ['#shopping-list', ''];
  for (const row of rows) lines.push(`- [${row.checked ? 'x' : ' '}] ${row.text}`);
  if (rows.length === 0) lines.push('Nothing to buy yet - plan some dinners first.');
  lines.push('');
  lines.push("Made from the week's plan (`Meal plan`).");
  return lines.join('\n');
}

/** The list note for these rows, as the shopping list tab edits it (ticks, added and cleared items). */
export function writeShoppingList(rows: ShoppingItem[]): string {
  const lines = ['#shopping-list', ''];
  for (const row of rows) lines.push(`- [${row.checked ? 'x' : ' '}] ${row.text.trim()}`);
  if (rows.length === 0) lines.push('Nothing to buy yet - plan some dinners first.');
  lines.push('');
  lines.push("Made from the week's plan (`Meal plan`).");
  return lines.join('\n');
}

/** The chat message a shared shopping list becomes (short by design). */
export function shoppingShareText(body: string, note?: string): string {
  const items = parseShoppingList(body);
  const shown = items.slice(0, 25).map((item) => `- [${item.checked ? 'x' : ' '}] ${item.text}`);
  const more = items.length - shown.length;
  let list: string;
  if (items.length === 0) {
    list = '🛒 The shopping list is empty.';
  } else {
    list = `🛒 Shopping list:\n${shown.join('\n')}`;
    if (more > 0) list += `\n...and ${more} more.`;
  }
  return withShareNote(list, note);
}

/**
 * Cross-reference shopping list items against harvest-ready garden produce.
 *
 * Uses word-boundary matching so `"pea"` does NOT match `"peanut"` or
 * `"peach"`, while `"basil"` matches `"1 cup fresh basil leaves"`. Returns
 * the set of normalized shopping-list item texts that have a match among the
 * garden's culinary aliases. Never throws when garden items are empty.
 */
export function matchGardenItems(
  items: ShoppingItem[],
  gardenItems: Array<{ culinary_aliases?: string[] | null }>,
): Set<string> {
  const matched = new Set<string>();
  if (!items.length || !gardenItems.length) return matched;

  // Build a flat list of normalized alias words per garden item.
  const aliases: string[] = [];
  for (const gi of gardenItems) {
    for (const alias of gi.culinary_aliases ?? []) {
      aliases.push(alias.trim().toLowerCase());
    }
  }

  for (const item of items) {
    const text = normalizeItem(item.text);
    if (!text) continue;
    for (const alias of aliases) {
      if (!alias) continue;
      // Multi-word alias: every whole word must appear in the item text.
      if (alias.split(' ').every((part) => wordInText(part, text))) {
        matched.add(text);
        break;
      }
    }
  }
  return matched;
}

/** Whole-word check: does `word` appear as a standalone word in `text`? */
function wordInText(word: string, text: string): boolean {
  return new RegExp(`\\b${escapeRegExp(word)}\\b`, 'i').test(text);
}

/** Escape a string for use in a regex. */
function escapeRegExp(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}
