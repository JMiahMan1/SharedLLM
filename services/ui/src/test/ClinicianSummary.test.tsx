import { describe, expect, it, vi } from 'vitest';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import ClinicianSummaryCard from '../components/health/ClinicianSummaryCard';
import { clinicianDocument, dayText, minutesText } from '../lib/clinicianDocument';
import type { ClinicianExport } from '../types/api';
import { renderWithProviders } from './render';
import { server } from './setup';

const EXPORT: ClinicianExport = {
  generated_at: '2026-03-31T15:00:00Z', user_id: 'sky', window_days: 90, first_day: '2026-01-01', last_day: '2026-03-31',
  profile: { display_name: 'Sky <b>& Co</b>', birth_year: 1985, age_years: 41, sex: 'female', height_cm: 170, activity_level: 'very_active', goal: null, units: 'imperial', kid_mode: false },
  measurements: {
    weight: { latest: { value: 70, unit: 'kg', recorded_at: '2026-03-30T12:00:00Z', source: 'manual' }, count: 2, min: 70, max: 72, unit: 'kg',
      trend: [{ week_start: '2026-03-16', median: 72 }, { week_start: '2026-03-23', median: 70 }] },
    hrv: { latest: null, count: 0, min: null, max: null, unit: 'ms', trend: [] },
  },
  sleep: { nights: [], average_minutes: null, average_efficiency: null, need_minutes: 480 },
  checkins: { days_logged: 0, average_energy: null, average_mood: null, average_soreness: null, average_stress: null },
  nutrition: { days_logged: 0, average_calories: null, average_protein_g: null, average_carbs_g: null, average_fat_g: null, average_fiber_g: null, average_water_ml: null, water_goal_ml: null },
  cycle: null,
  excluded: ['cycle', 'free-text notes'],
};

function consentServer(cycleAllowed = true) {
  let state = { consented: false, consented_at: null as string | null, include_cycle: false, cycle_allowed: cycleAllowed };
  const puts: unknown[] = [];
  server.use(
    http.get('/api/health/clinician-export/consent', () => HttpResponse.json(state)),
    http.put('/api/health/clinician-export/consent', async ({ request }) => {
      const body = await request.json() as { consented: boolean; include_cycle: boolean };
      puts.push(body);
      state = { ...state, ...body };
      return HttpResponse.json(state);
    }),
    http.get('/api/health/clinician-export', () => HttpResponse.json(EXPORT)),
  );
  return puts;
}

describe('the summary document', () => {
  const html = clinicianDocument(EXPORT);

  it('escapes what a person typed', () => {
    expect(html).toContain('Sky &lt;b&gt;&amp; Co&lt;/b&gt;');
    expect(html).not.toContain('<b>');
  });

  it('gives pounds with kilograms, the trend, and what was left out', () => {
    expect(html).toContain('154.3 lb (70 kg)');
    expect(html).toContain(dayText('2026-03-16'));
    expect(html).toContain('Left out of this summary: cycle, free-text notes.');
    expect(html).not.toContain('Heart rate variability');
  });

  it('says so when nothing was recorded instead of showing zeros', () => {
    expect(html).toContain('No sleep was recorded');
    expect(html).toContain('No food or water was logged');
  });

  it('writes a day without shifting it and minutes as hours', () => {
    expect(dayText('2026-03-01')).toContain('1');
    expect(dayText('2026-03-01')).toContain('2026');
    expect(minutesText(119.6)).toBe('2 h 0 min');
  });
});

describe('ClinicianSummaryCard', () => {
  it('offers nothing until it is switched on, then opens the page', async () => {
    const puts = consentServer();
    renderWithProviders(<ClinicianSummaryCard />);
    const allow = await screen.findByTestId('clinician-consent');
    await waitFor(() => expect(allow).toBeEnabled());
    expect(screen.queryByText('Open summary')).toBeNull();

    fireEvent.click(allow);
    fireEvent.click(await screen.findByText('Open summary'));
    const page = await screen.findByTestId('clinician-page') as HTMLIFrameElement;
    expect(page.getAttribute('srcdoc')).toContain('Health summary for Sky');
    expect(page.getAttribute('sandbox')).not.toContain('allow-scripts');
    expect(puts).toEqual([{ consented: true, include_cycle: false }]);

    const print = vi.fn();
    Object.defineProperty(page, 'contentWindow', { value: { print } });
    fireEvent.click(screen.getByText('Print'));
    expect(print).toHaveBeenCalledOnce();
  });

  it('asks about cycle data only where it applies', async () => {
    consentServer(false);
    renderWithProviders(<ClinicianSummaryCard />);
    const allow = await screen.findByTestId('clinician-consent');
    await waitFor(() => expect(allow).toBeEnabled());
    fireEvent.click(allow);
    await screen.findByText('Open summary');
    expect(screen.queryByTestId('clinician-cycle')).toBeNull();
  });
});
