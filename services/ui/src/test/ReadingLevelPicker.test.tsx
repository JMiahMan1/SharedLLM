/**
 * ReadingLevelPicker tests:
 * - A child without a reading level shows "Household default" selected even when the parent has one
 * - Saving sends the username of the target user (not the parent user)
 * - The choices are a real radio group: aria-checked, arrow keys move between them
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
  it('shows Household default selected when child has no reading level, even though parent has one', async () => {
    const onClose = vi.fn();
    renderPicker({ user: PARENT, targetUser: CHILD, onClose, isParentView: true });

    // Wait for the modal to render
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toBeInTheDocument();

    // The "Household default" first choice is selected when nothing is set
    const defaultOption = within(dialog).getByTestId('reading-level-default');
    expect(defaultOption).toHaveAttribute('aria-checked', 'true');

    // No level option is selected
    const childOption = within(dialog).getByTestId('reading-level-child');
    expect(childOption).toHaveAttribute('aria-checked', 'false');
    const teenOption = within(dialog).getByTestId('reading-level-teen');
    expect(teenOption).toHaveAttribute('aria-checked', 'false');
    const adultOption = within(dialog).getByTestId('reading-level-adult');
    expect(adultOption).toHaveAttribute('aria-checked', 'false');
  });

  it('saves with the child\'s username when parent picks a level for the child', async () => {
    const onClose = vi.fn();
    renderPicker({ user: PARENT, targetUser: CHILD, onClose, isParentView: true });

    const dialog = await screen.findByRole('dialog');
    const user = userEvent.setup();

    // Click on "Child" option
    const childOption = within(dialog).getByTestId('reading-level-child');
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
    const teenOption = within(dialog).getByTestId('reading-level-teen');
    expect(teenOption).toHaveAttribute('aria-checked', 'true');

    // The "Child" option should not be selected
    const childOption = within(dialog).getByTestId('reading-level-child');
    expect(childOption).toHaveAttribute('aria-checked', 'false');
  });

  it('clears to Household default: the first choice of the same radio group', async () => {
    const childWithLevel: FamilyRecord = { ...CHILD, reading_level: 'teen' };
    putReadingLevel.mockResolvedValue({ username: 'kid', reading_level: null });
    const onClose = vi.fn();
    renderPicker({ user: PARENT, targetUser: childWithLevel, onClose, isParentView: true });

    const dialog = await screen.findByRole('dialog');
    const user = userEvent.setup();

    // Click the "Household default" radio row
    const defaultRow = within(dialog).getByTestId('reading-level-default');
    await user.click(defaultRow);

    await waitFor(() => {
      expect(putReadingLevel).toHaveBeenCalledWith('kid', null);
    });
  });

  it('shows a sample sentence for each level so a level shows how it sounds', async () => {
    const onClose = vi.fn();
    renderPicker({ user: PARENT, targetUser: CHILD, onClose, isParentView: true });

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/God kept Noah safe/)).toBeInTheDocument();
    expect(within(dialog).getByText(/God protected Noah/)).toBeInTheDocument();
    expect(within(dialog).getByText(/providence preserved Noah/)).toBeInTheDocument();
  });

  it('moves between choices with the arrow keys and selects with Enter', async () => {
    const onClose = vi.fn();
    renderPicker({ user: PARENT, targetUser: CHILD, onClose, isParentView: true });

    const dialog = await screen.findByRole('dialog');
    const user = userEvent.setup();

    const defaultRow = within(dialog).getByTestId('reading-level-default');
    const childRow = within(dialog).getByTestId('reading-level-child');
    const teenRow = within(dialog).getByTestId('reading-level-teen');

    defaultRow.focus();
    await user.keyboard('{ArrowDown}');
    expect(childRow).toHaveFocus();
    await user.keyboard('{ArrowDown}');
    expect(teenRow).toHaveFocus();
    await user.keyboard('{ArrowUp}');
    expect(childRow).toHaveFocus();
    await user.keyboard('{ArrowRight}');
    expect(teenRow).toHaveFocus();

    // Enter or Space activates the focused radio row (native button behaviour)
    await user.keyboard('{Enter}');
    await waitFor(() => {
      expect(putReadingLevel).toHaveBeenCalledWith('kid', 'teen');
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

    // The portal puts the modal at document.body: the overlay div next to the
    // dialog panel inside the fixed wrapper.
    const wrapper = document.body.querySelector(':scope > div');
    const backdrop = wrapper?.querySelector('[role="dialog"]')?.parentElement?.firstElementChild as HTMLElement | null;
    if (backdrop && backdrop !== dialog) {
      await user.click(backdrop);
      expect(onClose).toHaveBeenCalledTimes(1);
    }
  });

  it('shows parent-facing message when isParentView is true', async () => {
    const onClose = vi.fn();
    renderPicker({ user: PARENT, targetUser: CHILD, onClose, isParentView: true });

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/choose how jarvis talks with kid/i)).toBeInTheDocument();
  });
});
