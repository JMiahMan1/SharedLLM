import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { server } from './setup';
import LiveFamilyMap, { type MapPlace } from '../components/geo/LiveFamilyMap';
import { placeKind } from '../lib/avatarMarker';
import { isNight, resolveMapScheme, setMapStyle, sunTimes } from '../lib/mapStyle';
import {
  STALE_MAX_AGE_MS,
  ageLabel,
  buildLiveMembers,
  classifyLocation,
  clusterKey,
  clusterMembers,
  distanceMeters,
  placeKeyFor,
  spiderOffsets,
} from '../components/geo/liveLocations';

function renderMap(
  zones: MapPlace[] = [],
  props: { onSelectMember?: (userId: string) => void } = {},
) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  });
  return render(
    <QueryClientProvider client={client}>
      <LiveFamilyMap zones={zones} {...props} />
    </QueryClientProvider>
  );
}

describe('classifyLocation', () => {
  const now = 1_700_000_000_000;
  const nowSec = now / 1000;

  it('marks a fresh fix as live', () => {
    const m = classifyLocation(
      'alex',
      { latitude: 39.69, longitude: -104.92, updated_at: nowSec - 30 },
      now
    );
    expect(m?.freshness).toBe('live');
  });

  it('marks a few-minutes-old fix as recent', () => {
    const m = classifyLocation(
      'alex',
      { latitude: 39.69, longitude: -104.92, updated_at: nowSec - 300 },
      now
    );
    expect(m?.freshness).toBe('recent');
  });

  it('marks an old fix as stale without claiming a cause', () => {
    const m = classifyLocation(
      'alex',
      { latitude: 39.69, longitude: -104.92, updated_at: nowSec - 3600 },
      now
    );
    expect(m?.freshness).toBe('stale');
  });

  it('ages a re-sent fix by when it was taken, not when it arrived', () => {
    const m = classifyLocation(
      'sam',
      { latitude: 39.69, longitude: -104.92, timestamp: nowSec - 3600, updated_at: nowSec - 5 },
      now
    );
    expect(m?.freshness).toBe('stale');
  });

  it('rejects invalid and null-island fixes', () => {
    expect(classifyLocation('x', { latitude: NaN, longitude: 1 })).toBeNull();
    expect(classifyLocation('x', { latitude: 0, longitude: 0 })).toBeNull();
  });
});

