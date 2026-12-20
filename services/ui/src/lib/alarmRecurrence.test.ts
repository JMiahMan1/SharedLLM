import { describe, expect, it } from 'vitest';
import {
  describeRecurrence,
  formatNextOccurrenceLabel,
  formatOccurrence,
  formatRelative,
  isRepeating,
  nextOccurrence,
  parseRecurrence,
  resolveDisplayOccurrence,
} from './alarmRecurrence';

describe('alarmRecurrence', () => {
  it('parses common recurrence rules', () => {
    expect(parseRecurrence('daily')?.kind).toBe('daily');
    expect(parseRecurrence('Daily')?.label).toBe('Daily');
    expect(parseRecurrence('weekdays')?.kind).toBe('weekdays');
    expect(parseRecurrence('weekends')?.kind).toBe('weekends');
    expect(parseRecurrence('weekly')?.kind).toBe('weekly');
    expect(parseRecurrence('biweekly')?.kind).toBe('biweekly');
    expect(parseRecurrence('monthly')?.kind).toBe('monthly');
    expect(parseRecurrence('yearly')?.kind).toBe('yearly');
    expect(parseRecurrence('every 2 hours')?.intervalMs).toBe(2 * 3_600_000);
    expect(parseRecurrence('every 15 minutes')?.label).toBe('Every 15 minutes');
    expect(parseRecurrence('every 1 day')?.intervalMs).toBe(86_400_000);
    expect(parseRecurrence('')).toBeNull();
    expect(parseRecurrence(undefined)).toBeNull();
  });

  it('detects repeating alarms', () => {
    expect(isRepeating('daily')).toBe(true);
    expect(isRepeating('  weekdays  ')).toBe(true);
    expect(isRepeating('')).toBe(false);
    expect(isRepeating(null)).toBe(false);
  });

  it('describes recurrence for display', () => {
    expect(describeRecurrence('weekdays')).toBe('Weekdays');
    expect(describeRecurrence('every 3 days')).toBe('Every 3 days');
    expect(describeRecurrence(null)).toBeNull();
  });

  it('returns a future anchor unchanged', () => {
    const anchor = new Date('2026-12-21T07:30:00');
    const now = new Date('2026-12-20T10:00:00');
    const next = nextOccurrence(anchor, 'daily', now);
    expect(next?.toISOString()).toBe(anchor.toISOString());
  });

  it('rolls a past daily alarm forward to the next day', () => {
    const anchor = new Date('2026-12-20T06:30:00');
    const now = new Date('2026-12-20T10:00:00');
    const next = nextOccurrence(anchor, 'daily', now);
    expect(next?.getFullYear()).toBe(2026);
    expect(next?.getMonth()).toBe(11); // Dec
    expect(next?.getDate()).toBe(21);
    expect(next?.getHours()).toBe(6);
    expect(next?.getMinutes()).toBe(30);
  });

  it('rolls a long-past daily alarm forward across many days', () => {
    const anchor = new Date('2026-12-01T06:30:00');
    const now = new Date('2026-12-20T10:00:00');
    const next = nextOccurrence(anchor, 'daily', now);
    expect(next?.getDate()).toBe(21);
    expect(next?.getHours()).toBe(6);
    expect(next?.getMinutes()).toBe(30);
  });

  it('advances weekdays over a weekend', () => {
    // Friday anchor, "now" is Saturday morning => next should be Monday.
    const anchor = new Date('2026-12-18T07:00:00'); // Fri
    const now = new Date('2026-12-19T08:00:00'); // Sat
    const next = nextOccurrence(anchor, 'weekdays', now);
    expect(next?.getDay()).toBe(1); // Monday
    expect(next?.getDate()).toBe(21);
    expect(next?.getHours()).toBe(7);
    expect(next?.getMinutes()).toBe(0);
  });

  it('advances weekends to Saturday/Sunday', () => {
    // Saturday anchor, now is Monday => next should be Saturday.
    const anchor = new Date('2026-12-19T09:00:00'); // Sat
    const now = new Date('2026-12-21T10:00:00'); // Mon
    const next = nextOccurrence(anchor, 'weekends', now);
    expect(next?.getDay()).toBe(6); // Saturday
    expect(next?.getDate()).toBe(26);
  });

  it('advances weekly preserving weekday and wall-clock time', () => {
    const anchor = new Date('2026-12-10T08:15:00'); // Thu
    const now = new Date('2026-12-20T10:00:00'); // Sun
    const next = nextOccurrence(anchor, 'weekly', now);
    expect(next?.getDay()).toBe(4); // Thursday
    expect(next?.getDate()).toBe(24);
    expect(next?.getHours()).toBe(8);
    expect(next?.getMinutes()).toBe(15);
  });

  it('advances monthly and clamps end-of-month', () => {
    const anchor = new Date('2026-01-31T09:00:00');
    const now = new Date('2026-02-15T10:00:00');
    const next = nextOccurrence(anchor, 'monthly', now);
    expect(next?.getMonth()).toBe(1); // Feb
    expect(next?.getDate()).toBe(28); // 2026 is not a leap year
    expect(next?.getHours()).toBe(9);
  });

  it('advances yearly across leap day', () => {
    const anchor = new Date('2024-02-29T07:00:00');
    const now = new Date('2025-03-01T00:00:00');
    const next = nextOccurrence(anchor, 'yearly', now);
    expect(next?.getFullYear()).toBe(2026);
    expect(next?.getMonth()).toBe(1);
    expect(next?.getDate()).toBe(28);
    expect(next?.getHours()).toBe(7);
  });

  it('advances fixed-interval rules by duration', () => {
    const anchor = new Date('2026-12-20T08:00:00');
    const now = new Date('2026-12-20T10:05:00');
    const next = nextOccurrence(anchor, 'every 2 hours', now);
    expect(next?.getHours()).toBe(12);
    expect(next?.getMinutes()).toBe(0);
  });

  it('is DST-safe for daily wall-clock time across spring forward', () => {
    // US spring forward 2026: 2026-03-08 02:00 jumps to 03:00 local.
    // Use explicit local dates; the test environment's local TZ may differ, so
    // we assert wall-clock preservation (hours/minutes) rather than absolute ms.
    const anchor = new Date(2026, 2, 7, 6, 30, 0); // Mar 7 06:30 local
    const now = new Date(2026, 2, 8, 7, 0, 0); // Mar 8 07:00 local (after DST jump in US zones)
    const next = nextOccurrence(anchor, 'daily', now);
    expect(next).not.toBeNull();
    expect(next?.getDate()).toBe(9);
    expect(next?.getHours()).toBe(6);
    expect(next?.getMinutes()).toBe(30);
  });

  it('is DST-safe for daily wall-clock time across fall back', () => {
    // US fall back 2026: 2026-11-01 02:00 repeats.
    const anchor = new Date(2026, 10, 1, 6, 30, 0); // Nov 1 06:30 local
    const now = new Date(2026, 10, 1, 7, 0, 0);
    const next = nextOccurrence(anchor, 'daily', now);
    expect(next).not.toBeNull();
    expect(next?.getDate()).toBe(2);
    expect(next?.getHours()).toBe(6);
    expect(next?.getMinutes()).toBe(30);
  });

  it('formats occurrence labels relative to today/tomorrow', () => {
    const now = new Date(2026, 11, 20, 12, 0, 0); // Dec 20 2026
    const today = new Date(2026, 11, 20, 18, 30, 0);
    const tomorrow = new Date(2026, 11, 21, 6, 30, 0);
    expect(formatOccurrence(today, now)).toMatch(/^Today, /);
    expect(formatOccurrence(tomorrow, now)).toMatch(/^Tomorrow, /);
  });

  it('formats relative countdowns', () => {
    const now = new Date('2026-12-20T10:00:00Z');
    expect(formatRelative(new Date('2026-12-20T10:00:20Z'), now)).toBe('in under a minute');
    expect(formatRelative(new Date('2026-12-20T10:45:00Z'), now)).toBe('in 45 min');
    expect(formatRelative(new Date('2026-12-20T17:12:00Z'), now)).toBe('in 7h 12m');
    expect(formatRelative(new Date('2026-12-19T10:00:00Z'), now)).toBeNull();
  });

  it('resolves a repeating past alarm to its next real occurrence', () => {
    const now = new Date('2026-12-20T10:00:00');
    const out = resolveDisplayOccurrence('2026-12-20T06:30:00', 'weekdays', now);
    expect(out.rolledForward).toBe(true);
    expect(out.recurrenceLabel).toBe('Weekdays');
    expect(out.next?.getDate()).toBe(21); // Monday
  });

  it('does not roll forward a one-shot alarm', () => {
    const now = new Date('2026-12-20T10:00:00');
    const out = resolveDisplayOccurrence('2026-12-20T06:30:00', null, now);
    expect(out.rolledForward).toBe(false);
    expect(out.recurrenceLabel).toBeNull();
    expect(out.next?.getDate()).toBe(20);
  });

  it('builds a full next-occurrence label for repeating alarms', () => {
    const now = new Date(2026, 11, 20, 10, 0, 0); // Sun Dec 20
    const out = formatNextOccurrenceLabel('2026-12-18T06:30:00', 'weekdays', now);
    expect(out.primary).toMatch(/Mon|Tomorrow/);
    expect(out.secondary).toBe('Repeats weekdays');
    expect(out.relative).toMatch(/^in /);
    expect(out.next).not.toBeNull();
  });
});
