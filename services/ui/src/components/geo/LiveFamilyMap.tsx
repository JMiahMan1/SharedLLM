import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useQueries, useQuery } from '@tanstack/react-query';
import { Marker, NavigationControl, Point, Popup, type Map as MapLibreMap } from 'maplibre-gl';
import { Fuel, ShoppingBag, Trees, Utensils } from 'lucide-react';
import { api } from '../../services/api';
import { userLocationsQuery } from '../../lib/wanderQueries';
import {
  getMapStyle,
  resolveMapScheme,
  subscribeMapStyle,
  type MapScheme,
} from '../../lib/mapStyle';
import {
  PLACE_PIN_SIZE,
  avatarClusterMarkerHtml,
  avatarMarkerHtml,
  escapeHtml,
  placeGroupHtml,
  placeGroupLayout,
  placeKind,
  placePinHtml,
  type AvatarMarkerOptions,
} from '../../lib/avatarMarker';
import { findFamilyMember, useFamilyDirectory, type FamilyLookup } from '../chat/familyDirectory';
import {
  FRESHNESS_STYLE,
  STALE_MAX_AGE_MS,
  ageLabel,
  buildLiveMembers,
  clusterKey,
  clusterMembers,
  distanceMeters,
  placeKeyFor,
  spiderOffsets,
  type LiveFamilyMember,
} from './liveLocations';
import { createVectorMap, schemeAtMapCentre, setMapScheme } from '../../lib/vectorMap';
import PlaceSearch, { type PlaceSearchPick } from './PlaceSearch';
import type { DirectionsRoute, NearbyKind, NearbyPlace } from '../../types/api';
import { drawRoutes, routeBounds, routeMidpoint, ROUTE_LAYERS } from '../../lib/routeLayer';
import { formatRouteDuration } from '../../lib/routeFormat';
import { GAS_PRICE_MIN_ZOOM, gasCentreKey } from '../../lib/gasStations';
import {
  PLACE_KINDS,
  PLACES_LAYERS,
  PLACES_MIN_ZOOM,
  drawNearbyPlaces,
  fuelPriceText,
  placeDetailLines,
  placesCentreKey,
  removeNearbyPlaces,
  setStoredPlaceKinds,
  storedPlaceKinds,
  toggleKind,
} from '../../lib/nearbyPlacesLayer';

/** Continental-US view used until there is a home zone or a member to centre on. */
const DEFAULT_CENTER: [number, number] = [-98.35, 39.5];
const DEFAULT_ZOOM = 4;

/**
 * How close two fixes must be to count as together when they are not in the
 * same named place. Indoor GPS scatters by a hundred metres or more, so this is
 * roomier than the 60 m `clusterMembers` defaults to.
 */
const NEARBY_CLUSTER_M = 150;

/** Roomier fallback used only when no places are known at all (the zones call
 * failed or Home Assistant is unreachable): without a place to group by, the
 * distance rule is all that is left, and a family in one house should still
 * share a pin rather than sit on separate ones. */
const NO_PLACE_CLUSTER_M = 300;

/**
 * Slack around a place's own radius when deciding who is "at" it. Home
 * Assistant zones are often drawn tight (100 m), while an indoor fix can sit a
 * couple of hundred metres off, which would otherwise leave two people at home
 * on separate pins.
 */
const PLACE_SLACK_M = 250;

/**
 * Pins closer than this on screen merge into one group, whatever the distance
 * in metres. An avatar is 34 px across, so anything nearer overlaps; this is
 * what keeps a zoomed-out map from piling a family into an unreadable stack,
 * and it re-groups every time the zoom changes.
 */
const OVERLAP_CLUSTER_PX = 40;

export interface MapPlace {
  id: string;
  name: string;
  lat: number;
  lon: number;
  radius: number;
  /** Home Assistant's zone icon ("mdi:school"), which picks the pin's icon. */
  icon?: string;
}

/** Space between a place's pin and the pill of people above it. */
const PLACE_GROUP_LIFT_PX = 8;

/** How often "auto" re-checks whether the sun has set. */
const SCHEME_CHECK_MS = 60_000;

interface LiveFamilyMapProps {
  /** A fixed pixel height, or 'fill' to take the height of its container. */
  height?: number | 'fill';
  className?: string;
  /** Compact attribution: collapse the credit to an info button (phone full-screen map). */
  compactAttribution?: boolean;
  /** Pixels at the bottom of the map hidden under a sheet: routes are framed above them. */
  bottomInset?: number;
  /** Hide anyone whose fix is older than this (default 15 min). */
  maxAgeMs?: number;
  /** Centre the map on this user (matches the location key, case-insensitive). */
  focusUserId?: string | null;
  /** HA zones rendered as "Places" geofences. */
  zones?: MapPlace[];
  /** The family directory, so markers can draw real profile pictures. */
  people?: FamilyLookup;
  /** Show a search box over the map for addresses, businesses and places. */
  searchable?: boolean;
  /** Offered on a search result's pin ("Save as place"); hidden when absent. */
  onSaveSearchResult?: (pick: PlaceSearchPick) => void;
  /** Offered on a search result's pin ("Directions"); hidden when absent. */
  onDirectionsTo?: (pick: PlaceSearchPick) => void;
  /** Directions to draw: the chosen route over its grey alternatives. */
  routes?: DirectionsRoute[] | null;
  selectedRoute?: number;
  /** Tapping a grey alternative picks it. */
  onSelectRoute?: (index: number) => void;
  /** Follow each navigation fix until the driver pans the map. */
  followActive?: boolean;
  followPosition?: { lat: number; lon: number; at: number } | null;
  following?: boolean;
  onFollowingChange?: (following: boolean) => void;
  /** Route duration chips are useful for choices, but clutter active navigation. */
  routeDurationLabels?: boolean;
  /** Result places from meet in the middle, drawn as numbered pins while the meetup sheet is up. */
  meetupPlaces?: { name: string; lat: number; lon: number }[] | null;
  /** Which meetup pin is highlighted; matches the selected sheet row. */
  selectedMeetup?: number | null;
  /** Tapping a meetup pin selects that place, like tapping its row. */
  onSelectMeetup?: (index: number) => void;
  /** Show the nearby places toggle buttons (default true). */
  placeButtons?: boolean;
  /** Called when a person pin is tapped; receives the tapped member's userId. */
  onSelectMember?: (userId: string) => void;
}

const NO_ROUTES: DirectionsRoute[] = [];

/** Below this zoom the view is a whole region: results are not biased to it. */
const SEARCH_BIAS_MIN_ZOOM = 7;

/** One shared empty list, so "no data yet" is the same array every render. */
const NO_MEMBERS: LiveFamilyMember[] = [];
/** No nearby kinds: a map without the place buttons shows none of them. */
const NO_KINDS: NearbyKind[] = [];

