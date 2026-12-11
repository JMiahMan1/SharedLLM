import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import CommsSection from './CommsSection';
import { api } from '../../../services/api';

vi.mock('../../../services/api', async (orig) => {
  const actual = (await orig()) as { api: Record<string, unknown> };
  return { api: { ...actual.api, getGuardianComms: vi.fn(), getGuardianCollectorHealth: vi.fn().mockResolvedValue({ devices: [], staleness: {} }) } };
});

const now = Date.now();
const at = (minAgo: number) => new Date(now - minAgo * 60_000).toISOString();
const EVENTS = [
  { user: 'taylor', feature: 'sms', item: 'Leo', action: 'message', at: at(5), detail: { direction: 'in', number: '+15555550102', body: 'Are you coming to youth group tonight? ' + 'x'.repeat(300) } },
  { user: 'taylor', feature: 'calls', item: 'Mom', action: 'call', at: at(30), duration_s: 252, detail: { direction: 'out', number: '+15555550101' } },
  { user: 'taylor', feature: 'calls', item: 'Unknown', action: 'call', at: at(40), duration_s: 0, detail: { direction: 'missed', number: '+15555550199' } },
  { user: 'taylor', feature: 'social', item: 'Snapchat', action: 'notification', at: at(50), detail: { sender: 'Ava', body: 'lol see you' } },
  { user: 'taylor', feature: 'sms', item: 'Leo', action: 'message', at: at(60), detail: { direction: 'out', number: '+15555550102', body: 'ok' } },
];

const renderIt = () =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <CommsSection username="taylor" name="Taylor" />
    </QueryClientProvider>,
  );

