/**
 * PersonaPicker tests:
 * - A child without a persona shows none selected even when the parent has one
 * - Saving sends the username of the target user (not the parent user)
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

// Mock AuthContext with a parent user
const authState: { user: Record<string, unknown> | null } = { user: null };
vi.mock('../context/AuthContext', () => ({ useAuth: () => authState }));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));

// Mock API
const putPersona = vi.fn();
vi.mock('../services/api', () => ({
  api: {
    putPersona: (...a: unknown[]) => putPersona(...a),
  },
}));

import PersonaPicker from '../components/PersonaPicker';
import type { FamilyRecord } from '../types/api';

const PARENT: FamilyRecord = {
  username: 'mom',
  display_name: 'Mom',
  family_role: 'mother',
  mother_username: null,
  is_minor: false,
  sharing_locked: false,
  is_admin: false,
  avatar: null,
  persona: 'noahs-ark', // Parent has a persona
  reading_level: 'adult',
};

const CHILD: FamilyRecord = {
  username: 'kid',
  display_name: 'Kid',
  family_role: 'child',
  mother_username: 'mom',
  is_minor: true,
  sharing_locked: true,
  is_admin: false,
  avatar: null,
  persona: null, // Child has NO persona set
  reading_level: null,
};

const renderPicker = (props: { user: FamilyRecord; targetUser?: FamilyRecord; onClose: () => void; isParentView?: boolean }) => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <PersonaPicker {...props} />
    </QueryClientProvider>,
  );
};

beforeEach(() => {
  vi.clearAllMocks();
  authState.user = { username: 'mom', is_admin: false, family_role: 'mother' };
  putPersona.mockResolvedValue({ username: 'kid', persona: 'balaams-donkey', managed_by_parent: true, can_change: true });
});

describe('PersonaPicker', () => {
  it('shows no option selected when child has no persona, even though parent has one', async () => {
    const onClose = vi.fn();
    renderPicker({ user: PARENT, targetUser: CHILD, onClose, isParentView: true });

    // Wait for the modal to render
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toBeInTheDocument();

    // No option should be selected (aria-pressed="true")
    const options = within(dialog).getAllByTestId(/persona-preset-/);
    const selectedOptions = options.filter((opt) => opt.getAttribute('aria-pressed') === 'true');
    expect(selectedOptions).toHaveLength(0);

    // The "Use household default" button should be disabled because child has no current persona
    const clearBtn = within(dialog).getByRole('button', { name: /use household default/i });
    expect(clearBtn).toBeDisabled();
  });

  it('saves with the child\'s username when parent picks a persona for the child', async () => {
    const onClose = vi.fn();
    renderPicker({ user: PARENT, targetUser: CHILD, onClose, isParentView: true });

    const dialog = await screen.findByRole('dialog');
    const user = userEvent.setup();

    // Click on "Balaam's Donkey" option using data-testid
    const balaamOption = within(dialog).getByTestId('persona-preset-balaams-donkey');
    await user.click(balaamOption);

    // Verify the API was called with child's username
    await waitFor(() => {
      expect(putPersona).toHaveBeenCalledWith('kid', 'balaams-donkey');
    });

    // Verify parent's username was NOT used
    expect(putPersona).not.toHaveBeenCalledWith('mom', 'balaams-donkey');
  });

  it('shows the child\'s current persona as selected when it is set', async () => {
    const childWithPersona: FamilyRecord = { ...CHILD, persona: 'jonahs-whale' };
    const onClose = vi.fn();
    renderPicker({ user: PARENT, targetUser: childWithPersona, onClose, isParentView: true });

    const dialog = await screen.findByRole('dialog');
    const jonahOption = within(dialog).getByTestId('persona-preset-jonahs-whale');
    expect(jonahOption).toHaveAttribute('aria-pressed', 'true');

    // The "Balaam's Donkey" option should not be selected
    const balaamOption = within(dialog).getByTestId('persona-preset-balaams-donkey');
    expect(balaamOption).toHaveAttribute('aria-pressed', 'false');
  });

  it('allows clearing the child\'s persona', async () => {
    const childWithPersona: FamilyRecord = { ...CHILD, persona: 'jonahs-whale' };
    putPersona.mockResolvedValue({ username: 'kid', persona: '', managed_by_parent: true, can_change: true });
    const onClose = vi.fn();
    renderPicker({ user: PARENT, targetUser: childWithPersona, onClose, isParentView: true });

    const dialog = await screen.findByRole('dialog');
    const user = userEvent.setup();

    // Click the "Use household default" button
    const clearBtn = within(dialog).getByRole('button', { name: /use household default/i });
    await user.click(clearBtn);

    await waitFor(() => {
      expect(putPersona).toHaveBeenCalledWith('kid', '');
    });
  });

  it('closes on Escape key', async () => {
    const onClose = vi.fn();
    renderPicker({ user: PARENT, targetUser: CHILD, onClose, isParentView: true });

    await screen.findByRole('dialog');
    const user = userEvent.setup();
    await user.keyboard('{Escape}');
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('shows parent-facing message when isParentView is true', async () => {
    const onClose = vi.fn();
    renderPicker({ user: PARENT, targetUser: CHILD, onClose, isParentView: true });

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/choose kid's assistant character/i)).toBeInTheDocument();
  });
});
