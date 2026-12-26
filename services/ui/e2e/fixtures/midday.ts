/**
 * A time zone in which it is noon now, for tests about "today": run just after
 * midnight, a picture sent two minutes ago is rightly from yesterday.
 * Use as `test.use({ timezoneId: MIDDAY_ZONE })`.
 */
const ahead = 12 - new Date().getUTCHours();
// The names of these zones carry the opposite sign.
export const MIDDAY_ZONE = `Etc/GMT${ahead > 0 ? '-' : '+'}${Math.abs(ahead)}`;
