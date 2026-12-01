import type { GuardianLocks, GuardianLockSession, GuardianUnlockRecord } from '../../types/api';

/** The reasons a device locks, in the order the chart stacks them. */
export const LOCK_REASONS: Array<{ key: string; label: string; color: string }> = [
  { key: 'bedtime', label: 'Bedtime', color: '#6366f1' },
  { key: 'school', label: 'School', color: '#0ea5e9' },
  { key: 'limit', label: 'Daily limit', color: '#f59e0b' },
  { key: 'paused', label: 'Paused', color: '#14b8a6' },
  { key: 'chores', label: 'Chores', color: '#a855f7' },
  { key: 'offline', label: 'Offline', color: '#64748b' },
  { key: 'kiosk', label: 'Kiosk', color: '#ec4899' },
  { key: 'unknown', label: 'Other', color: '#94a3b8' },
];
export const REASON_WORDS = Object.fromEntries(LOCK_REASONS.map((r) => [r.key, r.label]));

export const UNLOCK_KIND_WORDS: Record<string, string> = {
  unlock_request: 'unlock request',
  time_request: 'asked-for time',
  bonus: 'bonus time',
  pause_lifted: 'pause lifted',
  app_unblock: 'app opened',
  offline_code: 'offline code',
};

const timeWord = (iso: string) => new Date(iso).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
const dayWord = (iso: string) => new Date(iso).toLocaleDateString(undefined, { weekday: 'short' });

export const reasonWord = (reason: string | null | undefined) => REASON_WORDS[reason || 'unknown'] || 'Other';

/** "9:20 PM -> 6:00 AM", with the day named when the lock crosses midnight. */
export function lockWhen(start: string | null, end: string | null): string {
  if (!start && !end) return 'time not known';
  if (!start) return `ends ${timeWord(end!)}`;
  if (!end) return `${timeWord(start)} to still locked`;
  const a = new Date(start);
  const b = new Date(end);
  const sameDay = a.toDateString() === b.toDateString();
  return sameDay
    ? `${timeWord(start)} to ${timeWord(end)}`
    : `${dayWord(start)} ${timeWord(start)} to ${dayWord(end)} ${timeWord(end)}`;
}

/** How a lock ended, in a parent's words ("Dad gave 30 min", "expired"). */
export function lockEnding(session: GuardianLockSession, unlocks: GuardianUnlockRecord[] = []): string {
  if (!session.end && session.open) return 'still locked';
  if (session.how === 'expired') return 'ended: expired';
  if (session.how === 'pause_lifted') return 'ended: pause lifted';
  if (session.how === 'offline_code') return "ended: unlocked with a parent's offline code";
  if (session.how === 'bluetooth') return 'ended: Bluetooth arrived';
  if (session.how === 'rules_changed') return 'ended: rules changed';
  if (session.how === 'parent_unlock') return `ended: unlocked by ${session.unlocked_by || 'a parent'}`;
  if (session.how === 'time_granted') {
    const at = session.end ? new Date(session.end).getTime() : Number.POSITIVE_INFINITY;
    const unlock = unlocks.find((u) => {
      if (u.kind !== 'time_request' && u.kind !== 'bonus') return false;
      if (session.unlocked_by && u.parent !== session.unlocked_by) return false;
      const when = new Date(u.at).getTime();
      const start = session.start ? new Date(session.start).getTime() : at;
      return when >= start && when <= at;
    });
    const minutes = typeof unlock?.minutes === 'number' ? unlock.minutes : null;
    return `ended: ${session.unlocked_by || 'a parent'} gave ${minutes ? `${minutes} min` : 'extra time'}`;
  }
  if (session.end) return 'ended: not known';
  return 'still locked';
}

/** The last ``days`` as chart rows, one key per reason plus the parent-unlock line. */
export function chartRows(history: GuardianLocks): Array<Record<string, string | number>> {
  return history.daily.map((day) => {
    const row: Record<string, string | number> = {
      day: day.day,
      label: new Date(`${day.day}T12:00:00`).toLocaleDateString(undefined, { weekday: 'short' }),
      parent_unlocks: day.parent_unlocks,
    };
    for (const reason of LOCK_REASONS) row[reason.key] = day.by_reason[reason.key] || 0;
    return row;
  });
}
