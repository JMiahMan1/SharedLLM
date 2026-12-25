import type { ClinicianExport } from '../types/api';

/**
 * The health summary a person can hand to their doctor, as one self-contained
 * page: black on white, no scripts, nothing loaded from anywhere, so it prints
 * the same from a phone, a tablet or a saved file.
 */

const MEASUREMENTS: Record<string, string> = {
  weight: 'Weight',
  body_fat: 'Body fat',
  resting_hr: 'Resting heart rate',
  hrv: 'Heart rate variability',
  spo2: 'Blood oxygen',
};

const LEFT_OUT: Record<string, string> = {
  weight: 'weight',
  body_fat: 'body fat',
  calories: 'calories',
};

const LB_PER_KG = 2.20462;

function esc(value: unknown): string {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function words(value: string): string {
  return value.replace(/_/g, ' ');
}

/** A calendar day (YYYY-MM-DD) as the household writes it, never shifted by a time zone. */
export function dayText(day: string): string {
  const [year, month, date] = day.slice(0, 10).split('-').map(Number);
  if (!year || !month || !date) return day;
  return new Date(year, month - 1, date).toLocaleDateString([], { year: 'numeric', month: 'short', day: 'numeric' });
}

function instantText(value: string): string {
  const when = new Date(value);
  return Number.isNaN(when.getTime())
    ? value
    : when.toLocaleDateString([], { year: 'numeric', month: 'short', day: 'numeric' });
}

function clock(value: string | null): string {
  if (!value) return '-';
  const when = new Date(value);
  return Number.isNaN(when.getTime()) ? value : when.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

export function minutesText(minutes: number | null): string {
  if (minutes === null) return '-';
  const whole = Math.round(minutes);
  return `${Math.floor(whole / 60)} h ${whole % 60} min`;
}

function reading(value: number | null, unit: string, imperial: boolean): string {
  if (value === null) return '-';
  const rounded = Math.round(value * 10) / 10;
  if (unit === 'kg' && imperial) return `${(value * LB_PER_KG).toFixed(1)} lb (${rounded} kg)`;
  return unit === '%' ? `${rounded}%` : `${rounded} ${unit}`;
}

function heightText(cm: number | null, imperial: boolean): string | null {
  if (!cm) return null;
  if (!imperial) return `${Math.round(cm)} cm`;
  const inches = Math.round(cm / 2.54);
  return `${Math.floor(inches / 12)} ft ${inches % 12} in (${Math.round(cm)} cm)`;
}

function table(head: string[], rows: string[][]): string {
  return `<div class="wide"><table><thead><tr>${head.map((cell) => `<th scope="col">${esc(cell)}</th>`).join('')}</tr></thead>`
    + `<tbody>${rows.map((row) => `<tr>${row.map((cell, i) => (i === 0 ? `<th scope="row">${esc(cell)}</th>` : `<td data-label="${esc(head[i])}">${esc(cell)}</td>`)).join('')}</tr>`).join('')}</tbody></table></div>`;
}

function section(title: string, body: string): string {
  return `<section><h2>${esc(title)}</h2>${body}</section>`;
}

const none = (what: string) => `<p class="none">${esc(what)}</p>`;

function measurements(data: ClinicianExport, imperial: boolean): string {
  const taken = Object.entries(data.measurements).filter(([, m]) => m.latest);
  if (!taken.length) return none('No measurements were recorded in this period.');
  const rows = taken.map(([key, m]) => [
    MEASUREMENTS[key] ?? words(key),
    `${reading(m.latest!.value, m.unit, imperial)}, ${instantText(m.latest!.recorded_at)}`,
    `${reading(m.min, m.unit, imperial)} to ${reading(m.max, m.unit, imperial)}`,
    String(m.count),
  ]);
  const trends = taken.filter(([, m]) => m.trend.length > 1);
  const weeks = [...new Set(trends.flatMap(([, m]) => m.trend.map((point) => point.week_start)))].sort();
  const trend = trends.length
    ? `<h3>Middle value of each week</h3>${table(
      ['Week of', ...trends.map(([key]) => MEASUREMENTS[key] ?? words(key))],
      weeks.map((week) => [
        dayText(week),
        ...trends.map(([, m]) => reading(m.trend.find((point) => point.week_start === week)?.median ?? null, m.unit, imperial)),
      ]),
    )}`
    : '';
  return table(['Measurement', 'Latest', 'Lowest to highest', 'Readings'], rows) + trend;
}

function sleep(data: ClinicianExport): string {
  const { nights, average_minutes, average_efficiency, need_minutes } = data.sleep;
  if (!nights.length) return none('No sleep was recorded in the last two weeks.');
  const facts = [`Average ${minutesText(average_minutes)} a night`];
  if (average_efficiency !== null) facts.push(`asleep ${Math.round(average_efficiency)}% of the time in bed`);
  if (need_minutes) facts.push(`own goal ${minutesText(need_minutes)}`);
  return `<p>${esc(facts.join(', '))}.</p>${table(
    ['Night', 'Asleep', 'To bed', 'Up', 'Felt (1 to 5)'],
    nights.map((n) => [
      dayText(n.night),
      minutesText(n.duration_minutes),
      clock(n.bedtime),
      clock(n.wake_time),
      n.quality === null ? '-' : String(n.quality),
    ]),
  )}`;
}

function checkins(data: ClinicianExport): string {
  const c = data.checkins;
  if (!c.days_logged) return none('No daily check-ins in this period.');
  const show = (value: number | null) => (value === null ? '-' : `${value} of 5`);
  return `<p>Average of ${c.days_logged} day${c.days_logged === 1 ? '' : 's'}, as rated by the person.</p>${table(
    ['Energy', 'Mood', 'Soreness', 'Stress'],
    [[show(c.average_energy), show(c.average_mood), show(c.average_soreness), show(c.average_stress)]],
  )}`;
}

function nutrition(data: ClinicianExport, imperial: boolean): string {
  const n = data.nutrition;
  const water = (ml: number) => (imperial ? `${Math.round(ml / 29.5735)} fl oz (${Math.round(ml)} ml)` : `${Math.round(ml)} ml`);
  const rows: string[][] = [];
  const add = (name: string, value: number | null, unit: string) => {
    if (value !== null) rows.push([name, `${Math.round(value)} ${unit}`]);
  };
  add('Calories', n.average_calories, 'kcal');
  add('Protein', n.average_protein_g, 'g');
  add('Carbohydrates', n.average_carbs_g, 'g');
  add('Fat', n.average_fat_g, 'g');
  add('Fiber', n.average_fiber_g, 'g');
  if (n.average_water_ml !== null) {
    rows.push(['Water', water(n.average_water_ml) + (n.water_goal_ml ? `, own goal ${water(n.water_goal_ml)}` : '')]);
  }
  if (!rows.length) return none('No food or water was logged in this period.');
  const days = n.days_logged ? `<p>Food was logged on ${n.days_logged} day${n.days_logged === 1 ? '' : 's'}; days without entries are not counted.</p>` : '';
  return days + table(['Average a day', 'Amount'], rows);
}

function cycle(data: ClinicianExport): string {
  if (!data.cycle) return '';
  const c = data.cycle;
  const facts = [
    c.average_cycle_length ? `Cycle about ${c.average_cycle_length} days` : null,
    c.average_period_length ? `period about ${c.average_period_length} days` : null,
  ].filter(Boolean).join(', ');
  const periods = c.periods.length
    ? table(['Period started', 'Ended', 'Flow'], c.periods.map((p) => [dayText(p.start_day), p.end_day ? dayText(p.end_day) : 'not recorded', p.flow ?? '-']))
    : none('No periods were recorded.');
  const counts = new Map<string, number>();
  for (const log of c.logs) for (const symptom of log.symptoms) counts.set(symptom, (counts.get(symptom) ?? 0) + 1);
  const symptoms = counts.size
    ? `<h3>Symptoms</h3>${table(['Symptom', 'Days'], [...counts].sort((a, b) => b[1] - a[1]).map(([name, days]) => [words(name), String(days)]))}`
    : '';
  return section('Cycle', (facts ? `<p>${esc(facts)}.</p>` : '') + periods + symptoms);
}

const STYLE = `
  :root { color-scheme: light; }
  * { box-sizing: border-box; }
  body { margin: 0; padding: 16px; background: #fff; color: #111; font: 15px/1.45 system-ui, sans-serif; overflow-wrap: anywhere; }
  main { max-width: 760px; margin: 0 auto; }
  h1 { font-size: 1.5em; margin: 0 0 4px; }
  h2 { font-size: 1.15em; margin: 24px 0 8px; padding-bottom: 4px; border-bottom: 2px solid #111; }
  h3 { font-size: 1em; margin: 16px 0 6px; }
  p { margin: 0 0 8px; }
  .none, footer { color: #444; }
  .wide { overflow-x: auto; }
  table { width: 100%; border-collapse: collapse; font-size: 0.93em; }
  th, td { text-align: left; vertical-align: top; padding: 6px 10px 6px 0; border-bottom: 1px solid #ccc; overflow-wrap: normal; }
  thead th { color: #444; }
  tr { break-inside: avoid; }
  h2, h3 { break-after: avoid; }
  footer { margin-top: 24px; font-size: 0.87em; }
  /* On a phone each row becomes a small block with its labels beside the values. */
  @media screen and (max-width: 560px) {
    table, tbody, tr, tbody th, td { display: block; width: auto; }
    thead { display: none; }
    tr { padding: 8px 0; border-bottom: 1px solid #ccc; }
    tbody th, td { border: 0; padding: 2px 0; }
    td { display: flex; justify-content: space-between; gap: 16px; text-align: right; }
    td::before { content: attr(data-label); color: #444; text-align: left; }
  }
  @media print { body { padding: 0; font-size: 11pt; } .wide { overflow: visible; } }
`;

export function clinicianDocument(data: ClinicianExport): string {
  const imperial = data.profile.units !== 'metric';
  const { profile } = data;
  const name = profile.display_name || data.user_id;
  const about = [
    profile.birth_year ? `born ${profile.birth_year}` : null,
    profile.sex && profile.sex !== 'unspecified' ? profile.sex : null,
    heightText(profile.height_cm, imperial),
    profile.activity_level ? `activity: ${words(profile.activity_level)}` : null,
  ].filter(Boolean).join(', ');
  const leftOut = data.excluded.map((item) => LEFT_OUT[item] ?? words(item)).join(', ');
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">`
    + `<title>${esc(`Health summary, ${name}`)}</title><style>${STYLE}</style></head><body><main>`
    + `<h1>${esc(`Health summary for ${name}`)}</h1>`
    + (about ? `<p>${esc(about)}</p>` : '')
    + `<p>${esc(`${dayText(data.first_day)} to ${dayText(data.last_day)}`)}</p>`
    + section('Measurements', measurements(data, imperial))
    + section('Sleep, last two weeks', sleep(data))
    + section('Daily check-ins', checkins(data))
    + section('Food and water', nutrition(data, imperial))
    + cycle(data)
    + `<footer><p>${esc('Recorded by the person at home, partly by hand and partly by a watch, scale or phone. Not a medical record and not a diagnosis.')}</p>`
    + (leftOut ? `<p>${esc(`Left out of this summary: ${leftOut}.`)}</p>` : '')
    + `<p>${esc(`Made ${instantText(data.generated_at)}.`)}</p></footer></main></body></html>`;
}
