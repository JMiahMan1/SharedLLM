import { describe, it, expect, vi, beforeEach } from 'vitest';
import type { ReactElement } from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import userEvent from '@testing-library/user-event';
import PlacesPanel, { type PlaceSetting } from './PlacesPanel';
import { api } from '../../services/api';

vi.mock('../../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return {
    ...actual,
    api: {
      ...(actual.api as Record<string, unknown>),
      setPlaceSettings: vi.fn(),
      updateSavedPlace: vi.fn(),
      getSavedPlaces: vi.fn(),
      getVisitSuggestions: vi.fn(),
      getIntegrationsStatus: vi.fn(),
      searchPlaces: vi.fn(),
    },
  };
});

const setPlaceSettings = vi.mocked(api.setPlaceSettings);
const getSavedPlaces = vi.mocked(api.getSavedPlaces);
const getVisitSuggestions = vi.mocked(api.getVisitSuggestions);
const updateSavedPlace = vi.mocked(api.updateSavedPlace);
const getIntegrationsStatus = vi.mocked(api.getIntegrationsStatus);
const searchPlaces = vi.mocked(api.searchPlaces);
const members = [
  { username: 'sam', name: 'Sam' },
  { username: 'leo', name: 'Leo' },
];
const school: PlaceSetting = { id: 'zone.school', name: 'School', important: false, notify: [] };

// The panel reads saved places and visit suggestions through react-query, and links to other pages.
const renderPanel = (ui: ReactElement) =>
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        {ui}
      </QueryClientProvider>
    </MemoryRouter>,
  );

