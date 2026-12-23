/**
 * ReadingLevelPicker tests:
 * - A child without a reading level shows none selected even when the parent has one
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
const putReadingLevel = vi.fn();
vi.mock('../services/api', () => ({
  api: {
    putReadingLevel: (...a: unknown[]) => putReadingLevel(...a),
  },
}));

import ReadingLevelPicker from '../components/ReadingLevelPicker';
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
  persona: 'noahs-ark',
  reading_level: 'adult', // Parent has adult reading level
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
  persona: 'balaams-donkey',
  reading_level: null, // Child has NO reading level set
};

const renderPicker = (props: { user: FamilyRecord; targetUser?: FamilyRecord; onClose: () => void; isParentView?: boolean }) => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <ReadingLevelPicker {...props} />
    </QueryClientProvider>,
  );
};

beforeEach(() => {
  vi.clearAllMocks();
  authState.user = { username: 'mom', is_admin: false, family_role: 'mother' };
  putReadingLevel.mockResolvedValue({ username: 'kid', reading_level: 'child' });
});

describe('ReadingLevelPicker', () => {
  it('shows no option selected when child has no reading level, even though parent has one', async () => {
    const onClose = vi.fn();
    renderPicker({ user: PARENT, targetUser: CHILD, onClose, isParentView: true });

    // Wait for the modal to render
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toBeInTheDocument();

    // No option should be selected (aria-pressed="true")
    const options = within(dialog).getAllByRole('button', { name: /simple words|clear language|full vocabulary/i });
    const selectedOptions = options.filter((opt) => opt.getAttribute('aria-pressed') === 'true');
    expect(selectedOptions).toHaveLength(0);

    // The "No instruction" button should be disabled because child has no current level
    const clearBtn = within(dialog).getByRole('button', { name: /no instruction/i });
    expect(clearBtn).toBeDisabled();
  });

  it('saves with the child\'s username when parent picks a level for the child', async () => {
    const onClose = vi.fn();
    renderPicker({ user: PARENT, targetUser: CHILD, onClose, isParentView: true });

    const dialog = await screen.findByRole('dialog');
    const user = userEvent.setup();

    // Click on "Child" option
    const childOption = within(dialog).getByRole('button', { name: /simple words/i });
    await user.click(childOption);

    // Verify the API was called with child's username
    await waitFor(() => {
      expect(putReadingLevel).toHaveBeenCalledWith('kid', 'child');
    });

    // Verify parent's username was NOT used
    expect(putReadingLevel).not.toHaveBeenCalledWith('mom', 'child');
  });

  it('shows the child\'s current level as selected when it is set', async () => {
    const childWithLevel: FamilyRecord = { ...CHILD, reading_level: 'teen' };
    const onClose = vi.fn();
    renderPicker({ user: PARENT, targetUser: childWithLevel, onClose, isParentView: true });

    const dialog = await screen.findByRole('dialog');
    const teenOption = within(dialog).getByRole('button', { name: /clear language/i });
    expect(teenOption).toHaveAttribute('aria-pressed', 'true');

    // The "Child" option should not be selected
    const childOption = within(dialog).getByRole('button', { name: /simple words/i });
    expect(childOption).toHaveAttribute('aria-pressed', 'false');
  });

  it('allows clearing the child\'s reading level', async () => {
    const childWithLevel: FamilyRecord = { ...CHILD, reading_level: 'teen' };
    putReadingLevel.mockResolvedValue({ username: 'kid', reading_level: null });
    const onClose = vi.fn();
    renderPicker({ user: PARENT, targetUser: childWithLevel, onClose, isParentView: true });

    const dialog = await screen.findByRole('dialog');
    const user = userEvent.setup();

    // Click the "No instruction" button
    const clearBtn = within(dialog).getByRole('button', { name: /no instruction/i });
    await user.click(clearBtn);

    await waitFor(() => {
      expect(putReadingLevel).toHaveBeenCalledWith('kid', null);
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

  it('closes when clicking the backdrop', async () => {
    const onClose = vi.fn();
    renderPicker({ user: PARENT, targetUser: CHILD, onClose, isParentView: true });

    const dialog = await screen.findByRole('dialog');
    const user = userEvent.setup();

    // Click the backdrop (the overlay behind the modal)
    const backdrop = document.querySelector('[role="dialog"]')?.parentElement?.firstElementChild as HTMLElement;
    if (backdrop && backdrop !== dialog) {
      await user.click(backdrop);
      expect(onClose).toHaveBeenCalledTimes(1);
    }
  });

  it('shows parent-facing message when isParentView is true', async () => {
    const onClose = vi.fn();
    renderPicker({ user: PARENT, targetUser: CHILD, onClose, isParentView: true });

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/choose kid's reading level/i)).toBeInTheDocument();
  });
});
