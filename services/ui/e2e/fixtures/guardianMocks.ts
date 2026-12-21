/**
 * The Guardian page's Time & limits card reads identity's
 * GET /api/guardian/insights/<username> (services/identity/main.py): the last
 * 14 days, their summary and the suggestions that follow. Aggregate numbers
 * only, never content. The shape is GuardianInsights in src/types/api.ts.
 */
export function guardianInsights(username: string, days = 14) {
  const daily = Array.from({ length: days }, (_, i) => {
    const d = new Date();
    d.setDate(d.getDate() - (days - 1 - i)); // oldest first, as identity sends them
    const day = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    return {
      day, limit_min: 120, used_min: 95, over_min: 0, under_min: 25,
      extra_min: 0, extra_used_min: 0, extra_count: 0,
      requests_made: 1, requests_granted: 1, requests_declined: 0, requests_expired: 0, requests_pending: 0,
      avg_decision_s: 600, locks: 1, locked_minutes: 25, app_blocks: 0,
      locks_by_reason: { limit: 1 }, reason_minutes: { limit: 25 },
      unlocks_by_kind: { bonus: 1 }, unlocks_by_parent: { Dad: 1 }, app_limit_hits: {},
      top_apps: [], first_use: null, last_use: null, bedtime_attempts: 0,
      usage_reported: true, device_seen: true, data_issue: false, extra_grants: [],
    };
  });
  return {
    username, days, daily,
    summary: {
      days, avg_used_min: 95, avg_extra_min: 0, extra_min: 0, extra_used_min: 0,
      requests_made: days, requests_granted: days, requests_declined: 0, requests_expired: 0, requests_pending: 0,
      approval_rate: 1, avg_decision_s: 600, locks: days, locked_minutes: 25 * days,
      locks_by_reason: { limit: days }, reason_minutes: { limit: 25 * days },
      unlocks_by_kind: { bonus: days }, unlocks_by_parent: { Dad: days }, app_limit_hits: {},
      data_issues: [],
    },
    insights: [],
    rules: { daily_limit_min: 120, bedtime_start: '21:00', bedtime_end: '07:00' },
  };
}

/**
 * The Locks card reads identity's GET /api/guardian/locks/<username> (the last
 * 7 days of locks, app blocks and parent unlocks). An empty history: no
 * sessions and nothing blocked, so the card shows its empty state. The shape
 * is GuardianLocks in src/types/api.ts.
 */
export function guardianLocks(username: string, days = 7) {
  const daily = Array.from({ length: days }, (_, i) => {
    const d = new Date();
    d.setDate(d.getDate() - (days - 1 - i));
    const day = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    return { day, locks: 0, locked_minutes: 0, parent_unlocks: 0, by_reason: {}, by_unlock_kind: {}, app_blocks: 0 };
  });
  return {
    username, days,
    from: daily[0]?.day ?? '', to: daily[daily.length - 1]?.day ?? '',
    sessions: [], app_blocks: [], unlocks: [], daily,
    summary: {
      locks: 0, locked_minutes: 0, parent_unlocks: 0, average_unlock_minutes: null,
      by_reason: {}, reason_minutes: {}, by_unlock_kind: {}, by_parent: {},
      top_reason: null, blocked_apps: [], top_blocked_app: null,
    },
  };
}

/**
 * Whether the child's phone is still collecting calls, texts and screen time
 * (GET /api/guardian/collector-health/<username>). No devices reported, so
 * there is nothing stale to warn a parent about (CollectorHealth in
 * src/lib/collectorHealth.ts).
 */
export function guardianCollectorHealth() {
  return { devices: [], staleness: {} };
}

/**
 * Every Home Assistant entity locked against normal users, with its permit
 * list (GET /api/entity-protection, the Guardian page's Entity locks card).
 * Nothing is locked here, so the card shows its empty state. The shape is
 * EntityProtection in src/types/api.ts.
 */
export function entityProtections() {
  return [];
}
