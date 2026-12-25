import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { apiClient } from '../services/api';
import FamilyGuests from './FamilyGuests';

/** The parents' page for guests: it says something was done only when the server did it. */
vi.mock('../services/api');

const GUEST = {
  username: 'guest:a1', name: 'Grandma', invited_by: 'parent', paused: false, last_seen_at: null, invite_expires_at: '2099-12-30T09:00:00+00:00',
  rooms: [{ id: 'room-1', name: 'Family' }], children: [], events: [{ action: 'invited', by: 'parent', detail: '', at: '2026-12-23T09:00:00+00:00' }],
};
const refused = (status: number, detail = 'no') => Object.assign(new Error(`status ${status}`), { response: { status, data: { detail } } });
const { get, post, patch, put, delete: remove } = vi.mocked(apiClient);

function server(guests: unknown[] = [GUEST]): void {
  get.mockImplementation(async (url: string) => ({
    data: url.endsWith('/guests') ? { guests } : url.endsWith('/rooms') ? { rooms: [{ id: 'room-1', name: 'Family', kind: 'group' }] }
      : [{ username: 'Kid', display_name: 'Kiddo', family_role: 'child' }, { username: 'parent', family_role: 'father' }],
  }));
}
const open = () => render(<MemoryRouter><FamilyGuests /></MemoryRouter>);

beforeEach(() => {
  for (const call of [get, post, patch, put, remove]) call.mockReset();
  server();
});

describe('guests for parents', () => {
  it('tells a child apart from a server that is in trouble', async () => {
    get.mockRejectedValue(refused(403));
    const first = open();
    expect(await screen.findByText('Only for parents')).toBeInTheDocument();
    first.unmount();
    get.mockRejectedValue(refused(502));
    open();
    expect(await screen.findByText('The guests could not be loaded')).toBeInTheDocument();
    expect(screen.queryByText('Only for parents')).not.toBeInTheDocument();
    server();
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('article', { name: 'Grandma' })).toBeInTheDocument();
  });

  it.each([['the server refuses', refused(400, 'Guests are invited to group rooms')], ['nothing answers', new Error('Network Error')]])(
    'claims no success when %s', async (_name, error) => {
      for (const call of [post, patch, put, remove]) call.mockRejectedValue(error);
      open();
      await screen.findByRole('article', { name: 'Grandma' });
      await userEvent.type(screen.getByLabelText('Name'), 'Uncle');
      await userEvent.click(screen.getByRole('button', { name: 'Make an invitation link' }));
      expect(await screen.findByRole('alert')).toHaveTextContent('Uncle was not invited.');
      expect(screen.queryByText(/invite=/)).not.toBeInTheDocument();
      expect(screen.getByLabelText('Name')).toHaveValue('Uncle');
      for (const [button, text] of [['New link', 'There is no new link.'], ['Pause', 'Grandma still has access.']]) {
        await userEvent.click(screen.getByRole('button', { name: button }));
        await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(text));
      }
      await userEvent.click(screen.getByRole('button', { name: 'Take back' }));
      await userEvent.click(await screen.findByRole('button', { name: 'Take back, keep messages' }));
      await waitFor(() => expect(remove).toHaveBeenCalled());
      expect(await screen.findByRole('alert')).toHaveTextContent('Grandma still has access.');
      expect(screen.queryByRole('status')).not.toBeInTheDocument();
    });

  it('shows the link once and asks before taking an invitation back', async () => {
    post.mockResolvedValue({ data: { name: 'Uncle', token: 'abc', expires_at: '2099-12-30T09:00:00+00:00' } });
    remove.mockResolvedValue({ data: {} });
    open();
    await screen.findByRole('article', { name: 'Grandma' });
    await userEvent.type(screen.getByLabelText('Name'), ' Uncle ');
    await userEvent.click(screen.getByRole('button', { name: 'Make an invitation link' }));
    expect(await screen.findByText(`${window.location.origin}/guest?invite=abc`)).toBeInTheDocument();
    expect(post).toHaveBeenCalledWith('/api/chat/guests', { name: 'Uncle', room_ids: ['room-1'] });

    await userEvent.click(screen.getByRole('button', { name: 'Take back' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Keep guest' }));
    expect(remove).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: 'Take back' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Take back and delete messages' }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith('/api/chat/guests/guest%3Aa1', { params: { delete_messages: true } }));
    expect(await screen.findByText('Grandma no longer has access.')).toBeInTheDocument();
  });

  it('keeps private messages with a child off until a parent switches them on', async () => {
    put.mockResolvedValue({ data: {} });
    open();
    const toggle = await screen.findByRole('switch', { name: /Grandma and Kiddo/, hidden: true });
    expect(toggle).not.toBeChecked();
    await userEvent.click(toggle);
    await waitFor(() => expect(put).toHaveBeenCalledWith('/api/chat/guests/guest%3Aa1/children/kid', { allowed: true }));
  });
});
