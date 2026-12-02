import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AppIconsPanel from '../components/settings/AppIconsPanel';
import { renderWithProviders } from './render';

const mocks = vi.hoisted(() => ({
  supported: vi.fn(() => true),
  list: vi.fn(),
  setEnabled: vi.fn(async () => undefined),
  pin: vi.fn(async () => true),
}));

vi.mock('../lib/appIcons', () => ({
  appIconsSupported: mocks.supported,
  listAppIcons: mocks.list,
  setAppIconEnabled: mocks.setEnabled,
  pinAppIcon: mocks.pin,
}));

const sections = [
  { id: 'bible', label: 'Bible', enabled: true },
  { id: 'cameras', label: 'Cameras', enabled: false },
];

describe('AppIconsPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.supported.mockReturnValue(true);
    mocks.list.mockResolvedValue(sections);
    mocks.setEnabled.mockResolvedValue(undefined);
    mocks.pin.mockResolvedValue(true);
  });

  it('lists each app with a drawer switch and an Add to home screen button', async () => {
    renderWithProviders(<AppIconsPanel />);

    await waitFor(() => expect(mocks.list).toHaveBeenCalled());
    expect(await screen.findByText('Bible')).toBeInTheDocument();
    expect(screen.getByText('Cameras')).toBeInTheDocument();

    const bible = screen.getByRole('switch', { name: 'Show Bible in the app drawer' });
    expect(bible).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByRole('button', { name: 'Add Bible to home screen' })).toHaveTextContent('Add to home screen');
    expect(screen.getByRole('button', { name: 'Add Cameras to home screen' })).toBeInTheDocument();
  });

  it('writes the drawer switch through the plugin', async () => {
    const user = userEvent.setup();
    renderWithProviders(<AppIconsPanel />);

    await user.click(await screen.findByRole('switch', { name: 'Show Bible in the app drawer' }));

    await waitFor(() => expect(mocks.setEnabled).toHaveBeenCalledWith('bible', false));
    expect(screen.getByRole('switch', { name: 'Show Bible in the app drawer' })).toHaveAttribute('aria-checked', 'false');
  });

  it('asks the plugin to pin a section to the home screen', async () => {
    const user = userEvent.setup();
    renderWithProviders(<AppIconsPanel />);

    await user.click(await screen.findByRole('button', { name: 'Add Cameras to home screen' }));

    await waitFor(() => expect(mocks.pin).toHaveBeenCalledWith('cameras'));
  });

  it('explains that pinned icons count only their own notifications', async () => {
    renderWithProviders(<AppIconsPanel />);

    await waitFor(() => expect(mocks.list).toHaveBeenCalled());
    expect(await screen.findByTestId('app-icons-drawer-note')).toHaveTextContent(
      "Home screen icons added here get their own notification dot on launchers that support it. App drawer entries share Jarvis's badge (an Android limit).",
    );
  });

  it('renders nothing outside the Android app', () => {
    mocks.supported.mockReturnValue(false);
    const { container } = renderWithProviders(<AppIconsPanel />);

    expect(container).toBeEmptyDOMElement();
    expect(mocks.list).not.toHaveBeenCalled();
  });
});
