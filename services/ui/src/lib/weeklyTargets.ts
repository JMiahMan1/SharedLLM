/**
 * The two nutrition targets the weekly dinners panel takes, remembered on
 * this device so nobody types them again each week.
 *
 * They are kept per account (a household shares one browser, and one person's
 * 450 kcal target is not another's), in the same "read a string, never throw"
 * shape as the cookbook's other saved choices (see `sendAsPref`). Storage that
 * is missing or blocked simply means no target, so the panel asks again.
 */

export interface WeeklyTargets {
  /** Calories per serving, as typed. Empty means no target. */
  calories: string;
  /** Protein per serving in grams, as typed. Empty means no target. */
  protein: string;
}

export const WEEKLY_TARGETS_KEY = 'jarvis-weekly-dinner-targets';

export const NO_TARGETS: WeeklyTargets = { calories: '', protein: '' };

/** The stored targets for one account; blanks when nothing is saved. */
export function readWeeklyTargets(account: string): WeeklyTargets {
  try {
    const raw = JSON.parse(localStorage.getItem(WEEKLY_TARGETS_KEY) || '{}') as Record<string, Partial<WeeklyTargets>>;
    const mine = raw?.[account];
    if (!mine) return NO_TARGETS;
    return { calories: String(mine.calories ?? ''), protein: String(mine.protein ?? '') };
  } catch {
    return NO_TARGETS;
  }
}

/** Remember one account's targets. A failure only lasts this visit. */
export function writeWeeklyTargets(account: string, targets: WeeklyTargets): void {
  try {
    const raw = JSON.parse(localStorage.getItem(WEEKLY_TARGETS_KEY) || '{}') as Record<string, WeeklyTargets>;
    localStorage.setItem(WEEKLY_TARGETS_KEY, JSON.stringify({ ...raw, [account]: targets }));
  } catch {
    // Private mode or full storage: the targets last this visit only.
  }
}

/** Forget one account's targets; the next visit starts with empty boxes. */
export function clearWeeklyTargets(account: string): void {
  try {
    const raw = JSON.parse(localStorage.getItem(WEEKLY_TARGETS_KEY) || '{}') as Record<string, WeeklyTargets>;
    delete raw[account];
    localStorage.setItem(WEEKLY_TARGETS_KEY, JSON.stringify(raw));
  } catch {
    // Nothing stored, or storage blocked: already clear.
  }
}

export interface TargetReading {
  /** The number to ask for, or null when nothing should be asked. */
  value: number | null;
  /** A short line under the box when what was typed cannot be used. */
  hint: string | null;
}

/**
 * What a typed target means: a whole number of the unit, or nothing.
 *
 * An empty box is not an error - it means "no target". Anything else that is
 * not a positive number (0, -3, "abc") sends nothing at all and says why, so
 * the kitchen never asks the cookbook for a 0 kcal dinner.
 */
export function readTarget(text: string, unit: 'kcal' | 'g'): TargetReading {
  const trimmed = text.trim();
  if (trimmed === '') return { value: null, hint: null };
  const value = Number(trimmed);
  if (!Number.isFinite(value) || value <= 0) {
    return { value: null, hint: unit === 'kcal' ? 'Enter calories above 0, or leave it empty.' : 'Enter protein above 0, or leave it empty.' };
  }
  return { value: Math.round(value), hint: null };
}