describe('clustering nearby members', () => {
  const now = 1_700_000_000_000;
  const nowSec = now / 1000;

  it('measures distance between coordinates', () => {
    // ~111 m per 0.001 degrees of latitude
    const d = distanceMeters(39.29, -104.92, 39.291, -104.92);
    expect(d).toBeGreaterThan(100);
    expect(d).toBeLessThan(125);
  });

  it('collapses one phone posting under two keys into a single pin', () => {
    const members = [
      { userId: 'alex', lat: 39.7384, lon: -104.994, accuracy: 15, ageMs: 20_000, freshness: 'live' as const },
      { userId: 'default', lat: 39.73845, lon: -104.99403, accuracy: 60, ageMs: 200_000, freshness: 'recent' as const },
    ];
    const clusters = clusterMembers(members);
    expect(clusters).toHaveLength(1);
    // the freshest member leads
    expect(clusters[0].lead.userId).toBe('alex');
    expect(clusters[0].members.map((m) => m.userId)).toContain('default');
  });

  it('keeps genuinely separate members apart', () => {
    const members = [
      { userId: 'a', lat: 39.7384, lon: -104.994, accuracy: 10, ageMs: 10_000, freshness: 'live' as const },
      { userId: 'b', lat: 39.79, lon: -105.02, accuracy: 10, ageMs: 10_000, freshness: 'live' as const },
    ];
    expect(clusterMembers(members)).toHaveLength(2);
  });

  it('brings people in the same place together however far the fixes scatter', () => {
    const home = { id: 'zone.home', name: 'Home', lat: 39.74, lon: -105.00, radius: 10000 };
    // Same as the "separate" pair above: ~7 km apart, so distance alone would
    // never merge them - but both are inside home.
    const members = [
      { userId: 'a', lat: 39.7384, lon: -104.994, accuracy: 10, ageMs: 10_000, freshness: 'live' as const },
      { userId: 'b', lat: 39.79, lon: -105.02, accuracy: 10, ageMs: 10_000, freshness: 'live' as const },
    ];
    expect(clusterMembers(members, 60, (m) => placeKeyFor(m, [home]))).toHaveLength(1);
  });

  it('names the smallest place a point is standing in', () => {
    const town = { id: 'zone.town', name: 'Town', lat: 39.74, lon: -105.00, radius: 5000 };
    const school = { id: 'zone.school', name: 'School', lat: 39.7384, lon: -104.994, radius: 100 };
    expect(placeKeyFor({ lat: 39.7384, lon: -104.994 }, [town, school])).toBe('zone.school');
    expect(placeKeyFor({ lat: 34.0, lon: -104.92 }, [town, school])).toBeNull();
  });

  it('groups pins that would overlap on screen, with no place and beyond the metre radius', () => {
    // ~400 m apart and no saved place covers them: metres alone keep them apart.
    const members = [
      { userId: 'a', lat: 39.7384, lon: -104.994, accuracy: 10, ageMs: 10_000, freshness: 'live' as const },
      { userId: 'b', lat: 39.7420, lon: -104.994, accuracy: 10, ageMs: 5_000, freshness: 'live' as const },
    ];
    expect(clusterMembers(members, 150)).toHaveLength(2);
    // Zoomed out, ~10 m to the pixel: 40 px apart, so the avatars would overlap.
    const zoomedOut = (m: { lat: number; lon: number }) => ({ x: m.lon * 1e4, y: -m.lat * 1e4 });
    const out = clusterMembers(members, 150, undefined, { project: zoomedOut, pixelRadius: 40 });
    expect(out).toHaveLength(1);
    expect(out[0].lead.userId).toBe('b');
    // Zoomed in, the same pair is hundreds of pixels apart and splits again.
    const zoomedIn = (m: { lat: number; lon: number }) => ({ x: m.lon * 1e5, y: -m.lat * 1e5 });
    expect(clusterMembers(members, 150, undefined, { project: zoomedIn, pixelRadius: 40 })).toHaveLength(2);
  });

  it('chains neighbours into one group instead of stacking a second pin on the first', () => {
    // a-b and b-c are each ~110 m apart; a-c is ~220 m. A greedy pass that saw
    // a, then c, then b left c on its own pin right next to the group.
    const members = [
      { userId: 'a', lat: 39.29, lon: -104.92, accuracy: 10, ageMs: 10_000, freshness: 'live' as const },
      { userId: 'c', lat: 39.292, lon: -104.92, accuracy: 10, ageMs: 10_000, freshness: 'live' as const },
      { userId: 'b', lat: 39.291, lon: -104.92, accuracy: 10, ageMs: 10_000, freshness: 'live' as const },
    ];
    const clusters = clusterMembers(members, 150);
    expect(clusters).toHaveLength(1);
    expect(clusterKey(clusters[0])).toBe('a|b|c');
  });

  it('fans a group out into pins that do not touch', () => {
    for (const count of [2, 3, 5, 8]) {
      const offsets = spiderOffsets(count);
      expect(offsets).toHaveLength(count);
      for (let i = 0; i < count; i++) {
        for (let j = i + 1; j < count; j++) {
          const gap = Math.hypot(offsets[i].x - offsets[j].x, offsets[i].y - offsets[j].y);
          expect(gap).toBeGreaterThanOrEqual(34);
        }
      }
    }
  });

  it('ignores staleness when distance is what matters', () => {
    const m = classifyLocation(
      'alex',
      { latitude: 39.7384, longitude: -104.994, updated_at: nowSec - 10 },
      now
    );
    expect(m).not.toBeNull();
  });
});

describe('buildLiveMembers', () => {
  const now = 1_700_000_000_000;
  const nowSec = now / 1000;

  it('keeps a stale member as a dimmed last-seen pin', () => {
    const members = buildLiveMembers(
      { alex: { latitude: 39.69, longitude: -104.92, updated_at: nowSec - 3600 } },
      now
    );
    expect(members).toHaveLength(1);
    expect(members[0].freshness).toBe('stale');
  });

  it('drops a member whose last fix is older than the 24 h cap', () => {
    const members = buildLiveMembers(
      { ghost: { latitude: 39.69, longitude: -104.92, updated_at: nowSec - STALE_MAX_AGE_MS / 1000 - 60 } },
      now
    );
    expect(members).toHaveLength(0);
  });
});