describe('CommsSection', () => {
  it('gives a parent the totals, who she talks with most, and every call and message', async () => {
    vi.mocked(api.getGuardianComms).mockResolvedValue({ days: 7, events: EVENTS } as never);
    renderIt();
    const totals = await screen.findByTestId('member-comms-totals');
    expect(totals).toHaveTextContent('Calls2');
    expect(totals).toHaveTextContent('1 missed');
    expect(totals).toHaveTextContent('Talk time4 min');
    expect(totals).toHaveTextContent('1 sent | 1 received');
    expect(totals).toHaveTextContent('App messages1');
    expect(screen.getByTestId('member-comms-contacts')).toHaveTextContent('Leo | 2 texts');
    const items = screen.getAllByTestId('member-comms-item');
    expect(items).toHaveLength(5);
    expect(items[0]).toHaveTextContent('Text from Leo');
    expect(items[1]).toHaveTextContent('Call to Mom4 min 12 s');
    expect(items[3]).toHaveTextContent('Ava on Snapchat');
  });

  it('shows the newest 200 first and the rest on request, so a busy week stays quick', async () => {
    const many = Array.from({ length: 450 }, (_, i) => ({
      user: 'taylor', feature: 'sms', item: `Friend ${i}`, action: 'message', at: at(i + 1),
      detail: { direction: 'in', number: '+15555550100', body: `message ${i}` },
    }));
    vi.mocked(api.getGuardianComms).mockResolvedValue({ days: 7, events: many } as never);
    renderIt();
    await screen.findByTestId('member-comms-list');
    expect(screen.getAllByTestId('member-comms-item')).toHaveLength(200);
    expect(screen.getAllByTestId('member-comms-item')[0]).toHaveTextContent('Friend 0');
    await userEvent.click(screen.getByTestId('member-comms-show-more'));
    expect(screen.getAllByTestId('member-comms-item')).toHaveLength(400);
    await userEvent.click(screen.getByTestId('member-comms-show-more'));
    expect(screen.getAllByTestId('member-comms-item')).toHaveLength(450);
    expect(screen.queryByTestId('member-comms-show-more')).toBeNull();
    // A new filter starts again from the newest 200, and "Show all" takes the rest at once.
    await userEvent.click(within(screen.getByRole('group', { name: 'Show' })).getByRole('button', { name: 'Texts' }));
    expect(screen.getAllByTestId('member-comms-item')).toHaveLength(200);
    await userEvent.click(screen.getByRole('button', { name: /Show all/ }));
    expect(screen.getAllByTestId('member-comms-item')).toHaveLength(450);
  });

  it('lists by when things happened, not when they arrived', async () => {
    const arrived = [EVENTS[1], EVENTS[0], EVENTS[4], EVENTS[2]];
    vi.mocked(api.getGuardianComms).mockResolvedValue({ days: 7, events: arrived } as never);
    renderIt();
    await screen.findByTestId('member-comms-list');
    const items = screen.getAllByTestId('member-comms-item');
    expect(items[0]).toHaveTextContent('Text from Leo');
    expect(items[1]).toHaveTextContent('Call to Mom');
  });

  it('filters by kind and searches names and message text', async () => {
    vi.mocked(api.getGuardianComms).mockResolvedValue({ days: 7, events: EVENTS } as never);
    renderIt();
    await screen.findByTestId('member-comms-list');
    await userEvent.click(within(screen.getByRole('group', { name: 'Show' })).getByRole('button', { name: 'Calls' }));
    expect(screen.getAllByTestId('member-comms-item')).toHaveLength(2);
    await userEvent.click(within(screen.getByRole('group', { name: 'Show' })).getByRole('button', { name: 'All' }));
    await userEvent.type(screen.getByLabelText('Search calls and messages'), 'youth group');
    expect(screen.getAllByTestId('member-comms-item')).toHaveLength(1);
  });

  it('opens a message to its whole text', async () => {
    vi.mocked(api.getGuardianComms).mockResolvedValue({ days: 7, events: EVENTS } as never);
    renderIt();
    const first = (await screen.findAllByTestId('member-comms-item'))[0];
    const body = within(first).getByRole('button', { expanded: false });
    await userEvent.click(body);
    expect(within(first).getByRole('button', { expanded: true })).toHaveTextContent('x'.repeat(300));
  });

  it('says when a message was really a voice note, and shows what was typed with it', async () => {
    vi.mocked(api.getGuardianComms).mockResolvedValue({
      days: 7,
      events: [
        {
          user: 'taylor',
          feature: 'sms',
          item: 'Leo',
          action: 'voice_message',
          at: at(5),
          detail: {
            direction: 'in',
            number: '+15555550102',
            body: 'Meet me behind the gym after school.',
            transcript: 'Meet me behind the gym after school.',
            audio: true,
            message_text: 'listen to this',
          },
        },
        { user: 'taylor', feature: 'sms', item: 'Leo', action: 'message', at: at(60), detail: { direction: 'out', number: '+15555550102', body: 'ok' } },
      ],
    } as never);
    renderIt();

    const items = await screen.findAllByTestId('member-comms-item');
    const voice = items[0];
    expect(within(voice).getByTestId('member-comms-voice')).toHaveTextContent('Voice message');
    expect(voice).toHaveTextContent('Meet me behind the gym after school.');
    expect(voice).toHaveTextContent('Text with it: "listen to this"');
    // A typed text carries no badge, and no "text with it" line.
    expect(within(items[1]).queryByTestId('member-comms-voice')).not.toBeInTheDocument();
    expect(items[1]).not.toHaveTextContent('Text with it');
  });

  it('tells a non-parent plainly', async () => {
    vi.mocked(api.getGuardianComms).mockRejectedValue(Object.assign(new Error('no'), { isAxiosError: true, response: { status: 403 } }));
    renderIt();
    await waitFor(() => expect(screen.getByTestId('member-comms-error')).toHaveTextContent('Only a parent can see calls and messages.'));
  });

  it('warns the parent when the phone stopped sending calls and texts, and says what is missing', async () => {
    vi.mocked(api.getGuardianComms).mockResolvedValue({ days: 7, events: [] } as never);
    vi.mocked(api.getGuardianCollectorHealth).mockResolvedValueOnce({
      devices: [{ device_id: 'd1', problems: [{ kind: 'permission', what: 'read_call_log' }] }],
      staleness: { comms: { stale: true, last_at: '2026-11-21T19:00:00+00:00' } },
    });
    renderIt();
    const banner = await screen.findByTestId('member-collection-banner');
    expect(banner).toHaveTextContent("Taylor's phone has not sent texts or calls since Nov 21. Open Jarvis on the phone to restart collection.");
    expect(banner).toHaveTextContent('missing permission for Call log');
  });

  it('shows no banner when collection is healthy', async () => {
    vi.mocked(api.getGuardianComms).mockResolvedValue({ days: 7, events: EVENTS } as never);
    renderIt();
    await screen.findByTestId('member-comms-totals');
    await waitFor(() => expect(api.getGuardianCollectorHealth).toHaveBeenCalled());
    expect(screen.queryByTestId('member-collection-banner')).toBeNull();
  });
});
