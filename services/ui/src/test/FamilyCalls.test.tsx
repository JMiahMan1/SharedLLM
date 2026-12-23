import { afterEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import Family from '../pages/Family';
import { callFallback } from '../context/CallContext';
import { renderWithProviders } from './render';
import { server } from './setup';

const ok = (detail: Record<string, unknown> = {}, message = 'ok') =>
  HttpResponse.json({ status: 'SUCCESS', message, service: 'talk', detail });

const conversations = [
  { token: 'room-family', display_name: 'Family', type: 2, can_start_call: true, last_activity: 20 },
  { token: 'room-sam', display_name: 'Sam', type: 1, can_start_call: true, last_activity: 10 },
  { token: 'room-note', display_name: 'Note to self', type: 6, can_start_call: false },
];

afterEach(() => {
  callFallback.activeCalls = [];
  vi.restoreAllMocks();
});

describe('family calls', () => {
  it('lists family rooms and starts an in-app call', async () => {
    const user = userEvent.setup();
    const startCall = vi.spyOn(callFallback, 'startCall').mockResolvedValue(undefined);
    server.use(
      http.get('/api/communication/talk/conversations', () => ok({ conversations })),
    );

    renderWithProviders(<Family />);
    await user.click(await screen.findByRole('tab', { name: 'Calls' }));

    const calls = await screen.findByTestId('family-calls');
    expect(await within(calls).findByText('Family')).toBeInTheDocument();
    expect(within(calls).getByText('Sam')).toBeInTheDocument();
    expect(within(calls).queryByText('Note to self')).not.toBeInTheDocument();
    expect(within(calls).queryByText(/microphone or speaker/i)).not.toBeInTheDocument();

    await user.click(within(calls).getByRole('button', { name: 'Call Family' }));
    await waitFor(() => expect(startCall).toHaveBeenCalledWith('room-family', 'Family', { video: false }));
  });

  it('offers to join a call that is already running', async () => {
    const user = userEvent.setup();
    callFallback.activeCalls = [
      {
        token: 'room-family',
        name: 'Family',
        started_at: 1_700_000_000,
        participants: [
          { id: 'peer-1', username: 'mom', name: 'Mom', muted: false, camera: false },
        ],
      },
    ];
    server.use(
      http.get('/api/communication/talk/conversations', () =>
        ok({
          conversations: [
            { token: 'room-family', display_name: 'Family', type: 2, can_start_call: true },
          ],
        }),
      ),
    );

    renderWithProviders(<Family />);
    await user.click(await screen.findByRole('tab', { name: 'Calls' }));

    expect(await screen.findByText('Mom in the call')).toBeInTheDocument();
    // The call row now has an icon button (accessible name) and a visible "Join" button.
    // Find the visible Join button by its text content.
    expect(screen.getByRole('button', { name: /^Join$/ })).toBeInTheDocument();
    // The icon button also has the accessible name for screen readers.
    expect(screen.getByRole('button', { name: 'Join the Family call' })).toBeInTheDocument();
  });

  it("answers the call from the phone notice's Answer link", async () => {
    const startCall = vi.spyOn(callFallback, 'startCall').mockResolvedValue(undefined);
    server.use(http.get('/api/communication/talk/conversations', () => ok({ conversations })));

    renderWithProviders(<Family />, { route: '/family?tab=calls&answer=room-sam' });

    await waitFor(() => expect(startCall).toHaveBeenCalledWith('room-sam', 'Family call', { video: false }));
    expect(startCall).toHaveBeenCalledTimes(1);
  });
});
