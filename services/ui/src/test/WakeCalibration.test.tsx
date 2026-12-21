import { describe, expect, it } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import WakeCalibration from '../components/devices/WakeCalibration';
import type { WakeCalibrationData } from '../lib/wakeWord';
import { server } from './setup';

// A made-up Echo (services/homehub/wake_calibration.py's snapshot shape); no real household data.
const ENTRY = 'entry-test';
const BASE = `/api/homehub/wake-calibration/${ENTRY}`;
const OPTIONS = [
  { level: 'standard', label: 'Standard' },
  { level: 'more', label: 'More sensitive' },
  { level: 'most', label: 'Most sensitive' },
];
const PREVIEWS = {
  standard: { cutoff: 0.97, window: 5 },
  more: { cutoff: 0.94, window: 5 },
  most: { cutoff: 0.91, window: 4 },
};
const CAL: WakeCalibrationData = {
  name: 'echo-kitchen',
  title: 'Kitchen Echo',
  engine: 'microwakeword',
  sensitivity: { level: 'more', label: 'More sensitive', managed: true, options: OPTIONS },
  models: [
    { id: 'hey_jarvis', name: 'Hey Jarvis', installed: true, wanted: true,
      current: { cutoff: 0.94, window: 5 }, published: { cutoff: 0.97, window: 5 }, previews: PREVIEWS },
    { id: 'okay_nabu', name: 'Okay Nabu', installed: false, wanted: true,
      current: null, published: { cutoff: 0.97, window: 5 }, previews: PREVIEWS },
  ],
  wanted: ['hey_jarvis', 'okay_nabu'],
  installed: ['hey_jarvis'],
  missing: ['okay_nabu'],
  detections: [{ at: '2026-11-20 18:02:11.417Z', wake_word: 'Hey Jarvis', probability: 0.953, cutoff: 0.94, second: false }],
  recommendation: { level: 'more', changed: false, reason: 'Nothing in the recent wake-ups says the sensitivity is wrong.' },
  test: null,
};

function session(over: Record<string, unknown> = {}) {
  return {
    status: 'running', seconds: 30, interval: 2, started_at: '2026-11-20T18:00:00Z',
    level: 'more', level_label: 'More sensitive', detections: [], count: 0, error: null,
    polls: 0, remaining_s: 30, ...over,
  };
}

