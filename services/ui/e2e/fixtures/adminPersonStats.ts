/** One made-up person as `GET /api/profile/admin/<person>` answers (docs/PROFILE_STATS.md). */
const now = Date.now();
export const iso = (ms: number) => new Date(now - ms).toISOString();
export const day = (n: number) => new Date(now - n * 86400000).toISOString().slice(0, 10);

export const STATS = {
  username: 'kit',
  person: { username: 'kit', display_name: 'Kit Longname-Example' },
  flags: [
    { area: 'bible', level: 'watch', text: 'Bible reading streak has stopped (best was 12 days).' },
    { area: 'screen', level: 'watch', text: 'Screen time is up 48 min a day on last week.' },
    { area: 'jarvis', level: 'fix', text: '2 things asked for that Jarvis cannot do yet.' },
  ],
  profile: { username: 'kit', own: true, person: { username: 'kit', display_name: 'Kit Longname-Example' }, cards: [
    { area: 'bible', state: 'ok', data: { streak_current: 0, streak_longest: 12, days_read: 40, chapters_read: 80, books_read: 2,
      achievements: [], points: 60, quiz_today: null, window: [] } },
    { area: 'garden', state: 'ok', data: { streak_current: 2, streak_longest: 4, care_logs: 9, achievements: [], points: 5 } },
    { area: 'jarvis_use', state: 'unavailable', data: null, reason: 'This part of Jarvis is not answering.' },
  ] },
  sections: {
    voice: { state: 'ok', data: {
      days: 30, total: 214, outcomes: { ok: 190, timeout: 9, error: 4, tool_failure: 8, offline: 3, queued: 12 },
      latency: { buckets: { '<1000': 80, '<2000': 70, '<4000': 40, '<8000': 15, '<15000': 9 }, p50_ms: 2000, p90_ms: 8000 },
      per_day: Array.from({ length: 14 }, (_, i) => ({ day: day(13 - i), total: 15, ok: 13, failed: i % 3 })),
      tools: [{ tool: 'set_oven_temperature_on_the_kitchen_range', failures: 5, calls: 6 }, { tool: 'calendar_read', failures: 3, calls: 40 }],
      slow_hours: [{ hour: 7, slow: 6, total: 20 }, { hour: 19, slow: 4, total: 30 }],
    } },
    usage: { state: 'ok', data: {
      devices: [
        { label: "Kit's phone with a long name", kind: 'phone', model: 'Phone 9', manufacturer: 'Maker', os_version: '15', app_version: '2.1.0', last_seen_at: iso(3600_000) },
        { label: 'Old tablet', kind: 'tablet', app_version: '1.9.0', last_seen_at: iso(9 * 86400000) },
      ],
      features: [{ feature: 'bible', kind: 'app', uses: 40, last_used_at: iso(3600_000) }, { feature: 'recipes', kind: 'app', uses: 3, last_used_at: iso(50 * 86400000) }],
      capability_gaps: [{ capability: 'set_oven', kind: 'assistant', request: 'preheat the oven to four hundred', occurrences: 3, resolved: false }],
      conversations: { total: 12, per_day: [{ day: day(1), count: 5 }, { day: day(0), count: 7 }], features: [{ feature: 'weather', count: 6 }] },
      events: { app_open: 30 }, app_opens_per_day: [{ day: day(0), count: 4 }],
    } },
    collector: { state: 'ok', data: { devices: [{ device_name: "Kit's phone", problems: [{ kind: 'permission', what: 'read_sms' }, { kind: 'worker', what: 'usage_sync', state: 'CANCELLED' }] }], staleness: {}, problem_count: 2 } },
    features: { state: 'ok', data: { since: day(30), counts: { media: 90, bible: 44, game: 20 } } },
    screen: { state: 'ok', data: { days: Array.from({ length: 14 }, (_, i) => ({ day: day(13 - i), minutes: 60 + i * 9, sessions: 10 })) } },
    guardian: { state: 'ok', data: { concerns: 2, levels: { high: 1, low: 1 }, recap_headline: 'A calm week with more reading.' } },
    logs: { state: 'unavailable', reason: 'This part of Jarvis is not answering.' },
  },
};