describe('PlacesPanel', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    setPlaceSettings.mockResolvedValue({ zone: 'zone.school', important: true, notify: [] });
    getSavedPlaces.mockResolvedValue([]);
    getVisitSuggestions.mockResolvedValue([]);
    getIntegrationsStatus.mockResolvedValue({ homehub: { enabled: true }, home_assistant: { enabled: false } });
  });

  it('says where household places are drawn, with a link for an admin and no Home Assistant', async () => {
    renderPanel(<PlacesPanel places={[school]} members={members} canEdit onSaved={vi.fn()} currentUser="dad" isAdmin />);
    const help = screen.getByTestId('places-help');
    expect(help).not.toHaveTextContent(/Home Assistant/);
    expect(within(help).getByRole('link', { name: /Devices > Rooms & places/ })).toHaveAttribute('href', '/devices#devices-zones');
  });

  it('a member sees no link to the admin page and no controls for the household places', () => {
    renderPanel(<PlacesPanel places={[school]} members={members} canEdit={false} onSaved={vi.fn()} currentUser="leo" isAdmin={false} />);
    expect(within(screen.getByTestId('places-help')).queryByRole('link')).toBeNull();
    expect(within(screen.getByTestId('place-zone.school')).queryByRole('switch')).toBeNull();
    expect(within(screen.getByTestId('place-zone.school')).queryByRole('combobox')).toBeNull();
  });

  it('with no home hub there are no places, and an admin is told where to connect it', async () => {
    getIntegrationsStatus.mockResolvedValue({ homehub: { enabled: false }, home_assistant: { enabled: false } });
    renderPanel(<PlacesPanel places={[]} members={members} canEdit onSaved={vi.fn()} currentUser="dad" isAdmin />);
    const notice = await screen.findByTestId('places-need-hub');
    expect(notice).toHaveTextContent('Places live on the home hub');
    expect(within(notice).getByRole('link')).toHaveAttribute('href', '/identity');
    expect(getSavedPlaces).not.toHaveBeenCalled();
    expect(screen.queryByTestId('add-place')).toBeNull();
  });

  it('marks a place important', async () => {
    const onSaved = vi.fn();
    renderPanel(<PlacesPanel places={[school]} members={members} canEdit onSaved={onSaved} currentUser="dad" isAdmin />);
    await userEvent.click(screen.getByRole('switch', { name: /school is important/i }));
    await waitFor(() => expect(setPlaceSettings).toHaveBeenCalledWith('zone.school', { important: true, notify: [] }));
    expect(onSaved).toHaveBeenCalled();
  });

  it('chooses who hears about an important place', async () => {
    renderPanel(<PlacesPanel places={[{ ...school, important: true }]} members={members} canEdit onSaved={vi.fn()} currentUser="dad" isAdmin />);
    const row = screen.getByTestId('place-zone.school');
    expect(row).toHaveTextContent(/alerts go to everyone/i);
    await userEvent.click(within(row).getByRole('button', { name: 'Sam' }));
    await waitFor(() =>
      expect(setPlaceSettings).toHaveBeenCalledWith('zone.school', { important: true, notify: ['sam'] }),
    );
  });

  it('turning a place off clears its list', async () => {
    renderPanel(<PlacesPanel places={[{ ...school, important: true, notify: ['leo'] }]} members={members} canEdit onSaved={vi.fn()} currentUser="dad" isAdmin />);
    expect(screen.getByRole('button', { name: 'Leo' })).toHaveAttribute('aria-pressed', 'true');
    await userEvent.click(screen.getByRole('switch', { name: /school is important/i }));
    await waitFor(() => expect(setPlaceSettings).toHaveBeenCalledWith('zone.school', { important: false, notify: [] }));
  });

  it('shows the settings read only to someone who cannot change them', () => {
    renderPanel(
      <PlacesPanel
        places={[{ ...school, important: true, notify: ['leo'] }, { ...school, id: 'zone.park', name: 'Park' }]}
        members={members}
        canEdit={false}
        onSaved={vi.fn()}
        currentUser="leo"
        isAdmin={false}
      />,
    );
    expect(screen.queryByRole('switch')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Leo' })).not.toBeInTheDocument();
    expect(screen.getByTestId('place-zone.school')).toHaveTextContent(/important.*alerts go to leo\./i);
    expect(screen.getByTestId('place-zone.park')).not.toHaveTextContent(/important/i);
    expect(screen.getByTestId('places-panel')).toHaveTextContent(/you can add your own places/i);
  });

  it('offers to save a place someone keeps visiting, ready to alert', async () => {
    getVisitSuggestions.mockResolvedValue([
      { lat: 39.69, lon: -104.82, count: 3, total_s: 5400, last_since: 1, last_ts: 2, place: 'Corner Cafe' },
    ]);
    renderPanel(<PlacesPanel places={[]} members={members} canEdit onSaved={vi.fn()} currentUser="dad" isAdmin />);
    await userEvent.click(await screen.findByRole('button', { name: /add as a place/i }));
    expect(screen.getByLabelText('Place name')).toHaveValue('Corner Cafe');
    // A spot you keep going back to starts as an important place, so the alert
    // picker is already open.
    expect(screen.getByTestId('place-form')).toHaveTextContent(/alerts go to everyone/i);
  });

  it('shows nothing with no places', () => {
    const { container } = renderPanel(<PlacesPanel places={[]} members={members} canEdit onSaved={vi.fn()} currentUser="dad" isAdmin />);
    expect(container).toBeEmptyDOMElement();
  });

  it('an admin picks the icon a household place shows on the map', async () => {
    renderPanel(<PlacesPanel places={[school]} members={members} canEdit onSaved={vi.fn()} currentUser="dad" isAdmin />);
    await userEvent.selectOptions(screen.getByRole('combobox', { name: /map icon for school/i }), 'gym');
    await waitFor(() =>
      expect(setPlaceSettings).toHaveBeenCalledWith('zone.school', { important: false, notify: [], icon: 'gym' }),
    );
  });

  it('only shows the icon to someone who cannot change a household place', () => {
    renderPanel(<PlacesPanel places={[school]} members={members} canEdit={false} onSaved={vi.fn()} currentUser="leo" isAdmin={false} />);
    expect(screen.queryByRole('combobox', { name: /map icon for school/i })).not.toBeInTheDocument();
  });

  it("the owner of a saved place changes its icon, and someone else's has no edit button", async () => {
    const mine = { id: 'a'.repeat(32), entity_id: `place.${'a'.repeat(32)}`, name: 'Gymnastics', lat: 39.69, lon: -104.82, radius: 150,
      scope: 'family' as const, owner: 'leo', important: false, notify: [] };
    const theirs = { ...mine, id: 'b'.repeat(32), entity_id: `place.${'b'.repeat(32)}`, name: 'Study', owner: 'sam' };
    getSavedPlaces.mockResolvedValue([mine, theirs]);
    updateSavedPlace.mockResolvedValue({ ...mine, icon: 'gym' });
    const onSaved = vi.fn();
    renderPanel(<PlacesPanel places={[]} members={members} canEdit={false} onSaved={onSaved} currentUser="leo" isAdmin={false} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Gymnastics' }));
    expect(screen.queryByRole('button', { name: 'Edit Study' })).not.toBeInTheDocument();
    await userEvent.selectOptions(screen.getByRole('combobox', { name: /map icon for gymnastics/i }), 'gym');
    await userEvent.click(screen.getByRole('button', { name: 'Save place' }));
    await waitFor(() => expect(updateSavedPlace).toHaveBeenCalledWith(mine.id, expect.objectContaining({ icon: 'gym' })));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
  });

  it('opens a new place from a map search pick, filled in', async () => {
    const prefill = { name: 'Starbucks', lat: 33.425512, lon: -111.940013 };
    renderPanel(<PlacesPanel places={[school]} members={members} canEdit onSaved={vi.fn()} currentUser="dad" isAdmin prefill={prefill} />);
    const form = await screen.findByTestId('place-form');
    expect(within(form).getByLabelText('Place name')).toHaveValue('Starbucks');
    expect(within(form).getByLabelText('Latitude')).toHaveValue('33.42551');
    expect(within(form).getByLabelText('Longitude')).toHaveValue('-111.94001');
  });

  it('fills a new place from an address search, keeping a typed name', async () => {
    searchPlaces.mockResolvedValue({
      results: [{ name: '1 East Washington Street', address: 'Phoenix, AZ', lat: 33.448, lon: -112.073, kind: 'address', bbox: null }],
      available: true,
    });
    renderPanel(<PlacesPanel places={[school]} members={members} canEdit onSaved={vi.fn()} currentUser="dad" isAdmin />);
    await userEvent.click(await screen.findByTestId('add-place'));
    const form = screen.getByTestId('place-form');
    await userEvent.type(within(form).getByLabelText('Place name'), "Grandma's");
    await userEvent.type(within(form).getByRole('combobox', { name: "Find the place's address" }), '1 E Washington St{Enter}');
    await userEvent.click(await screen.findByRole('option', { name: /1 East Washington Street/ }));
    expect(within(form).getByLabelText('Place name')).toHaveValue("Grandma's");
    expect(within(form).getByLabelText('Latitude')).toHaveValue('33.44800');
    expect(within(form).getByLabelText('Longitude')).toHaveValue('-112.07300');
  });
});