describe('WakeCalibration', () => {
  it('renders nothing without an entry id, and stays quiet without calibration data', async () => {
    const { container, rerender } = render(<WakeCalibration />);
    expect(container).toBeEmptyDOMElement();
    // The default handler answers calibration: null (the setup.ts default), so the section stays quiet.
    rerender(<WakeCalibration entryId={ENTRY} />);
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });

  it('shows the sensitivity, each model\'s tuning and what the Echo lacks', async () => {
    server.use(http.get(BASE, () => HttpResponse.json({ status: 'SUCCESS', calibration: CAL })));
    render(<WakeCalibration entryId={ENTRY} />);
    const group = await screen.findByRole('group', { name: 'Wake word calibration' });
    const sensitivity = within(group).getByTestId('wake-calibration-sensitivity');
    expect(sensitivity).toHaveTextContent('More sensitive');
    expect(sensitivity).toHaveTextContent('(set by HomeHub)');
    const models = within(group).getByTestId('wake-calibration-models');
    const jarvis = within(models).getByTestId('wake-calibration-model-hey_jarvis');
    expect(jarvis).toHaveTextContent('Hey Jarvis');
    expect(jarvis).toHaveTextContent('installed');
    expect(jarvis).toHaveTextContent('runs at cutoff 0.94, window 5');
    expect(jarvis).toHaveTextContent('(published cutoff 0.97, window 5)');
    // The level the Echo already runs at is not offered as a change; the others are previewed.
    expect(jarvis).toHaveTextContent('Most sensitive: cutoff 0.91, window 4');
    expect(jarvis).not.toHaveTextContent('More sensitive: cutoff');
    const nabu = within(models).getByTestId('wake-calibration-model-okay_nabu');
    expect(nabu).toHaveTextContent('not installed');
    expect(within(group).getByTestId('wake-calibration-missing')).toHaveTextContent('okay_nabu');
    expect(screen.getByTestId('wake-calibration-start')).toBeInTheDocument();
  });

  it('reports no current tuning instead of zeros when the Echo omits cutoff or window', async () => {
    const partial: WakeCalibrationData = {
      ...CAL,
      models: [
        // An installed model whose current pair is missing both halves (HomeHub sends nulls).
        { ...CAL.models[0], current: { cutoff: null, window: null } },
        // An installed model whose current pair has only a cutoff (the window line was never read).
        { ...CAL.models[0], id: 'okay_nabu', name: 'Okay Nabu', current: { cutoff: 0.94, window: null } },
      ],
      wanted: ['hey_jarvis', 'okay_nabu'],
      installed: ['hey_jarvis', 'okay_nabu'],
      missing: [],
    };
    server.use(http.get(BASE, () => HttpResponse.json({ status: 'SUCCESS', calibration: partial })));
    render(<WakeCalibration entryId={ENTRY} />);
    const models = await screen.findByTestId('wake-calibration-models');
    const jarvis = within(models).getByTestId('wake-calibration-model-hey_jarvis');
    expect(jarvis).toHaveTextContent('installed');
    expect(jarvis).toHaveTextContent('no values reported');
    // The bogus zero pair must not appear; the published pair still does.
    expect(jarvis).not.toHaveTextContent('runs at');
    expect(jarvis).not.toHaveTextContent('cutoff 0.00');
    expect(jarvis).not.toHaveTextContent('window 0');
    expect(jarvis).toHaveTextContent('(published cutoff 0.97, window 5)');
    const nabu = within(models).getByTestId('wake-calibration-model-okay_nabu');
    expect(nabu).toHaveTextContent('no values reported');
    expect(nabu).not.toHaveTextContent('runs at');
    expect(nabu).not.toHaveTextContent('cutoff 0.94, window 0');
    expect(nabu).not.toHaveTextContent('cutoff 0.94, window');
  });

  it('says so when the hub cannot be read, and tries again', async () => {
    let attempts = 0;
    server.use(http.get(BASE, () => {
      attempts += 1;
      // The gateway answers an unreachable or unwilling HomeHub as 502 with its words.
      return attempts === 1
        ? HttpResponse.json({ status: 'FAILURE', message: 'HomeHub is not logged in to this Echo' }, { status: 502 })
        : HttpResponse.json({ status: 'SUCCESS', calibration: CAL });
    }));
    render(<WakeCalibration entryId={ENTRY} />);
    const err = await screen.findByRole('alert');
    expect(err).toHaveTextContent('HomeHub is not logged in');
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await screen.findByTestId('wake-calibration-sensitivity');
    expect(attempts).toBe(2);
  });

  it('runs a guided test: start, see it listening, stop, and see what it heard', async () => {
    let stops = 0;
    server.use(http.get(BASE, () => HttpResponse.json({ status: 'SUCCESS', calibration: CAL })));
    server.use(http.post(`${BASE}/test`, () => HttpResponse.json({ status: 'SUCCESS', session: session() })));
    server.use(http.get(`${BASE}/test`, () => HttpResponse.json({ status: 'SUCCESS', session: session({ polls: 1, remaining_s: 28 }) })));
    server.use(http.post(`${BASE}/test/stop`, () => {
      stops += 1;
      return HttpResponse.json({ status: 'SUCCESS', session: session({
        status: 'stopped', polls: 3, remaining_s: undefined, finished_at: '2026-11-20T18:00:30Z',
        count: 1,
        detections: [{ at: 'boot+900.004', wake_word: 'Hey Jarvis', probability: 0.953, cutoff: 0.94, second: false }],
      }) });
    }));
    render(<WakeCalibration entryId={ENTRY} />);
    await screen.findByTestId('wake-calibration-sensitivity');
    await userEvent.click(screen.getByTestId('wake-calibration-start'));
    // While it runs: the instruction, the live area and the stop button.
    expect(await screen.findByTestId('wake-calibration-stop')).toBeInTheDocument();
    expect(screen.getByText(/Say the wake word now/)).toBeInTheDocument();
    expect(screen.getByTestId('wake-calibration-listening')).toBeInTheDocument();
    await userEvent.click(screen.getByTestId('wake-calibration-stop'));
    const result = await screen.findByTestId('wake-calibration-result');
    expect(result).toHaveTextContent('stopped after hearing 1 wake-up');
    const row = within(result).getByTestId('wake-calibration-result-detection');
    expect(row).toHaveTextContent('Hey Jarvis');
    expect(row).toHaveTextContent('0.95 (cutoff 0.94)');
    expect(stops).toBe(1);
    expect(screen.getByTestId('wake-calibration-start')).toBeInTheDocument();
  });

  it('shows a test that is already running with the wake-ups it has heard', async () => {
    const running = session({
      count: 1, polls: 2, remaining_s: 24,
      detections: [{ at: 'boot+901.004', wake_word: 'Hey Jarvis', probability: 0.953, cutoff: 0.94, second: false }],
    });
    server.use(http.get(BASE, () => HttpResponse.json({ status: 'SUCCESS', calibration: { ...CAL, test: running } })));
    server.use(http.get(`${BASE}/test`, () => HttpResponse.json({ status: 'SUCCESS', session: running })));
    render(<WakeCalibration entryId={ENTRY} />);
    expect(await screen.findByTestId('wake-calibration-stop')).toBeInTheDocument();
    expect(screen.getByText(/Say the wake word now/)).toBeInTheDocument();
    const live = screen.getByTestId('wake-calibration-live-detection');
    expect(live).toHaveTextContent('Hey Jarvis');
    expect(live).toHaveTextContent('0.95 (cutoff 0.94)');
  });

  it('applies the recommended sensitivity and confirms what stuck', async () => {
    const withRec: WakeCalibrationData = {
      ...CAL,
      sensitivity: { ...CAL.sensitivity, level: 'standard', label: 'Standard' },
      recommendation: { level: 'most', changed: true, reason: 'The Echo heard nothing while the wake word was said.' },
    };
    server.use(http.get(BASE, () => HttpResponse.json({ status: 'SUCCESS', calibration: withRec })));
    const applied: unknown[] = [];
    server.use(http.post(`${BASE}/apply`, async ({ request }) => {
      applied.push(await request.json());
      return HttpResponse.json({
        status: 'SUCCESS',
        applied: { sensitivity: 'most', models: null, added: [] },
        readback: {
          ...withRec,
          sensitivity: { ...withRec.sensitivity, level: 'most', label: 'Most sensitive' },
          recommendation: { level: 'most', changed: false, reason: 'The setting works.' },
        },
      });
    }));
    render(<WakeCalibration entryId={ENTRY} />);
    const rec = await screen.findByTestId('wake-calibration-recommendation');
    expect(rec).toHaveTextContent('heard nothing');
    await userEvent.click(within(rec).getByTestId('wake-calibration-apply'));
    expect(await screen.findByTestId('wake-calibration-applied')).toHaveTextContent('Sensitivity set to Most sensitive.');
    expect(applied).toEqual([{ sensitivity: 'most' }]);
    // The readback replaces what is shown: no second read, and the level now reads Most sensitive.
    expect(screen.getByTestId('wake-calibration-sensitivity')).toHaveTextContent('Most sensitive');
    expect(screen.queryByTestId('wake-calibration-apply')).not.toBeInTheDocument();
  });

  it('installs the models the Echo lacks and confirms the readback', async () => {
    server.use(http.get(BASE, () => HttpResponse.json({ status: 'SUCCESS', calibration: CAL })));
    const applied: unknown[] = [];
    server.use(http.post(`${BASE}/apply`, async ({ request }) => {
      applied.push(await request.json());
      return HttpResponse.json({
        status: 'SUCCESS',
        applied: { sensitivity: null, models: ['hey_jarvis', 'okay_nabu'], added: ['okay_nabu'] },
        readback: {
          ...CAL,
          models: [
            CAL.models[0],
            { ...CAL.models[1], installed: true, current: { cutoff: 0.94, window: 5 } },
          ],
          installed: ['hey_jarvis', 'okay_nabu'],
          missing: [],
        },
      });
    }));
    render(<WakeCalibration entryId={ENTRY} />);
    await userEvent.click(await screen.findByTestId('wake-calibration-install-missing'));
    expect(await screen.findByTestId('wake-calibration-applied')).toHaveTextContent('Installed okay_nabu.');
    // The wanted list is what was asked for; the readback says it is installed now.
    expect(applied).toEqual([{ models: ['hey_jarvis', 'okay_nabu'] }]);
    expect(screen.queryByTestId('wake-calibration-missing')).not.toBeInTheDocument();
    const nabu = screen.getByTestId('wake-calibration-model-okay_nabu');
    expect(nabu).not.toHaveTextContent('not installed');
    expect(nabu).toHaveTextContent('runs at cutoff 0.94, window 5');
  });
});