function elementFromHtml(html: string): HTMLElement {
  const template = document.createElement('template');
  template.innerHTML = html.trim();
  return (template.content.firstElementChild as HTMLElement | null) ?? document.createElement('span');
}

/**
 * Live map of family members whose app has location sharing on.
 *
 * The basemap is the household's own vector archive (lib/vectorMap), so no
 * public tile service gets the family's map views. A member with GPS off
 * simply stops updating: their marker ages out and is dropped rather than
 * showing a stale position as if it were current.
 */
export default function LiveFamilyMap({
  height = 320,
  className = '',
  compactAttribution = false,
  bottomInset = 0,
  maxAgeMs = STALE_MAX_AGE_MS,
  focusUserId = null,
  zones = [],
  people,
  searchable = false,
  onSaveSearchResult,
  onDirectionsTo,
  routes = null,
  selectedRoute = 0,
  onSelectRoute,
  followActive = false,
  followPosition = null,
  following = true,
  onFollowingChange,
  routeDurationLabels = true,
  meetupPlaces = null,
  selectedMeetup = null,
  onSelectMeetup,
  placeButtons = true,
  onSelectMember,
}: LiveFamilyMapProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  /** Read once at mount: the credit style is fixed for this map's lifetime. */
  const compactAttributionRef = useRef(compactAttribution);
  /** Read when a route is framed, so a sheet moving later does not refit it. */
  const bottomInsetRef = useRef(bottomInset);
  useEffect(() => {
    bottomInsetRef.current = bottomInset;
  }, [bottomInset]);
  const mapRef = useRef<MapLibreMap | null>(null);
  /** Only auto-fit once: 30 s polls must not yank the view away from the user. */
  const hasFitMembersRef = useRef(false);
  /** Grouping depends on how far apart pins sit on screen, so it tracks zoom. */
  const [zoom, setZoom] = useState(DEFAULT_ZOOM);
  /** The group fanned out into individual pins after a tap, by `clusterKey`. */
  const [expandedKey, setExpandedKey] = useState<string | null>(null);
  /** The marker whose popup is open, so a redraw (every poll) reopens it. */
  const openPopupRef = useRef<string | null>(null);
  const redrawingRef = useRef(false);
  /** Light or dark follows the same setting as the rest of Wander. */
  const [scheme, setScheme] = useState<MapScheme>(() => resolveMapScheme(getMapStyle(), Date.now()));
  const appliedSchemeRef = useRef<MapScheme>(scheme);
  /** Nearby places are off until asked for; the choice is remembered here. */
  const [placeKinds, setPlaceKinds] = useState<NearbyKind[]>(() => storedPlaceKinds());
  const effectiveKinds = placeButtons ? placeKinds : NO_KINDS;
  const gasOn = effectiveKinds.includes('fuel');
  /** The map centre's rounded key: where the area fuel price comes from. */
  const [gasCentre, setGasCentre] = useState('');
  const [placesCentre, setPlacesCentre] = useState('');
  const placePopupRef = useRef<Popup | null>(null);

  // The one shared location query (see wanderQueries); freshness is worked out
  // in `select`, against the time the data arrived, so render stays pure.
  // A failed feed must not read as "nobody is sharing": that is a claim
  // about the family, and the map cannot know it when the request failed.
  // A stable select: react-query then hands back the same array until the
  // locations change. An inline arrow made a new array every render, which
  // re-ran the marker and focus effects, and the focus fly's zoomend set state
  // and rendered again: the member page's map rebuilt its markers thousands of
  // times a second and its tabs stopped answering taps.
  const selectMembers = useCallback(
    (raw: Parameters<typeof buildLiveMembers>[0]) => buildLiveMembers(raw, Date.now(), maxAgeMs),
    [maxAgeMs],
  );
  const { data: members = NO_MEMBERS, isError: locationsError } = useQuery({
    ...userLocationsQuery,
    select: selectMembers,
  });

  // Which place each member is standing in, so two people at home share one pin
  // however far their indoor fixes scatter.
  const placeKeys = useMemo(() => {
    const keys = new Map<string, string>();
    if (zones.length) {
      for (const member of members) {
        const key = placeKeyFor(member, zones, PLACE_SLACK_M);
        if (key) keys.set(member.userId, key);
      }
    }
    return keys;
  }, [members, zones]);

  // Wander already has the directory; the fallback keeps the map self-contained
  // for any other caller. Same query key, so this never fetches twice.
  const fallbackPeople = useFamilyDirectory();
  const directory = people ?? fallbackPeople;

  /** Each live location key to its household account, when we know one. */
  const personByUser = useMemo(() => {
    const byUser = new Map<string, ReturnType<typeof findFamilyMember>>();
    for (const member of members) {
      byUser.set(member.userId, findFamilyMember(directory, member.userId, member.userId));
    }
    return byUser;
  }, [members, directory]);

  /** Uploaded photos only: presets are drawn from code and need no fetch. */
  const avatarTargets = useMemo(() => {
    const seen = new Set<string>();
    const targets: Array<{ key: string; username: string; version: string }> = [];
    for (const person of personByUser.values()) {
      if (!person?.avatar?.startsWith('upload:')) continue;
      const key = `${person.username}:${person.avatar}`;
      if (seen.has(key)) continue;
      seen.add(key);
      targets.push({ key, username: person.username, version: person.avatar });
    }
    return targets;
  }, [personByUser]);

  // Same query keys as UserAvatar, so chat and the map share one cached blob
  // per picture instead of downloading it again for every marker.
  const avatarResults = useQueries({
    queries: avatarTargets.map((target) => ({
      queryKey: ['avatar-image', target.username, target.version],
      queryFn: () => api.getAvatarImage(target.username, target.version),
      staleTime: Infinity,
      retry: false,
    })),
  });
  const avatarResultsRef = useRef(avatarResults);
  const avatarDataKey = avatarResults.map((result) => result.dataUpdatedAt || 0).join('|');
  useEffect(() => {
    avatarResultsRef.current = avatarResults;
  }, [avatarResults]);

  useEffect(() => {
    if (!containerRef.current) return;
    const container = containerRef.current;
    const map = createVectorMap(container, {
      center: DEFAULT_CENTER,
      zoom: DEFAULT_ZOOM,
      scheme: appliedSchemeRef.current,
      compactAttribution: compactAttributionRef.current,
    });
    mapRef.current = map;
    // e2e tests inspect the live style (gas layers, their filter, minzoom).
    // Only a browser driven by automation gets the handle; nothing in the UI
    // reads it.
    if (navigator.webdriver) (window as unknown as { mapRef?: MapLibreMap }).mapRef = map;
    map.addControl(new NavigationControl({ showCompass: false }), 'top-left');
    // MapLibre opens the compact credit panel on first paint. Leave just its
    // info button covering the map; a tap still opens the full credit.
    if (compactAttributionRef.current) {
      const collapseCredit = () =>
        container.querySelector('.maplibregl-ctrl-attrib')?.classList.remove('maplibregl-compact-show');
      collapseCredit();
      map.once('idle', collapseCredit);
      // MapLibre reopens it on every resize (the sheet moving resizes the map)
      // and on a style swap (day and night).
      map.on('resize', collapseCredit);
      map.on('styledata', collapseCredit);
    }

    // Dark at sunset, light at sunrise, or as the setting says.
    const followScheme = () => setScheme(schemeAtMapCentre(map));
    followScheme();
    const schemeTimer = window.setInterval(followScheme, SCHEME_CHECK_MS);
    const stopSchemeWatch = subscribeMapStyle(followScheme);
    map.on('moveend', followScheme);

    // Fuel prices are area averages, so they are asked for where the map has
    // settled, not for a station. Two decimals (about a kilometre) keeps a
    // small pan on the same cached answer.
    const followCentre = () => {
      const centre = map.getCenter();
      setGasCentre(gasCentreKey(centre.lat, centre.lng));
      setPlacesCentre(placesCentreKey(centre.lat, centre.lng, map.getZoom()));
    };
    followCentre();
    map.on('moveend', followCentre);

    // Zooming changes who overlaps whom, so re-group and fold any open group
    // back up; tapping the map itself closes an open group too.
    map.on('zoomend', () => {
      setZoom(map.getZoom());
      setExpandedKey(null);
    });
    map.on('click', () => setExpandedKey(null));

    // MapLibre already watches the container (trackResize) and resizes the
    // canvas when it settles. An extra observer that called map.resize() from
    // inside its own callback fed that watch a fresh layout every frame: the
    // map repainted nonstop, starved React's route transitions (member tabs
    // stopped switching), and could leave a slow WebView's canvas black.
    // One deferred resize is enough for the initial Android WebView layout.
    const raf = requestAnimationFrame(() => map.resize());

    return () => {
      cancelAnimationFrame(raf);
      window.clearInterval(schemeTimer);
      stopSchemeWatch();
      map.remove();
      mapRef.current = null;
      (window as unknown as { mapRef?: MapLibreMap }).mapRef = undefined;
      hasFitMembersRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (!followActive) return;
    const map = mapRef.current;
    if (!map) return;
    // MapLibre fires dragstart for a person's pan, not for a programmatic fix.
    const stopFollowing = () => onFollowingChange?.(false);
    map.on('dragstart', stopFollowing);
    return () => {
      map.off('dragstart', stopFollowing);
    };
  }, [followActive, onFollowingChange]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !followActive || !following || !followPosition) return;
    map.easeTo({
      center: [followPosition.lon, followPosition.lat],
      zoom: 16.5,
      duration: 250,
    });
  }, [followActive, followPosition, following]);

  // Re-style in place. The style keeps the same source and layer ids, so the
  // diff only changes paint values; markers are DOM overlays and stay put.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || appliedSchemeRef.current === scheme) return;
    appliedSchemeRef.current = scheme;
    setMapScheme(map, scheme);
  }, [scheme]);

  // Remember the place choices for the next visit.
  useEffect(() => {
    if (placeButtons) setStoredPlaceKinds(placeKinds);
  }, [placeKinds, placeButtons]);

  // One area price for the map centre while Gas is on and the view is local
  // enough for an area average to mean something. An hour's staleness is fine:
  // AAA publishes these once a day.
  const gasPrices = useQuery({
    queryKey: ['geo', 'fuel-prices', gasCentre],
    queryFn: () => api.getFuelPrices(gasCentre),
    enabled: gasOn && zoom >= GAS_PRICE_MIN_ZOOM && gasCentre.length > 0,
    staleTime: 60 * 60_000,
    retry: false,
  });

  const placesQuery = useQuery({
    queryKey: ['geo', 'places-nearby', placesCentre, effectiveKinds.join(',')],
    queryFn: ({ signal }) => {
      const [lat, lon, radius] = placesCentre.split(',').map(Number);
      return api.getNearbyPlaces({ lat, lon }, effectiveKinds, { radiusM: radius, limit: 60 }, signal);
    },
    enabled: effectiveKinds.length > 0 && zoom >= PLACES_MIN_ZOOM && placesCentre.length > 0,
    staleTime: 10 * 60_000,
    placeholderData: (previous) => previous,
    retry: false,
  });
  const shownPlaces = useMemo(
    () => (effectiveKinds.length > 0 ? (placesQuery.data?.places ?? []).filter((p) => effectiveKinds.includes(p.kind)) : []),
    [effectiveKinds, placesQuery.data],
  );

  // The plain area query never shows diesel: only the places answer knows
  // whether the household has a diesel vehicle. Below street zoom the places
  // answer is for a view the map has left, so only the area query counts.
  const areaRegular = gasPrices.data?.prices?.regular;
  const plainArea = areaRegular != null && gasPrices.data ? { source: gasPrices.data.source, regular: areaRegular } : undefined;
  const areaPrices = zoom < PLACES_MIN_ZOOM ? plainArea : (placesQuery.data?.fuel_prices ?? plainArea);
  const gasChip = gasOn && zoom >= GAS_PRICE_MIN_ZOOM ? fuelPriceText(areaPrices) : null;

  // Places come from the household's own Nominatim (one request per settled
  // view and kinds). Draw them like the routes: again whenever the style
  // settles, since a light/dark swap drops custom layers.
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const redraw = () => {
      try {
        if (effectiveKinds.length > 0) drawNearbyPlaces(map, scheme, shownPlaces);
        else removeNearbyPlaces(map);
      } catch {
        // The style is mid-change; the next styledata draws it.
      }
    };
    redraw();
    map.on('styledata', redraw);
    map.on('load', redraw);
    return () => {
      map.off('styledata', redraw);
      map.off('load', redraw);
    };
  }, [effectiveKinds, shownPlaces, scheme]);

  // The search pin and the station popup both route through this ref, so a new
  // callback identity never forces their map listeners to be re-registered.
  // It is synced above those effects for the hooks lint rule.
  const directionsToRef = useRef(onDirectionsTo);
  useEffect(() => {
    directionsToRef.current = onDirectionsTo;
  }, [onDirectionsTo]);

  const shownPlacesRef = useRef<NearbyPlace[]>(shownPlaces);
  useEffect(() => {
    shownPlacesRef.current = shownPlaces;
  }, [shownPlaces]);

  const hasPlaceKinds = effectiveKinds.length > 0;
  // A place tap opens a small popup with its details and, when the page can
  // route, a Directions button. No price is ever attached to the place.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !hasPlaceKinds) return;
    const onClick = (event: {
      lngLat?: { lat: number; lng: number };
      features?: Array<{ properties?: Record<string, unknown> | null }>;
    }) => {
      const lngLat = event.lngLat;
      if (!lngLat) return;
      const id = event.features?.[0]?.properties?.id;
      const place = shownPlacesRef.current.find((p) => p.id === String(id));
      if (!place) return;
      const body = document.createElement('div');
      body.className = 'space-y-1 text-xs text-slate-600';
      body.dataset.testid = 'place-popup';
      const title = document.createElement('div');
      title.className = 'text-sm font-semibold text-slate-900';
      title.textContent = place.name;
      body.appendChild(title);
      for (const line of placeDetailLines(place).slice(0, -1)) {
        const row = document.createElement('div');
        row.textContent = line;
        body.appendChild(row);
      }
      if (directionsToRef.current) {
        const actions = document.createElement('div');
        actions.className = 'mt-1';
        const go = document.createElement('button');
        go.type = 'button';
        go.textContent = 'Directions';
        go.className = 'min-h-9 rounded-lg border border-sky-500/60 px-2 font-semibold text-sky-700';
        go.addEventListener('click', () => {
          directionsToRef.current?.({
            name: place.name,
            address: place.address ?? '',
            lat: place.lat,
            lon: place.lon,
            kind: place.kind,
            bbox: null,
          });
          placePopupRef.current?.remove();
        });
        actions.appendChild(go);
        body.appendChild(actions);
      }
      placePopupRef.current?.remove();
      placePopupRef.current = new Popup({ closeButton: true, maxWidth: '240px' })
        .setLngLat(lngLat)
        .setDOMContent(body)
        .addTo(map);
    };
    const pointer = () => {
      map.getCanvas().style.cursor = 'pointer';
    };
    const plain = () => {
      map.getCanvas().style.cursor = '';
    };
    for (const layer of PLACES_LAYERS) {
      map.on('click', layer, onClick as never);
      map.on('mouseenter', layer, pointer);
      map.on('mouseleave', layer, plain);
    }
    return () => {
      for (const layer of PLACES_LAYERS) {
        map.off('click', layer, onClick as never);
        map.off('mouseenter', layer, pointer);
        map.off('mouseleave', layer, plain);
      }
      placePopupRef.current?.remove();
      placePopupRef.current = null;
    };
  }, [hasPlaceKinds]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const markers: Marker[] = [];
    const popups: Popup[] = [];

    const addMarker = (
      element: HTMLElement,
      lngLat: [number, number],
      options: { anchor?: 'center' | 'bottom' | 'top-left'; offset?: [number, number] } = {},
    ) => {
      const marker = new Marker({
        element,
        anchor: options.anchor ?? 'center',
        offset: options.offset,
      })
        .setLngLat(lngLat)
        .addTo(map);
      markers.push(marker);
      return marker;
    };

    const bindPopup = (
      element: HTMLElement,
      key: string,
      content: string | HTMLElement,
      lngLat: [number, number],
      offset: [number, number],
    ) => {
      const popup = new Popup({
        offset,
        closeButton: true,
        closeOnClick: true,
        maxWidth: '280px',
      });
      if (typeof content === 'string') popup.setHTML(content);
      else popup.setDOMContent(content);
      popup.on('close', () => {
        if (!redrawingRef.current) openPopupRef.current = null;
      });
      popups.push(popup);
      const open = () => {
        // Only one marker's popup is open at a time.
        popups.forEach((candidate) => {
          if (candidate !== popup) candidate.remove();
        });
        popup.setLngLat(lngLat).addTo(map);
        openPopupRef.current = key;
      };
      const onKey = (event: KeyboardEvent) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          open();
        }
      };
      element.addEventListener('click', (event) => {
        event.stopPropagation();
        open();
      });
      element.addEventListener('keydown', onKey);
      element.tabIndex = 0;
      element.style.cursor = 'pointer';
      if (openPopupRef.current === key) open();
      return popup;
    };

    const bindSelect = (element: HTMLElement, userId: string) => {
      const select = (event: Event) => {
        event.stopPropagation();
        onSelectMember?.(userId);
      };
      const onKey = (event: KeyboardEvent) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          onSelectMember?.(userId);
        }
      };
      element.addEventListener('click', select);
      element.addEventListener('keydown', onKey);
      element.tabIndex = 0;
      element.style.cursor = 'pointer';
    };

    // One object URL per uploaded picture for this render of the markers; the
    // blobs themselves come from the query cache UserAvatar already uses.
    const avatarUrls = new Map<string, string>();
    avatarTargets.forEach((target, index) => {
      const blob = avatarResultsRef.current[index]?.data;
      if (blob) avatarUrls.set(target.key, URL.createObjectURL(blob));
    });

    /** Diameter, in screen pixels, of a circle with a radius in metres. */
    const circleDiameter = (lat: number, radius: number): number => {
      const lng = 0;
      const centre = map.project([lng, lat]);
      const metresPerDegree = 111_320 * Math.max(0.01, Math.cos((lat * Math.PI) / 180));
      const edge = map.project([lng + radius / metresPerDegree, lat]);
      return Math.max(4, 2 * Math.abs(edge.x - centre.x));
    };

    // Places first so member pins always sit on top: a faint outline of the
    // place's area and a round pin at its centre.
    const placeById = new Map(zones.map((place) => [place.id ?? place.name, place]));
    for (const place of zones) {
      const size = circleDiameter(place.lat, place.radius);
      const circle = document.createElement('div');
      circle.style.cssText =
        `width:${size}px;height:${size}px;border-radius:9999px;box-sizing:border-box;` +
        'border:1px dashed #22d3ee;background:rgba(34,211,238,.05);pointer-events:none;';
      addMarker(circle, [place.lon, place.lat], { anchor: 'center' });

      const pin = elementFromHtml(placePinHtml({ name: place.name, kind: placeKind(place) }));
      pin.tabIndex = 0;
      addMarker(pin, [place.lon, place.lat], { anchor: 'center' });

      // A small name label below the pin.
      const tooltip = new Popup({
        offset: [0, PLACE_PIN_SIZE / 2],
        closeButton: false,
        closeOnClick: false,
        closeOnMove: false,
        focusAfterOpen: false,
        maxWidth: 'none',
      }).setHTML(escapeHtml(place.name));
      popups.push(tooltip);
      const show = () => tooltip.setLngLat([place.lon, place.lat]).addTo(map);
      const hide = () => tooltip.remove();
      pin.addEventListener('mouseenter', show);
      pin.addEventListener('focus', show);
      pin.addEventListener('mouseleave', hide);
      pin.addEventListener('blur', hide);
    }

    // Fit first, so the grouping below is worked out at the zoom the family
    // will actually see.
    const points = members.map((m) => [m.lon, m.lat] as [number, number]);
    if (!hasFitMembersRef.current && points.length > 0) {
      hasFitMembersRef.current = true;
      if (points.length === 1) {
        map.jumpTo({ center: points[0], zoom: 15 });
      } else {
        try {
          const centre = points.reduce(
            (acc, point) => [acc[0] + point[0] / points.length, acc[1] + point[1] / points.length],
            [0, 0],
          );
          const spreadMeters =
            points.reduce(
              (total, point) => total + distanceMeters(centre[1], centre[0], point[1], point[0]),
              0,
            ) / points.length;
          if (spreadMeters < 50) {
            map.jumpTo({ center: [centre[0], centre[1]], zoom: 16 });
          } else {
            const lons = points.map((point) => point[0]);
            const lats = points.map((point) => point[1]);
            map.fitBounds(
              [
                [Math.min(...lons), Math.min(...lats)],
                [Math.max(...lons), Math.max(...lats)],
              ],
              { padding: 30, maxZoom: 16 },
            );
          }
        } catch {
          // Never let a bad bounds calculation leave the map blank.
          map.jumpTo({ center: points[0], zoom: 15 });
        }
      }
    } else if (!hasFitMembersRef.current && zones.length > 0) {
      // No one is sharing yet, but we know where home is: start there.
      map.jumpTo({ center: [zones[0].lon, zones[0].lat], zoom: 13 });
    }

    const pinFor = (m: LiveFamilyMember): AvatarMarkerOptions => {
      const person = personByUser.get(m.userId);
      const label = person?.display_name || m.userId;
      const avatar = person?.avatar ?? null;
      const imageUrl = person && avatar?.startsWith('upload:')
        ? avatarUrls.get(`${person.username}:${avatar}`) ?? null
        : null;
      return {
        label,
        avatar: avatar ?? undefined,
        imageUrl: imageUrl ?? undefined,
        ringColor: FRESHNESS_STYLE[m.freshness].color,
        size: m.freshness === 'stale' ? 30 : 34,
        opacity: m.freshness === 'stale' ? 0.7 : 1,
      };
    };
    const popupFor = (m: LiveFamilyMember) => {
      const age = ageLabel(m.ageMs);
      const ageText = m.freshness === 'stale' ? `last seen ${age}` : age;
      return `<strong>${escapeHtml(pinFor(m).label)}</strong><br/>${ageText}` + (m.accuracy ? `<br/>+/-${Math.round(m.accuracy)} m` : '');
    };

    // Everyone at a saved place sits in one pill above that place's pin,
    // whatever their own fixes say (an indoor fix scatters; the place is where
    // they are). The pill lists each of them on tap.
    const atPlace = new Map<string, LiveFamilyMember[]>();
    const elsewhere: LiveFamilyMember[] = [];
    for (const member of members) {
      const key = placeKeys.get(member.userId);
      if (key && placeById.has(key)) atPlace.set(key, [...(atPlace.get(key) ?? []), member]);
      else elsewhere.push(member);
    }
    for (const [key, group] of atPlace) {
      const place = placeById.get(key)!;
      const unique = [...new Map(group.map((m) => [m.userId, m])).values()];
      const peopleAtPlace = unique.map(pinFor);
      const layout = placeGroupLayout(peopleAtPlace.length);
      const names = peopleAtPlace.map((person) => person.label).join(', ');
      const groupElement = elementFromHtml(placeGroupHtml({ people: peopleAtPlace, place: place.name }));
      groupElement.title = `${names} at ${place.name}`;
      addMarker(groupElement, [place.lon, place.lat], {
        anchor: 'bottom',
        // Bottom of the pill sits above the top of the place's pin.
        offset: [0, -(PLACE_PIN_SIZE / 2 + PLACE_GROUP_LIFT_PX)],
      });
      const lngLat: [number, number] = [place.lon, place.lat];
      const popupOffset: [number, number] = [0, -(layout.height + PLACE_PIN_SIZE / 2 + PLACE_GROUP_LIFT_PX)];
      if (onSelectMember) {
        const container = document.createElement('div');
        container.className = 'space-y-1';
        const heading = document.createElement('div');
        heading.className = 'text-sm font-semibold text-slate-900';
        heading.textContent = place.name;
        container.appendChild(heading);
        const list = document.createElement('div');
        list.className = 'space-y-1';
        container.appendChild(list);

        const buttons: Array<{ button: HTMLButtonElement; userId: string }> = [];
        unique.forEach((m, index) => {
          const age = ageLabel(m.ageMs);
          const label = peopleAtPlace[index].label;
          const ageText = m.freshness === 'stale' ? `last seen ${age}` : age;
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'flex min-h-11 w-full items-center rounded px-2 text-left text-xs text-slate-700 hover:bg-slate-100';
          button.setAttribute('aria-label', `Show options for ${label}`);
          const nameEl = document.createElement('strong');
          nameEl.textContent = label;
          button.appendChild(nameEl);
          button.appendChild(document.createTextNode(` | ${ageText}`));
          list.appendChild(button);
          buttons.push({ button, userId: m.userId });
        });

        const popup = new Popup({ offset: popupOffset, closeButton: true, closeOnClick: true, maxWidth: '280px' });
        popup.setDOMContent(container);
        popup.on('close', () => {
          if (!redrawingRef.current) openPopupRef.current = null;
        });
        popups.push(popup);
        const open = () => {
          popups.forEach((candidate) => {
            if (candidate !== popup) candidate.remove();
          });
          popup.setLngLat(lngLat).addTo(map);
          openPopupRef.current = `place:${key}`;
        };
        groupElement.addEventListener('click', (event) => {
          event.stopPropagation();
          open();
        });
        groupElement.addEventListener('keydown', (event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            open();
          }
        });
        groupElement.tabIndex = 0;
        groupElement.style.cursor = 'pointer';

        for (const { button, userId } of buttons) {
          button.addEventListener('click', (event) => {
            event.stopPropagation();
            openPopupRef.current = null;
            popup.remove();
            onSelectMember(userId);
          });
        }
      } else {
        const list = unique
          .map((m, index) => {
            const age = ageLabel(m.ageMs);
            return `<strong>${escapeHtml(peopleAtPlace[index].label)}</strong> | ${m.freshness === 'stale' ? `last seen ${age}` : age}`;
          })
          .join('<br/>');
        bindPopup(
          groupElement,
          `place:${key}`,
          `<strong>${escapeHtml(place.name)}</strong><br/>${list}`,
          lngLat,
          popupOffset,
        );
      }
    }

    // Everyone else: grouped by distance and by whether the pins would overlap
    // on screen at this zoom, so people at the same spot share one pin even
    // when no saved place covers it.
    const clusters = clusterMembers(
      elsewhere,
      zones.length ? NEARBY_CLUSTER_M : NO_PLACE_CLUSTER_M,
      undefined,
      { project: (m) => map.project([m.lon, m.lat]), pixelRadius: OVERLAP_CLUSTER_PX },
    );
    for (const cluster of clusters) {
      const member = cluster.lead;
      const style = FRESHNESS_STYLE[member.freshness];
      const lngLat: [number, number] = [member.lon, member.lat];

      if (member.accuracy && member.accuracy > 0 && member.freshness !== 'stale') {
        const size = circleDiameter(member.lat, member.accuracy);
        const accuracy = document.createElement('div');
        accuracy.style.cssText =
          `width:${size}px;height:${size}px;border-radius:9999px;box-sizing:border-box;pointer-events:none;` +
          `background:${style.color}1f;border:1px solid ${style.color};`;
        addMarker(accuracy, lngLat, { anchor: 'center' });
      }

      const uniqueMembers = [...new Map(cluster.members.map((m) => [m.userId, m])).values()];
      const peopleInCluster = uniqueMembers.map(pinFor);
      const title = peopleInCluster.map((person) => person.label).join(', ');

      if (peopleInCluster.length === 1) {
        const pin = elementFromHtml(avatarMarkerHtml(peopleInCluster[0]));
        addMarker(pin, lngLat, { anchor: 'center' });
        if (onSelectMember) {
          bindSelect(pin, uniqueMembers[0].userId);
        } else {
          bindPopup(
            pin,
            `user:${uniqueMembers[0].userId}`,
            popupFor(uniqueMembers[0]),
            lngLat,
            [0, -(peopleInCluster[0].size ?? 34) / 2],
          );
        }
        continue;
      }

      const key = clusterKey(cluster);
      if (key === expandedKey) {
        // Fan the group out around its spot, each pin tied back to where that
        // person's own fix is, so everyone can be read and tapped on their own.
        const origin = map.project(lngLat);
        spiderOffsets(uniqueMembers.length).forEach((offset, index) => {
          const m = uniqueMembers[index];
          const spot = map.unproject(new Point(origin.x + offset.x, origin.y + offset.y));
          const start = map.project([m.lon, m.lat]);
          const end = map.project([spot.lng, spot.lat]);
          const dx = end.x - start.x;
          const dy = end.y - start.y;
          const length = Math.hypot(dx, dy);
          if (length > 0.5) {
            const holder = document.createElement('div');
            holder.style.cssText = 'position:absolute;left:0;top:0;width:0;height:0;pointer-events:none;';
            const bar = document.createElement('div');
            bar.style.cssText =
              `position:absolute;left:0;top:0;width:${length}px;height:1.5px;` +
              `background:${FRESHNESS_STYLE[m.freshness].color};opacity:.8;` +
              `transform-origin:0 50%;transform:rotate(${Math.atan2(dy, dx)}rad);`;
            holder.appendChild(bar);
            addMarker(holder, [m.lon, m.lat], { anchor: 'top-left' });
          }
          const pin = elementFromHtml(avatarMarkerHtml(peopleInCluster[index]));
          addMarker(pin, [spot.lng, spot.lat], { anchor: 'center' });
          if (onSelectMember) {
            bindSelect(pin, m.userId);
          } else {
            bindPopup(
              pin,
              `user:${m.userId}`,
              popupFor(m),
              [spot.lng, spot.lat],
              [0, -(peopleInCluster[index].size ?? 34) / 2],
            );
          }
        });
        continue;
      }

      // One stacked pin with a count; tapping it fans the group out.
      const clusterElement = elementFromHtml(avatarClusterMarkerHtml({ people: peopleInCluster }));
      clusterElement.title = `${title} - tap to see each person`;
      clusterElement.addEventListener('click', (event) => {
        event.stopPropagation();
        setExpandedKey(key);
      });
      clusterElement.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          setExpandedKey(key);
        }
      });
      clusterElement.tabIndex = 0;
      clusterElement.style.cursor = 'pointer';
      addMarker(clusterElement, lngLat, { anchor: 'center' });
    }

    return () => {
      redrawingRef.current = true;
      markers.forEach((marker) => marker.remove());
      popups.forEach((popup) => popup.remove());
      redrawingRef.current = false;
      avatarUrls.forEach((url) => URL.revokeObjectURL(url));
    };
  }, [members, zones, personByUser, avatarTargets, avatarDataKey, placeKeys, zoom, expandedKey, onSelectMember]);

  // "Show on map" from a family card. Fly only when the person or their spot
  // changes: a poll that brings the same fix must not move the camera again.
  const lastFocusRef = useRef<string | null>(null);
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !focusUserId) return;
    const target = members.find(
      (m) => m.userId.toLowerCase() === focusUserId.toLowerCase(),
    );
    if (!target) return;
    const focusKey = `${target.userId}|${target.lon}|${target.lat}`;
    if (lastFocusRef.current === focusKey) return;
    lastFocusRef.current = focusKey;
    map.flyTo({ center: [target.lon, target.lat], zoom: 16, duration: 800 });
  }, [focusUserId, members]);

  // The search box: results near what the map shows, and one pin for the pick.
  const getSearchNear = useCallback(() => {
    const map = mapRef.current;
    if (!map || map.getZoom() < SEARCH_BIAS_MIN_ZOOM) return null;
    const c = map.getCenter();
    return { lat: c.lat, lon: c.lng };
  }, []);
  const searchMarkerRef = useRef<Marker | null>(null);
  const saveSearchRef = useRef(onSaveSearchResult);
  useEffect(() => {
    saveSearchRef.current = onSaveSearchResult;
  }, [onSaveSearchResult]);
  useEffect(() => () => {
    searchMarkerRef.current?.remove();
  }, []);
  const showSearchPick = useCallback((pick: PlaceSearchPick) => {
    const map = mapRef.current;
    if (!map) return;
    searchMarkerRef.current?.remove();
    const body = document.createElement('div');
    // Popups are white in both map styles: the text sets its own dark colours.
    body.className = 'space-y-1 text-xs text-slate-600';
    body.dataset.testid = 'search-pin-popup';
    const title = document.createElement('div');
    title.className = 'text-sm font-semibold text-slate-900';
    title.textContent = pick.name;
    body.appendChild(title);
    if (pick.address) {
      const address = document.createElement('div');
      address.textContent = pick.address;
      body.appendChild(address);
    }
    const actions = document.createElement('div');
    actions.className = 'mt-1 flex flex-wrap gap-1.5';
    if (directionsToRef.current) {
      const go = document.createElement('button');
      go.type = 'button';
      go.textContent = 'Directions';
      go.className = 'min-h-9 rounded-lg border border-sky-500/60 px-2 font-semibold text-sky-700';
      go.addEventListener('click', () => {
        directionsToRef.current?.(pick);
        searchMarkerRef.current?.getPopup()?.remove();
      });
      actions.appendChild(go);
    }
    if (!pick.local && saveSearchRef.current) {
      const save = document.createElement('button');
      save.type = 'button';
      save.textContent = 'Save as place';
      save.className = 'min-h-9 rounded-lg border border-purple-400/50 px-2 text-purple-700';
      save.addEventListener('click', () => {
        saveSearchRef.current?.(pick);
        searchMarkerRef.current?.getPopup()?.remove();
      });
      actions.appendChild(save);
    }
    if (actions.childElementCount) body.appendChild(actions);
    const marker = new Marker({ color: '#a855f7' })
      .setLngLat([pick.lon, pick.lat])
      // Below the pin, so it never opens over the search box at the top.
      .setPopup(new Popup({ anchor: 'top', offset: 8, closeButton: true, maxWidth: '260px' }).setDOMContent(body))
      .addTo(map);
    marker.getElement().dataset.testid = 'search-pin';
    searchMarkerRef.current = marker;
    // The pin sits above the centre, leaving room for its popup below it.
    const lift: [number, number] = [0, -Math.round(map.getContainer().clientHeight / 6)];
    if (pick.bbox) {
      const [west, south, east, north] = pick.bbox;
      map.fitBounds([[west, south], [east, north]], { padding: 40, maxZoom: 15, duration: 800, offset: lift });
    } else {
      map.flyTo({ center: [pick.lon, pick.lat], zoom: 16, duration: 800, offset: lift });
    }
    marker.togglePopup();
  }, []);
  // Directions: the line on the map. A style change (light/dark) drops custom
  // layers, so they are drawn again whenever the style settles.
  const shownRoutes = routes ?? NO_ROUTES;
  const routesRef = useRef({ routes: shownRoutes, selected: selectedRoute });
  const selectRouteRef = useRef(onSelectRoute);
  useEffect(() => {
    selectRouteRef.current = onSelectRoute;
  }, [onSelectRoute]);
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    routesRef.current = { routes: shownRoutes, selected: selectedRoute };
    const redraw = () => {
      const { routes: current, selected } = routesRef.current;
      try {
        drawRoutes(map, current, selected);
      } catch {
        // The style is mid-change; the next styledata draws it.
      }
    };
    redraw();
    map.on('styledata', redraw);
    map.on('load', redraw);
    return () => {
      map.off('styledata', redraw);
      map.off('load', redraw);
    };
  }, [shownRoutes, selectedRoute]);
  // A duration chip on each route at its midpoint, so an alternative can be
  // judged on the map without opening the sheet. HTML markers rather than a
  // symbol layer: they must read even while (or without) the glyph server.
  const labelMarkersRef = useRef<Marker[]>([]);
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const markers = (routeDurationLabels ? shownRoutes : NO_ROUTES).map((route, index) => {
      const at = routeMidpoint(route);
      const element = document.createElement('div');
      element.dataset.testid = 'route-duration-label';
      element.textContent = formatRouteDuration(route.duration_s);
      element.className = `pointer-events-none whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold shadow ${
        index === selectedRoute ? 'bg-sky-400 text-slate-950' : 'bg-slate-900/90 text-slate-300'
      }`;
      const marker = new Marker({ element, anchor: 'center' });
      if (at) marker.setLngLat(at).addTo(map);
      return marker;
    });
    labelMarkersRef.current = markers;
    return () => {
      markers.forEach((marker) => marker.remove());
      labelMarkersRef.current = [];
    };
  }, [shownRoutes, selectedRoute, routeDurationLabels]);
  // Meet-in-the-middle pins: numbered like the sheet's rows, so tapping a pin
  // picks the row and vice versa. Same marker pattern as the duration chips.
  const meetupMarkersRef = useRef<Marker[]>([]);
  const meetupSelectRef = useRef(onSelectMeetup);
  useEffect(() => {
    meetupSelectRef.current = onSelectMeetup;
  }, [onSelectMeetup]);
  const meetupPlacesKey = (meetupPlaces ?? []).map((p) => `${p.name}:${p.lat},${p.lon}`).join('|');
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    meetupMarkersRef.current.forEach((marker) => marker.remove());
    meetupMarkersRef.current = [];
    const places = meetupPlaces ?? [];
    if (places.length === 0) return;
    const markers = places.map((place, index) => {
      const element = document.createElement('button');
      element.type = 'button';
      element.dataset.testid = 'meetup-pin';
      element.setAttribute('aria-pressed', index === selectedMeetup ? 'true' : 'false');
      element.setAttribute('aria-label', `Meet at ${place.name}`);
      element.textContent = String(index + 1);
      element.className = index === selectedMeetup
        ? 'flex h-7 w-7 cursor-pointer items-center justify-center rounded-full bg-sky-400 text-[13px] font-bold text-slate-950 shadow ring-2 ring-white/70'
        : 'flex h-7 w-7 cursor-pointer items-center justify-center rounded-full bg-slate-900/90 text-[13px] font-bold text-white shadow ring-1 ring-white/40';
      // Results are saved places, so each pin would land on that place's own
      // icon, and avatars of anyone there sit above it: badge its right side,
      // above the other markers.
      element.style.zIndex = index === selectedMeetup ? '4' : '3';
      element.addEventListener('click', () => meetupSelectRef.current?.(index));
      const marker = new Marker({ element, anchor: 'left', offset: [14, 0] });
      marker.setLngLat([place.lon, place.lat]).addTo(map);
      return marker;
    });
    meetupMarkersRef.current = markers;
    return () => {
      markers.forEach((marker) => marker.remove());
      if (meetupMarkersRef.current === markers) meetupMarkersRef.current = [];
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [meetupPlacesKey, selectedMeetup]);
  // Frame the meetup pins once per result set; a later press of a row must not refit.
  const meetupFitRef = useRef<string | null>(null);
  useEffect(() => {
    const map = mapRef.current;
    const places = meetupPlaces ?? [];
    if (!map || places.length === 0) {
      if (places.length === 0) meetupFitRef.current = null;
      return;
    }
    if (meetupFitRef.current === meetupPlacesKey) return;
    meetupFitRef.current = meetupPlacesKey;
    const west = Math.min(...places.map((p) => p.lon));
    const south = Math.min(...places.map((p) => p.lat));
    const east = Math.max(...places.map((p) => p.lon));
    const north = Math.max(...places.map((p) => p.lat));
    // Keep the pins in the part of the map the sheet and the legend above it
    // do not cover.
    const mapHeight = map.getContainer().clientHeight;
    const bottom = 100 + Math.max(0, Math.min(bottomInsetRef.current, mapHeight * 0.67 - 96));
    map.fitBounds([[west, south], [east, north]], {
      // Top clears the search bar and any avatar standing on a place; right
      // leaves room for the badge.
      padding: { top: 130, left: 48, right: 80, bottom },
      maxZoom: 14,
      duration: 800,
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [meetupPlacesKey]);
  // Frame a new route once; picking an alternative or a new poll leaves the view alone.
  const framedRouteRef = useRef<string | null>(null);
  useEffect(() => {
    const map = mapRef.current;
    const first = shownRoutes[0];
    const bounds = routeBounds(first);
    if (!map || !first || !bounds) {
      if (!first) framedRouteRef.current = null;
      return;
    }
    // The destination only: as you move the start changes, and the view must not jump.
    const key = `${first.geometry[first.geometry.length - 1]}`;
    if (framedRouteRef.current === key) return;
    framedRouteRef.current = key;
    const all = shownRoutes.map(routeBounds).filter((b): b is NonNullable<typeof b> => b !== null);
    const west = Math.min(...all.map((b) => b[0][0]));
    const south = Math.min(...all.map((b) => b[0][1]));
    const east = Math.max(...all.map((b) => b[1][0]));
    const north = Math.max(...all.map((b) => b[1][1]));
    // Frame the route in the part of the map a sheet does not cover. Keep at
    // least a third of the map for it, so a tall sheet cannot squeeze it out.
    const mapHeight = map.getContainer().clientHeight;
    const bottom = 48 + Math.max(0, Math.min(bottomInsetRef.current, mapHeight * 0.67 - 96));
    map.fitBounds([[west, south], [east, north]], {
      padding: { top: 48, left: 48, right: 48, bottom },
      maxZoom: 16,
      duration: 800,
    });
  }, [shownRoutes]);
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const onAltClick = (event: { features?: Array<{ properties?: Record<string, unknown> }> }) => {
      const index = Number(event.features?.[0]?.properties?.index);
      if (Number.isInteger(index)) selectRouteRef.current?.(index);
    };
    const pointer = () => {
      map.getCanvas().style.cursor = 'pointer';
    };
    const plain = () => {
      map.getCanvas().style.cursor = '';
    };
    map.on('click', ROUTE_LAYERS[0], onAltClick);
    map.on('mouseenter', ROUTE_LAYERS[0], pointer);
    map.on('mouseleave', ROUTE_LAYERS[0], plain);
    return () => {
      map.off('click', ROUTE_LAYERS[0], onAltClick);
      map.off('mouseenter', ROUTE_LAYERS[0], pointer);
      map.off('mouseleave', ROUTE_LAYERS[0], plain);
    };
  }, []);

  const searchPlaces = useMemo(
    () => zones.map((z) => ({ id: z.id, name: z.name, lat: z.lat, lon: z.lon })),
    [zones],
  );

  const freshCount = members.filter((m) => m.freshness !== 'stale').length;
  const staleCount = members.length - freshCount;
  // Deliberately does not claim *why* a member is stale. A stale position
  // means one of two very different things -- they turned sharing off, or their
  // app simply stopped reporting (phone off, app killed, no network) -- and a
  // timestamp cannot tell us which. This map reports on other people's devices,
  // so it has no way to know, and asserting "sharing is off" is a guess that
  // was demonstrably wrong: sharing can be on and the app still silent. Say
  // what we observe and let the per-pin "last seen N hrs ago" carry the rest.
  const countText = locationsError
    ? 'Could not read the location feed'
    : members.length === 0
      ? 'No one is sharing location right now'
      : freshCount === 0
        ? `${staleCount} last seen`
        : staleCount > 0
          ? `${freshCount} sharing location | ${staleCount} last seen`
          : `${freshCount} sharing location`;

  const fill = height === 'fill';
  const mapHeight = height === 'fill' ? '100%' : height;

  return (
    <div className={`relative ${fill ? 'h-full' : ''} ${className}`} data-testid="live-family-map">
      {/* The map and its overlays share one box, so the chip sits on the map. */}
      <div className={fill ? 'relative h-full' : 'relative'}>
        <div
          ref={containerRef}
          style={{ height: mapHeight, width: '100%' }}
          className={`relative z-0 ${fill ? '' : 'rounded-xl'} ${followActive ? '[&_.maplibregl-ctrl-top-left]:hidden' : ''}`}
          data-map-scheme={scheme}
        />
        {searchable && !followActive && (
          // Right of the zoom buttons (top-left; 44px wide on touch, plus
          // their 10px offset and ring, so left-16 clears them) so neither
          // covers the other. Above the place kind row (z-20), so the search
          // results that drop over it stay tappable.
          <div className="absolute left-16 right-2 top-2 z-20 sm:left-auto sm:w-80">
            <PlaceSearch onPick={showSearchPick} localPlaces={searchPlaces} getNear={getSearchNear} />
          </div>
        )}
        {/* Navigation keeps the map bare: the turn banner and trip panel own it. */}
        {!followActive && placeButtons && (
        <div
          role="group"
          aria-label="Show places"
          data-testid="place-kinds"
          className={`absolute right-2 z-10 flex flex-row gap-1 ${searchable ? 'top-14 left-16 justify-end sm:left-auto' : 'top-2'}`}
        >
          {PLACE_KINDS.map(({ kind, label, color }) => {
            const on = placeKinds.includes(kind);
            const Icon = kind === 'food' ? Utensils : kind === 'park' ? Trees : kind === 'fuel' ? Fuel : ShoppingBag;
            return (
              <button
                key={kind}
                type="button"
                onClick={() => setPlaceKinds((k) => toggleKind(k, kind))}
                aria-label={label}
                aria-pressed={on}
                data-testid={`place-kind-${kind}`}
                title={`Show ${label.toLowerCase()} nearby`}
                className={`flex min-h-11 min-w-11 items-center justify-center gap-1 rounded-xl border px-2 sm:px-3 text-xs font-semibold shadow ${
                  on ? 'text-slate-900 border-white/40' : 'glass-panel border-white/10 text-slate-200'
                }`}
                style={on ? { backgroundColor: color } : undefined}
              >
                <Icon size={14} aria-hidden="true" /> <span className="hidden sm:inline">{label}</span>
              </button>
            );
          })}
        </div>
        )}
        {gasChip && !followActive && (
          <div
            data-testid="gas-price-chip"
            className="wander-map-gas-chip absolute bottom-12 left-2 z-10 max-w-[calc(100%-1rem)] rounded-full bg-slate-900/90 px-3 py-1 text-[11px] font-medium text-slate-100 shadow"
          >
            {gasChip}
          </div>
        )}
      </div>
      {!followActive && (
      <div
        className={
          fill
            // On a full-screen map the legend rides on the map; it keeps clear
            // of the credit button in the bottom-right corner.
            ? 'wander-map-legend pointer-events-none absolute bottom-2 left-2 right-14 z-10 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg bg-slate-900/80 px-2 py-1 text-[10px] text-slate-200'
            : 'mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-400'
        }
      >
        <span className="flex items-center gap-1">
          <span className="inline-block h-2 w-2 rounded-full bg-green-500" /> live (2 min)
        </span>
        <span className="flex items-center gap-1">
          <span className="inline-block h-2 w-2 rounded-full bg-amber-500" /> recent (15 min)
        </span>
        <span className="flex items-center gap-1">
          <span className="inline-block h-2 w-2 rounded-full bg-slate-500" /> last seen (24 h)
        </span>
        <span data-testid="live-map-count">{countText}</span>
      </div>
      )}
    </div>
  );
}
