import { describe, it, expect } from 'vitest';
import { screen, fireEvent, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { RolesPanel } from '../components/admin/RolesPanel';
import type { UserProfile } from '../types/api';
import { renderWithProviders } from './render';
import { server } from './setup';

const users = [
  { id: 1, username: 'default', is_admin: true, role: 'admin', is_me: true },
  { id: 2, username: 'sam', is_admin: false, role: 'user', is_me: false, role_ids: [] },
] as UserProfile[];

const CATALOG = {
  permissions: [
    { key: 'devices.use_all', description: 'Every device' },
    { key: 'tasks.media', description: 'Play music' },
    { key: 'tasks.lists_change', description: 'Delete things' },
  ],
  household_permissions: ['tasks.media'],
  roles: [
    { id: 1, name: 'Teen', description: '', permissions: ['devices.use_all'], builtin: true, builtin_key: 'teen', members: [] },
    { id: 2, name: 'Household', description: '', permissions: ['tasks.media'], builtin: true, builtin_key: 'household', members: ['household'] },
  ],
};

describe('RolesPanel', () => {
  it('lists roles and gives one to a person', async () => {
    const saved: unknown[] = [];
    const memberships: unknown[] = [];
    server.use(
      http.patch('/api/users/roles/:id', async ({ request }) => {
        const body = await request.json() as Record<string, unknown>;
        saved.push(body);
        return HttpResponse.json({ id: 1, builtin: true, members: [], ...body });
      }),
      http.put('/api/users/:username/roles', async ({ params, request }) => {
        memberships.push({ username: params.username, ...(await request.json() as object) });
        return HttpResponse.json({ ...users[1], role_ids: [1] });
      }),
    );
    renderWithProviders(<RolesPanel users={users} />);

    fireEvent.click(await screen.findByText('Home manager'));
    // Admins hold everything already, so only sam is offered.
    expect(screen.queryByLabelText('default')).toBeNull();
    // A built-in role cannot be deleted.
    expect(screen.queryByText('Delete')).toBeNull();
    fireEvent.click(screen.getByLabelText('sam'));
    fireEvent.click(screen.getByText('Save role'));

    await waitFor(() => expect(memberships).toEqual([{ username: 'sam', role_ids: [1] }]));
    expect(saved).toEqual([{ name: 'Home manager', description: 'Runs the house.', permissions: ['devices.use_all', 'devices.assign'] }]);
  });

  it('says when a role sets no limit on tasks, and saves the tasks ticked for one', async () => {
    const saved: unknown[] = [];
    server.use(
      http.get('/api/users/roles', () => HttpResponse.json(CATALOG)),
      http.patch('/api/users/roles/:id', async ({ request }) => {
        const body = await request.json() as Record<string, unknown>;
        saved.push(body);
        return HttpResponse.json({ id: 1, builtin: true, members: [], ...body });
      }),
    );
    renderWithProviders(<RolesPanel users={users} />);

    expect(await screen.findAllByText('Tasks: no limit set by this role')).toHaveLength(1);
    fireEvent.click(screen.getByText('Teen'));
    fireEvent.click(screen.getByLabelText('Play music'));
    fireEvent.click(screen.getByText('Save role'));
    await waitFor(() => expect(saved).toEqual([
      { name: 'Teen', description: '', permissions: ['devices.use_all', 'tasks.media'] },
    ]));
  });

  it('never offers the household what deletes or changes things, nor people for its role', async () => {
    server.use(http.get('/api/users/roles', () => HttpResponse.json(CATALOG)));
    const household = { id: 9, username: 'household', full_name: 'Household', is_admin: false, is_household: true } as UserProfile;
    renderWithProviders(<RolesPanel users={[...users, household]} />);

    fireEvent.click(await screen.findByText('Household'));
    expect((screen.getByLabelText('Delete things') as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByLabelText('Play music') as HTMLInputElement).disabled).toBe(false);
    expect(screen.queryByText('People with this role')).toBeNull();

    fireEvent.click(screen.getByText('Cancel'));
    fireEvent.click(screen.getByText('New role'));
    expect(screen.getByLabelText('sam')).toBeTruthy();
    expect(screen.queryByLabelText('Household')).toBeNull();
  });
});