describe('ageLabel', () => {  it('formats freshness in human terms', () => {
    expect(ageLabel(5_000)).toBe('just now');
    expect(ageLabel(60_000)).toBe('1 min ago');
    expect(ageLabel(5 * 60_000)).toBe('5 min ago');
    expect(ageLabel(60 * 60_000)).toBe('1 hr ago');
    expect(ageLabel(3 * 60 * 60_000)).toBe('3 hrs ago');
  });
});

describe('LiveFamilyMap', () => {
  const nowSec = Date.now() / 1000;

  beforeEach(() => {
    server.use(
      http.get('/api/users/location/all', () =>
        HttpResponse.json({
          alex: { latitude: 39.7384, longitude: -104.994, accuracy: 15, updated_at: nowSec - 20 },
          work: { latitude: 39.79, longitude: -105.02, accuracy: 40, updated_at: nowSec - 300 },
        })
      ),
      http.get('/api/users/family-directory', () =>
        HttpResponse.json([
          {
            username: 'alex',
            display_name: 'Alex',
            nextcloud_user: 'alex',
            avatar: 'preset:jonahs-whale',
          },
        ])
      ),
    );
  });

  afterEach(() => {
    server.resetHandlers();
    vi.restoreAllMocks();
  });

  it('flies to the focused member once, not on every render', async () => {
    const maplibre = await import('maplibre-gl');
    const fly = vi.spyOn(maplibre.Map.prototype, 'flyTo');
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
    const view = (zones: MapPlace[]) => (
      <QueryClientProvider client={client}>
        <LiveFamilyMap focusUserId="alex" zones={zones} />
      </QueryClientProvider>
    );
    const { rerender } = render(view([]));
    await waitFor(() => expect(fly).toHaveBeenCalledTimes(1));
    // A parent that rebuilds its props every render (the member page did) must
    // not send the camera off again: each fly ends in a zoom change, which
    // renders again, and the page locked up in that loop.
    for (let i = 0; i < 5; i += 1) rerender(view([]));
    await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
    expect(fly).toHaveBeenCalledTimes(1);
  });

  it('shows only members with a recent fix', async () => {
    renderMap();
    await waitFor(() => {
      expect(screen.getByTestId('live-map-count')).toHaveTextContent('2 sharing location');
    });
  });

  it("draws the member's picture inside the pin, with initials for anyone else", async () => {
    renderMap();
    await waitFor(() => {
      expect(screen.getByTestId('live-map-count')).toHaveTextContent('2 sharing location');
    });

    const pins = await waitFor(() => {
      const found = [...document.querySelectorAll('[data-testid="map-avatar-marker"]')];
      expect(found).toHaveLength(2);
      expect(found.some((pin) => pin.getAttribute('data-avatar-kind') === 'preset')).toBe(true);
      return found;
    });
    const kinds = pins.map((pin) => pin.getAttribute('data-avatar-kind'));
    expect(kinds).toContain('preset');
    expect(kinds).toContain('initials');
    const picture = pins.find((pin) => pin.getAttribute('data-avatar-kind') === 'preset');
    expect(picture).toHaveAttribute('aria-label', 'Alex');
    expect(picture?.textContent).toContain('🐋');
  });

  it('explains when nobody is sharing location', async () => {
    server.use(http.get('/api/users/location/all', () => HttpResponse.json({})));
    renderMap();
    await waitFor(() => {
      expect(screen.getByTestId('live-map-count')).toHaveTextContent(
        'No one is sharing location right now'
      );
    });
  });

  it('shows a last-seen pin for a member whose tracking stopped', async () => {
    server.use(
      http.get('/api/users/location/all', () =>
        HttpResponse.json({
          offline_user: {
            latitude: 39.69,
            longitude: -104.92,
            updated_at: nowSec - 60 * 60,
          },
        })
      )
    );
    renderMap();
    await waitFor(() => {
      expect(screen.getByTestId('live-map-count')).toHaveTextContent('1 last seen');
    });
  });

  it('does not claim sharing is off, because a stale fix has two causes', async () => {
    // A stale position means either the user turned sharing off OR their app
    // stopped reporting. This map only ever sees other people's devices, so it
    // cannot tell -- and it was wrong in production: sharing was demonstrably
    // on while the footer said otherwise.
    server.use(
      http.get('/api/users/location/all', () =>
        HttpResponse.json({
          offline_user: {
            latitude: 39.69,
            longitude: -104.92,
            updated_at: nowSec - 60 * 60,
          },
        })
      )
    );
    renderMap();
    // Gate on the text, not the element: live-map-count renders immediately
    // with "No one is sharing" before the query settles, so findByTestId alone
    // reads the pre-data state.
    await waitFor(() =>
      expect(screen.getByTestId('live-map-count')).toHaveTextContent('1 last seen')
    );
    expect(screen.getByTestId('live-map-count')).not.toHaveTextContent(/sharing is off/i);
  });

  it('counts sharing and last-seen members separately', async () => {
    server.use(
      http.get('/api/users/location/all', () =>
        HttpResponse.json({
          alex: { latitude: 39.7384, longitude: -104.994, accuracy: 15, updated_at: nowSec - 20 },
          offline_user: { latitude: 39.69, longitude: -104.92, updated_at: nowSec - 60 * 60 },
        })
      )
    );
    renderMap();
    await waitFor(() => {
      expect(screen.getByTestId('live-map-count')).toHaveTextContent(
        '1 sharing location | 1 last seen'
      );
    });
  });
  it('shows both people when they share a location', async () => {
    server.use(
      http.get('/api/users/location/all', () => HttpResponse.json({
        alex: { latitude: 39.7384, longitude: -104.994, accuracy: 15, updated_at: nowSec - 20 },
        sam: { latitude: 39.7384, longitude: -104.994, accuracy: 12, updated_at: nowSec - 30 },
      })),
      http.get('/api/users/family-directory', () => HttpResponse.json([
        { username: 'alex', display_name: 'Alex', nextcloud_user: 'alex', avatar: 'preset:jonahs-whale' },
        { username: 'sam', display_name: 'Sam', nextcloud_user: 'sam', avatar: '' },
      ])),
    );
    renderMap();
    const cluster = await waitFor(() => {
      const found = document.querySelector('[data-testid="map-avatar-cluster"]');
      expect(found).not.toBeNull();
      return found as HTMLElement;
    });
    expect(cluster.getAttribute('data-avatar-count')).toBe('2');
    expect(cluster.querySelectorAll('[data-testid="map-avatar-marker"]')).toHaveLength(2);
    expect(screen.getByTestId('live-map-count').textContent).toContain('2 sharing location');
  });

  it('opens a group into separate pins on tap, and folds it back on zoom', async () => {
    server.use(
      http.get('/api/users/location/all', () => HttpResponse.json({
        alex: { latitude: 39.7384, longitude: -104.994, accuracy: 15, updated_at: nowSec - 20 },
        sam: { latitude: 39.73842, longitude: -104.99401, accuracy: 12, updated_at: nowSec - 30 },
      })),
      http.get('/api/users/family-directory', () => HttpResponse.json([
        { username: 'alex', display_name: 'Alex', nextcloud_user: 'alex', avatar: 'preset:jonahs-whale' },
        { username: 'sam', display_name: 'Sam', nextcloud_user: 'sam', avatar: '' },
      ])),
    );
    renderMap();
    await waitFor(() => {
      expect(document.querySelector('[data-testid="map-avatar-cluster"]')).not.toBeNull();
    });
    // No saved place covers this spot: the pair still shares one pin.
    expect(document.querySelectorAll('[data-testid="map-avatar-cluster"]')).toHaveLength(1);
    expect(document.querySelectorAll('.maplibregl-marker[data-testid="map-avatar-marker"]')).toHaveLength(0);

    // The map's first fit can still be zooming, and a zoom folds an open
    // group back up; tap again until the fit has settled.
    await waitFor(() => {
      const group = document.querySelector('[data-testid="map-avatar-cluster"]');
      if (group) fireEvent.click(group.closest('.maplibregl-marker') as HTMLElement);
      expect(document.querySelector('[data-testid="map-avatar-cluster"]')).toBeNull();
      expect(document.querySelectorAll('[data-testid="map-avatar-marker"]')).toHaveLength(2);
    });
    const pins = [...document.querySelectorAll('.maplibregl-marker[data-testid="map-avatar-marker"]')] as HTMLElement[];
    expect(pins).toHaveLength(2);
    // Fanned out: the two pins no longer sit on the same spot.
    const at = (pin: HTMLElement) => `${pin.style.left},${pin.style.top},${pin.style.transform}`;
    expect(at(pins[0])).not.toBe(at(pins[1]));

    act(() => {
      fireEvent.click(document.querySelector('.maplibregl-ctrl-zoom-out') as HTMLElement);
    });
    await waitFor(() => {
      expect(document.querySelector('[data-testid="map-avatar-cluster"]')).not.toBeNull();
    });
  });

  it('selects a person when a pin is tapped and onSelectMember is provided', async () => {
    const onSelectMember = vi.fn();
    server.use(
      http.get('/api/users/location/all', () =>
        HttpResponse.json({
          alex: { latitude: 39.7384, longitude: -104.994, accuracy: 15, updated_at: nowSec - 20 },
        })
      ),
      http.get('/api/users/family-directory', () =>
        HttpResponse.json([{ username: 'alex', display_name: 'Alex', nextcloud_user: 'alex', avatar: '' }])
      ),
    );
    renderMap([], { onSelectMember });
    const pin = await waitFor(() => {
      const found = document.querySelector('[data-testid="map-avatar-marker"]');
      expect(found).not.toBeNull();
      return found as HTMLElement;
    });
    fireEvent.click(pin.closest('.maplibregl-marker') as HTMLElement);
    expect(onSelectMember).toHaveBeenCalledTimes(1);
    expect(onSelectMember).toHaveBeenCalledWith('alex');
    expect(document.querySelector('.maplibregl-popup-content')).toBeNull();
  });

  it('opens a popup for a single pin when onSelectMember is not provided', async () => {
    server.use(
      http.get('/api/users/location/all', () =>
        HttpResponse.json({
          alex: { latitude: 39.7384, longitude: -104.994, accuracy: 15, updated_at: nowSec - 20 },
        })
      ),
      http.get('/api/users/family-directory', () =>
        HttpResponse.json([{ username: 'alex', display_name: 'Alex', nextcloud_user: 'alex', avatar: '' }])
      ),
    );
    renderMap();
    const pin = await waitFor(() => {
      const found = document.querySelector('[data-testid="map-avatar-marker"]');
      expect(found).not.toBeNull();
      return found as HTMLElement;
    });
    fireEvent.click(pin.closest('.maplibregl-marker') as HTMLElement);
    await waitFor(() => {
      expect(document.querySelector('.maplibregl-popup-content')?.textContent).toContain('Alex');
    });
  });

  it('selects a person from the at-place popup buttons when onSelectMember is provided', async () => {
    const HOME: MapPlace = { id: 'zone.home', name: 'Home', lat: 39.7384, lon: -104.994, radius: 100 };
    const onSelectMember = vi.fn();
    server.use(
      http.get('/api/users/location/all', () => HttpResponse.json({
        alex: { latitude: 39.7386, longitude: -104.9942, accuracy: 15, updated_at: nowSec - 20 },
        sam: { latitude: 39.7379, longitude: -104.9936, accuracy: 60, updated_at: nowSec - 30 },
      })),
      http.get('/api/users/family-directory', () => HttpResponse.json([
        { username: 'alex', display_name: 'Alex', nextcloud_user: 'alex', avatar: '' },
        { username: 'sam', display_name: 'Sam Parker', nextcloud_user: 'sam', avatar: '' },
      ])),
    );
    renderMap([HOME], { onSelectMember });
    await waitFor(() => {
      expect(document.querySelector('[data-testid="map-place-group"]')).not.toBeNull();
    });
    // Let the markers settle (pictures and the directory rebuild them once),
    // so the button tapped is the one on screen.
    await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
    fireEvent.click(document.querySelector('[data-testid="map-place-group"]')!.closest('.maplibregl-marker') as HTMLElement);
    const button = await waitFor(() => {
      const found = screen.getByRole('button', { name: 'Show options for Sam Parker' });
      expect(found).toBeInTheDocument();
      return found;
    });
    fireEvent.click(button);
    expect(onSelectMember).toHaveBeenCalledWith('sam');
    expect(document.querySelector('.maplibregl-popup-content')).toBeNull();
  });

  describe('saved places', () => {
    const HOME: MapPlace = { id: 'zone.home', name: 'Home', lat: 39.7384, lon: -104.994, radius: 100 };
    const SCHOOL: MapPlace = { id: 'place.abc', name: 'Lincoln Elementary', lat: 39.76, lon: -104.97, radius: 150 };

    it('draws each place as a round pin with an icon for what it is', async () => {
      server.use(http.get('/api/users/location/all', () => HttpResponse.json({})));
      renderMap([HOME, SCHOOL]);
      await waitFor(() => expect(document.querySelectorAll('[data-testid="map-place-pin"]')).toHaveLength(2));
      const kinds = [...document.querySelectorAll('[data-testid="map-place-pin"]')].map((pin) => pin.getAttribute('data-place-kind'));
      expect(kinds.sort()).toEqual(['home', 'school']);
    });

    it('puts everyone at a place side by side in one pill above its pin', async () => {
      server.use(
        http.get('/api/users/location/all', () => HttpResponse.json({
          // Indoor fixes scattered around the house, and one person elsewhere.
          alex: { latitude: 39.7386, longitude: -104.9942, accuracy: 15, updated_at: nowSec - 20 },
          sam: { latitude: 39.7379, longitude: -104.9936, accuracy: 60, updated_at: nowSec - 30 },
          robin: { latitude: 39.89, longitude: -104.82, accuracy: 20, updated_at: nowSec - 40 },
        })),
        http.get('/api/users/family-directory', () => HttpResponse.json([
          { username: 'alex', display_name: 'Alex', nextcloud_user: 'alex', avatar: 'preset:jonahs-whale' },
          { username: 'sam', display_name: 'Sam Parker', nextcloud_user: 'sam', avatar: '' },
          { username: 'robin', display_name: 'Robin', nextcloud_user: 'robin', avatar: '' },
        ])),
      );
      renderMap([HOME]);
      const pill = await waitFor(() => {
        const found = document.querySelector('[data-testid="map-place-group"]');
        expect(found).not.toBeNull();
        return found as HTMLElement;
      });
      expect(pill.getAttribute('data-avatar-count')).toBe('2');
      expect(pill.getAttribute('aria-label')).toBe('Alex, Sam Parker at Home');
      // Each person is their own tile: picture, or initials ("SP").
      const tiles = [...pill.querySelectorAll('[data-testid="map-avatar-marker"]')];
      expect(tiles).toHaveLength(2);
      expect(tiles.map((t) => t.textContent)).toContain('SP');
      // Anchored above the pin, not on top of it: the marker is positioned by
      // MapLibre's bottom anchor, and the pill is a marker in its own right.
      expect(pill.closest('.maplibregl-marker')).not.toBeNull();
      // Robin is not at a place: his own pin, not in the pill.
      expect(document.querySelectorAll('[data-testid="map-avatar-marker"]')).toHaveLength(3);

      // Tap until the map's first fit has settled (see the group test above).
      await waitFor(() => {
        const content = document.querySelector('.maplibregl-popup-content')?.textContent ?? '';
        if (!content) fireEvent.click(document.querySelector('[data-testid="map-place-group"]')!.closest('.maplibregl-marker') as HTMLElement);
        expect(content).toContain('Sam Parker');
      });
      expect(document.querySelector('.maplibregl-popup-content')?.textContent).toContain('Home');
    });

    it('folds a crowd beyond five into +N', async () => {
      const crowd = Object.fromEntries(
        ['a1', 'b2', 'c3', 'd4', 'e5', 'f6', 'g7'].map((u) => [u, { latitude: 39.7384, longitude: -104.994, updated_at: nowSec - 10 }]),
      );
      server.use(http.get('/api/users/location/all', () => HttpResponse.json(crowd)));
      renderMap([HOME]);
      const pill = await waitFor(() => {
        const found = document.querySelector('[data-testid="map-place-group"]');
        expect(found).not.toBeNull();
        return found as HTMLElement;
      });
      expect(pill.querySelectorAll('[data-testid="map-avatar-marker"]')).toHaveLength(5);
      expect(pill.textContent).toContain('+2');
    });
  });

  it('turns the map dark when Settings says dark, and back for light', async () => {
    setMapStyle('light');
    try {
      renderMap();
      const map = await waitFor(() => {
        const found = document.querySelector('.maplibregl-map') as HTMLElement | null;
        expect(found).not.toBeNull();
        return found as HTMLElement;
      });
      expect(map.getAttribute('data-map-scheme')).toBe('light');
      act(() => setMapStyle('dark'));
      await waitFor(() => expect(map.getAttribute('data-map-scheme')).toBe('dark'));
      act(() => setMapStyle('light'));
      await waitFor(() => expect(map.getAttribute('data-map-scheme')).toBe('light'));
    } finally {
      setMapStyle('auto');
    }
  });

  it('renders place kinds by default', async () => {
    renderMap();
    await waitFor(() => {
      expect(screen.getByTestId('place-kinds')).toBeInTheDocument();
    });
  });

  it('hides place kinds with placeButtons=false', async () => {
    const client2 = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
    render(
      <QueryClientProvider client={client2}>
        <LiveFamilyMap zones={[]} placeButtons={false} />
      </QueryClientProvider>
    );
    await waitFor(() => {
      expect(screen.getByTestId('live-map-count')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('place-kinds')).not.toBeInTheDocument();
  });

  it('hides place kinds and makes no place/fuel requests when placeButtons=false with stored kinds', async () => {
    localStorage.setItem('wander.map.places', 'food,fuel');
    const nearbyCalls: string[] = [];
    const fuelCalls: string[] = [];
    server.use(
      http.get('/api/geo/places/nearby', ({ request }) => {
        nearbyCalls.push(new URL(request.url).search);
        return HttpResponse.json({ places: [], fuel_prices: undefined });
      }),
      http.get('/api/geo/fuel-prices', ({ request }) => {
        fuelCalls.push(new URL(request.url).search);
        return HttpResponse.json({ location: 'test', source: 'test', prices: { regular: null, midgrade: null, premium: null, diesel: null } });
      })
    );
    const client2 = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
    render(
      <QueryClientProvider client={client2}>
        <LiveFamilyMap zones={[]} placeButtons={false} />
      </QueryClientProvider>
    );
    await waitFor(() => {
      expect(screen.getByTestId('live-map-count')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('place-kinds')).not.toBeInTheDocument();
    // Give any potential requests time to fire (they shouldn't)
    await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
    expect(nearbyCalls.length).toBe(0);
    expect(fuelCalls.length).toBe(0);
    expect(localStorage.getItem('wander.map.places')).toBe('food,fuel');
  });
});

describe('map style', () => {
  // Denver, 2026-06-21: sunrise ~05:32, sunset ~20:31 local (MDT, UTC-6).
  const CITY = { lat: 39.74, lon: -104.99 };
  const at = (iso: string) => Date.parse(iso);

  it('works out sunrise and sunset to within a few minutes', () => {
    const sun = sunTimes(at('2026-06-21T19:00:00Z'), CITY.lat, CITY.lon)!;
    expect(Math.abs(sun.sunrise - at('2026-06-21T11:32:00Z'))).toBeLessThan(5 * 60_000);
    expect(Math.abs(sun.sunset - at('2026-06-22T02:31:00Z'))).toBeLessThan(5 * 60_000);
  });

  it('auto is light by day and dark after sunset', () => {
    expect(resolveMapScheme('auto', at('2026-06-21T20:00:00Z'), CITY)).toBe('light'); // 2 pm
    expect(resolveMapScheme('auto', at('2026-06-22T03:30:00Z'), CITY)).toBe('dark'); // 9:30 pm
    expect(resolveMapScheme('auto', at('2026-06-21T11:00:00Z'), CITY)).toBe('dark'); // 5 am
  });

  it('a fixed choice wins over the clock', () => {
    expect(resolveMapScheme('dark', at('2026-06-21T20:00:00Z'), CITY)).toBe('dark');
    expect(resolveMapScheme('light', at('2026-06-22T03:30:00Z'), CITY)).toBe('light');
  });

  it('falls back to 7 pm - 6 am without a position', () => {
    const local = (h: number) => new Date(2026, 5, 21, h, 0).getTime();
    expect(isNight(local(20))).toBe(true);
    expect(isNight(local(5))).toBe(true);
    expect(isNight(local(12))).toBe(false);
  });
});

describe('placeKind', () => {
  it('reads what a place is from its zone icon, id or name', () => {
    expect(placeKind({ id: 'zone.home', name: 'Home' })).toBe('home');
    expect(placeKind({ name: 'Grandma', icon: 'mdi:home-heart' })).toBe('home');
    expect(placeKind({ name: 'Lincoln Elementary' })).toBe('school');
    expect(placeKind({ name: 'Dad', icon: 'mdi:briefcase' })).toBe('work');
    expect(placeKind({ name: 'Grace Church' })).toBe('church');
    expect(placeKind({ name: 'Costco' })).toBe('store');
    expect(placeKind({ name: 'Somewhere' })).toBe('place');
    // One chosen in Jarvis wins over the name.
    expect(placeKind({ id: 'zone.home', name: 'Home', icon: 'friends' })).toBe('friends');
  });
});
