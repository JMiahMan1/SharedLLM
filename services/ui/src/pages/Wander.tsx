import { useState, useCallback, useEffect, useMemo, useRef } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { useHaptics } from '../hooks/useHaptics';
import { PHONE_QUERY, useMediaQuery } from '../hooks/useMediaQuery';
import { api } from '../services/api';
import type { Trip, TripLocation, TripUpdatePayload, TripLocationsResponse, TripLocationSuggestion, RoutePoint, TripsResponse, DirectionsRoute, MeetupPlace } from '../types/api';
import Modal from '../components/ui/Modal';
import { SnapSheet } from '../components/ui/BottomSheet';
import { snapSheetHeightPx, type SheetSnap } from '../lib/sheetSnap';
import LiveFamilyMap from '../components/geo/LiveFamilyMap';
import type { PlaceSearchPick } from '../components/geo/PlaceSearch';
import DirectionsPanel from '../components/geo/DirectionsPanel';
import NavigationView from '../components/geo/NavigationView';
import PersonCard from '../components/geo/PersonCard';
import MeetupPanel from '../components/geo/MeetupPanel';
import { useDirections, type RouteEnd, type TravelMode } from '../hooks/useDirections';
import { useNavPosition } from '../hooks/useNavPosition';
import { useMyPosition } from '../hooks/useMyPosition';
import { useIntegrations } from '../hooks/useIntegrations';
import SafetyButtons from '../components/family/SafetyButtons';
import MemberDirections from '../components/wander/MemberDirections';
import MemberHeading from '../components/wander/MemberHeading';
import UserAvatar from '../components/UserAvatar';
import { findFamilyMember, useFamilyDirectory, type FamilyMember } from '../components/chat/familyDirectory';
import TripLocationsMap from '../components/geo/TripLocationsMap';
import RoutePreview from '../components/geo/RoutePreview';
import SensorStatusBanner from '../components/location/SensorStatusBanner';
import { ACTIVITY_ICONS, ACTIVITY_LABELS, formatDuration, formatTimeRange } from '../lib/workoutMeta';
import {
  displayName,
  filterTrips,
  formatCostSummary,
  fromDateParam,
  isCurrentPeriod,
  RECENT_TRIP_COUNT,
  roundForDisplay,
  shiftPeriod,
  sortTripsNewestFirst,
  toDateParam,
  tripsForPeriod,
  formatDistanceMeters,
  formatFuelSummary,
  formatTripLocation,
  isTripOwner,
  relativeTime,
  tripStats,
  type TripFilter,
  type TripPeriod,
} from '../lib/wanderTrips';
import {
  geoPeopleQueryKey,
  geoZonesQueryKey,
  zonePlaces,
  houseConfigQueryOptions,
  tripsQueryKey,
  tripsQueryOptions,
  vehiclesQueryKey,
  userLocationsQuery,
  routeQueryKey,
} from '../lib/wanderQueries';
import { buildFamilyCards, groupByPlace, motionLabel, roomLabel, type FamilyMemberStatus, type MemberGroup, type Place } from '../lib/familyCards';
import PlacesPanel from '../components/wander/PlacesPanel';
import VehicleBluetoothPanel from '../components/wander/VehicleBluetoothPanel';
import { bandLabel, nearOf, togetherLine } from '../lib/proximity';
import { vehicleSourceLabel } from '../lib/vehicleBluetooth';
import toast from 'react-hot-toast';
import { errorText } from '../lib/errorText';
import {
  Users,
  Car,
  Fuel,
  Clock,
  RefreshCw,
  Edit2,
  Gauge,
  Battery,
  BatteryCharging,
  DollarSign,
  Calendar as CalendarIcon,
  MapPin,
  Route,
  CheckCircle2,
  Compass,
  Share2,
  Lock,
  Zap,
  Activity,
  MapPinned,
  Loader2,
  CalendarDays,
  ChevronLeft,
  ChevronRight,
  ChevronDown,
  Layers,
  Radio,
} from 'lucide-react';

interface VehicleOption {
  id: string;
  name: string;
  mpg: number;
  cost_per_gallon: number;
  fuel_type: string;
}

const tripRoutePoints = (tripId: string) => api.getTripRoute(tripId).then((r) => r.points);

const Wander = () => {
  const { user } = useAuth();
  const { trigger } = useHaptics();
  const queryClient = useQueryClient();
  const navigate = useNavigate();

  const currentUsername = (user?.username || '').toLowerCase();

  const [chosenMember, setFocusMember] = useState<string | null>(null);
  // A card opened from a ?person= notice, then closed with its own button,
  // must not spring back from the URL on the next render: this remembers the
  // dismissal until a different person is linked.
  const [dismissedPerson, setDismissedPerson] = useState<string | null>(null);
  // Directions drawn on the map: where to, by car or on foot, which route.
  const [directionsTo, setDirectionsTo] = useState<RouteEnd | null>(null);
  // Meet-in-the-middle: which sheet branch is up, where it returns to, and
  // the result places so the map can draw pins and highlight the pick.
  const [meetup, setMeetup] = useState<{ returnTo: 'person' | 'family'; focus?: string } | null>(null);
  const [meetupPlaces, setMeetupPlaces] = useState<MeetupPlace[] | null>(null);
  const [selectedMeetup, setSelectedMeetup] = useState<number | null>(null);
  const [travelMode, setTravelMode] = useState<TravelMode>('driving');
  const [chosenRoute, setChosenRoute] = useState(0);
  const [navigation, setNavigation] = useState<{ route: DirectionsRoute; destination: RouteEnd; mode: TravelMode } | null>(null);
  const [mapFollowing, setMapFollowing] = useState(true);
  const mapSectionRef = useRef<HTMLDivElement | null>(null);
  // Phones get a full-screen map with the rest in a bottom sheet; wider
  // screens keep the scrolling page. One layout at a time, never both.
  const phone = useMediaQuery(PHONE_QUERY);
  const [sheetSnap, setSheetSnap] = useState<SheetSnap>('peek');
  const mapHostRef = useRef<HTMLDivElement | null>(null);
  const [mapTop, setMapTop] = useState(0);
  const { position: myPosition, locating } = useMyPosition(currentUsername, directionsTo !== null);
  const { position: navPosition, error: navError } = useNavPosition(phone && navigation !== null);
  const routeStart = useMemo<RouteEnd | null>(
    () => (myPosition ? { name: 'You', lat: myPosition.lat, lon: myPosition.lon } : null),
    [myPosition],
  );
  const directions = useDirections(routeStart, directionsTo, travelMode);
  const openDirections = useCallback((to: RouteEnd) => {
    setNavigation(null);
    setDirectionsTo(to);
    setChosenRoute(0);
    // On a phone the route lives in the sheet, opened halfway so the map and
    // the directions can be read together. Desktop has no sheet to raise.
    if (phone) setSheetSnap('half');
    mapSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, [phone]);
  const directionsToPick = useCallback(
    (pick: PlaceSearchPick) => openDirections({ name: pick.name, lat: pick.lat, lon: pick.lon }),
    [openDirections],
  );
  const openMeetup = useCallback((returnTo: 'person' | 'family', focus?: string) => {
    setMeetup({ returnTo, focus });
    setMeetupPlaces(null);
    setSelectedMeetup(null);
    if (phone) setSheetSnap('half');
  }, [phone]);
  const closeMeetup = useCallback(() => {
    setMeetup(null);
    setMeetupPlaces(null);
    setSelectedMeetup(null);
  }, []);
  const startNavigation = useCallback((route: DirectionsRoute) => {
    if (!phone || !directionsTo) return;
    setNavigation({ route, destination: directionsTo, mode: travelMode });
    setMapFollowing(true);
  }, [directionsTo, phone, travelMode]);
  const changeNavigationRoute = useCallback((route: DirectionsRoute) => {
    setNavigation((current) => current ? { ...current, route } : current);
  }, []);
  const navFollowPosition = useMemo(
    () => (navPosition ? { lat: navPosition.lat, lon: navPosition.lon, at: navPosition.at } : null),
    [navPosition],
  );
  const endNavigation = useCallback(() => {
    setNavigation(null);
    setMapFollowing(true);
  }, []);
  // "Merge nearby" collapses people who are in the same place into one card.
  const [mergeNearby, setMergeNearby] = useState(false);
  const [expandedGroups, setExpandedGroups] = useState<string[]>([]);
  const [filterTab, setFilterTab] = useState<TripFilter>('all');
  // The all-trips view lives in the URL, so Android's back button closes it
  // like a native screen instead of leaving Wander.
  const [searchParams, setSearchParams] = useSearchParams();
  const showAllTrips = searchParams.get('trips') === 'all';
  const tripPeriod: TripPeriod = (['day', 'week', 'month', 'year'] as const).find((p) => p === searchParams.get('by')) ?? 'week';
  // Which day/week/month/year is on screen, as any date inside it.
  const periodAt = useMemo(() => fromDateParam(searchParams.get('at')), [searchParams]);
  const openAllTrips = () => {
    trigger('light');
    // The full trip history needs the room, so on a phone it opens all the way.
    if (phone) setSheetSnap('full');
    setSearchParams({ trips: 'all', by: tripPeriod });
  };
  const stepPeriod = (delta: number) => {
    trigger('light');
    setSearchParams({ trips: 'all', by: tripPeriod, at: toDateParam(shiftPeriod(tripPeriod, periodAt, delta)) }, { replace: true });
  };
  const closeAllTrips = () => {
    trigger('light');
    if (window.history.length > 1) navigate(-1);
    else setSearchParams({});
  };
  // Open at the top of the list: the phone shell scrolls an inner <main>, so
  // window.scrollTo does nothing there; scrolling the header into view works
  // whichever element scrolls.
  const tripsHeaderRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (showAllTrips) tripsHeaderRef.current?.scrollIntoView({ block: 'start' });
  }, [showAllTrips]);

  // The phone map fills the gap between the app bar and the bottom bar. Its top
  // is measured, not assumed: banners above can change the bar's height.
  useEffect(() => {
    if (!phone) return;
    const main = mapHostRef.current?.closest('main');
    if (!main) return;
    const update = () => setMapTop(Math.max(0, main.getBoundingClientRect().top));
    update();
    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(update) : null;
    observer?.observe(main);
    window.addEventListener('resize', update);
    return () => {
      observer?.disconnect();
      window.removeEventListener('resize', update);
    };
  }, [phone]);

  // Android sends Back to history.back() (main.tsx), and the browser does the
  // same, so a guard entry on the history stack is enough: it closes the
  // directions, then the person card, then collapses the sheet, before a Back
  // can leave Wander.
  const backGuardRef = useRef(0);
  const removingBackGuardRef = useRef(false);
  const backStateRef = useRef({ navigation: false, directions: false, meetup: false, member: false, snap: 'peek' as SheetSnap });
  // The popstate handler is registered once, so it closes the person card
  // through a ref that always holds the current callback.
  const closeMemberRef = useRef<() => void>(() => {});
  useEffect(() => {
    if (!phone) return;
    const onPopState = () => {
      if (removingBackGuardRef.current) {
        removingBackGuardRef.current = false;
        backGuardRef.current = 0;
        return;
      }
      if (backGuardRef.current === 0) return;
      backGuardRef.current = 0;
      const state = backStateRef.current;
      if (state.navigation) {
        setNavigation(null);
        setMapFollowing(true);
        // Ending navigation returns to the directions sheet, so keep a guard so
        // the next Back closes directions instead of leaving Wander.
        if (state.directions) {
          backGuardRef.current = Date.now();
          window.history.pushState({ ...window.history.state, wanderSheetGuard: backGuardRef.current }, '');
        }
        return;
      }
      if (state.directions) {
        setNavigation(null);
        setDirectionsTo(null);
        // That Back closed the directions and consumed the guard entry. If the
        // sheet is still raised, put a guard back so the next Back collapses it
        // instead of leaving Wander.
        if (state.snap !== 'peek') {
          backGuardRef.current = Date.now();
          window.history.pushState({ ...window.history.state, wanderSheetGuard: backGuardRef.current }, '');
        }
        return;
      }
      if (state.meetup) {
        setMeetup(null);
        setMeetupPlaces(null);
        setSelectedMeetup(null);
        // Meetup closed; the sheet may still be raised, so keep a guard for
        // the next Back (to collapse it to peek or fall through to the card).
        if (state.snap !== 'peek') {
          backGuardRef.current = Date.now();
          window.history.pushState({ ...window.history.state, wanderSheetGuard: backGuardRef.current }, '');
        }
        return;
      }
      if (state.member) {
        closeMemberRef.current();
        // The card is gone but the sheet may still be raised: keep a guard for
        // the next Back to collapse it with.
        if (state.snap !== 'peek') {
          backGuardRef.current = Date.now();
          window.history.pushState({ ...window.history.state, wanderSheetGuard: backGuardRef.current }, '');
        }
        return;
      }
      if (state.snap !== 'peek') {
        setSheetSnap('peek');
        return;
      }
      // It was closed by tapping while the entry was still on the stack: let
      // this Back through instead of swallowing it.
      window.history.back();
    };
    window.addEventListener('popstate', onPopState);
    return () => window.removeEventListener('popstate', onPopState);
  }, [phone]);

  // Leaving All Trips returns the sheet to its glance height.
  const wasAllTripsRef = useRef(showAllTrips);
  useEffect(() => {
    if (phone && wasAllTripsRef.current && !showAllTrips) setSheetSnap('peek');
    wasAllTripsRef.current = showAllTrips;
  }, [phone, showAllTrips]);

  // Trip locations modal (clickable start/destination)
  const [tripLocations, setTripLocations] = useState<TripLocationsResponse | null>(null);
  const [tripLocationsPath, setTripLocationsPath] = useState<RoutePoint[]>([]);
  const [tripLocationsTitle, setTripLocationsTitle] = useState('');
  // Edit Trip Modal state
  const [editingTrip, setEditingTrip] = useState<Trip | null>(null);
  const [selectedVehicleId, setSelectedVehicleId] = useState<string>('');
  const [editVehicleName, setEditVehicleName] = useState<string>('');
  const [editFuelType, setEditFuelType] = useState<string>('gasoline');
  const [editMpg, setEditMpg] = useState<number | string>(25.0);
  const [editCostPerGallon, setEditCostPerGallon] = useState<number | string>(3.65);
  const [editActivityType, setEditActivityType] = useState<string>('driving');
  const [editNotes, setEditNotes] = useState<string>('');
  const [isSavingTrip, setIsSavingTrip] = useState(false);
  // Editable place names + nearby-place picker
  const [editStartName, setEditStartName] = useState<string>('');
  const [editEndName, setEditEndName] = useState<string>('');
  const [editStartAddress, setEditStartAddress] = useState<string>('');
  const [editEndAddress, setEditEndAddress] = useState<string>('');
  const [suggestTarget, setSuggestTarget] = useState<'start' | 'end' | null>(null);
  const [suggestLoading, setSuggestLoading] = useState(false);
  const [suggestions, setSuggestions] = useState<TripLocationSuggestion[]>([]);

  // Share Trip Modal state
  const [sharingTrip, setSharingTrip] = useState<Trip | null>(null);
  const [shareSelection, setShareSelection] = useState<string[]>([]);
  const [isSavingShare, setIsSavingShare] = useState(false);

  // One query per source instead of a 15s hand-rolled interval. Trips now come
  // back scoped to the caller (geo applies per-user opt-in consent), so the
  // page and the LiveFamilyMap read the same numbers from one cache.
  // Keys come from lib/wanderQueries so this page and the dashboard's Family
  // Presence card share one cache entry instead of drifting apart.
  const tripsQuery = useQuery({
    queryKey: tripsQueryKey(),
    queryFn: () => api.getTrips(),
    ...tripsQueryOptions,
  });
  const vehiclesQuery = useQuery({
    queryKey: vehiclesQueryKey(),
    queryFn: () => api.getVehicles(),
    ...houseConfigQueryOptions,
  });
  const peopleQuery = useQuery({
    queryKey: geoPeopleQueryKey(),
    queryFn: () => api.getGeoPeople(),
    ...houseConfigQueryOptions,
    // Live positions, not house config: refresh like the map does.
    staleTime: 15_000,
    refetchInterval: 30_000,
  });
  const locationsQuery = useQuery(userLocationsQuery);
  const zonesQuery = useQuery({
    queryKey: geoZonesQueryKey(),
    queryFn: () => api.getGeoZones(),
    ...houseConfigQueryOptions,
  });
  const peopleDirectory = useFamilyDirectory();
  // Family phones near mine lately (Bluetooth LE), within the family's location sharing.
  const nearQuery = useQuery({
    queryKey: ['geo-proximity-near'],
    queryFn: () => api.getProximityNear(),
    staleTime: 30_000,
    refetchInterval: 60_000,
    retry: false,
  });

  const trips = useMemo(() => tripsQuery.data?.trips ?? [], [tripsQuery.data]);
  const vehicles = useMemo(
    () => (vehiclesQuery.data?.vehicles ?? []) as VehicleOption[],
    [vehiclesQuery.data],
  );
  const isLoading = tripsQuery.isLoading;
  // Only a background refetch advertises itself; the old code set the spinner
  // inside the polling path, so Refresh appeared to spin every 15 seconds.
  const isRefreshing = tripsQuery.isFetching && !tripsQuery.isLoading;

  /** HA zones become "Places" on the live map (Life360-style geofences). */
  const places = useMemo(() => zonePlaces(zonesQuery.data), [zonesQuery.data]);
  /** A search result someone chose to save: opens a new place in Places. */
  const integrations = useIntegrations();
  const [placePrefill, setPlacePrefill] = useState<{ name: string; lat: number; lon: number } | null>(null);
  const savePickAsPlace = useCallback(
    (pick: PlaceSearchPick) => setPlacePrefill({ name: pick.name, lat: pick.lat, lon: pick.lon }),
    [],
  );

  /** The freshest position per person: the Jarvis app's fix, else HA's person. */
  const familyMembers = useMemo(() => {
    const geoJson = peopleQuery.data as { features?: Array<{ properties?: Record<string, unknown> }> } | undefined;
    const placeList: Place[] = places.map((p) => ({ name: p.name, lat: p.lat, lon: p.lon, radius: p.radius }));
    return buildFamilyCards(
      geoJson?.features ?? [],
      locationsQuery.data ?? {},
      placeList,
      locationsQuery.dataUpdatedAt || peopleQuery.dataUpdatedAt,
    );
  }, [peopleQuery.data, peopleQuery.dataUpdatedAt, locationsQuery.data, locationsQuery.dataUpdatedAt, places]);
  /** Map each card (HA entity id or app user key) to their directory entry. */
  const memberPeople = useMemo(() => {
    const byMember = new Map<string, FamilyMember | undefined>();
    for (const member of familyMembers) {
      byMember.set(member.id, findFamilyMember(peopleDirectory, member.id, member.name));
    }
    return byMember;
  }, [familyMembers, peopleDirectory]);
  /** Sharing members for the meetup picker: whoever has a fix, minus me. */
  const meetupMembers = useMemo(() => {
    const seen = new Set<string>();
    const out: { username: string; name: string }[] = [];
    for (const m of familyMembers) {
      if (m.lat == null || m.lon == null) continue;
      const username = (memberPeople.get(m.id)?.username ?? m.id.replace(/^(person|user)\./, '')).toLowerCase();
      if (!username || username === currentUsername || seen.has(username)) continue;
      seen.add(username);
      out.push({ username, name: m.name });
    }
    return out;
  }, [familyMembers, memberPeople, currentUsername]);
  /** People grouped by the place they are in, for the "Merge nearby" view. */
  const memberGroups = useMemo(() => groupByPlace(familyMembers), [familyMembers]);
  /** How many phones are reporting a position, for the "N of M sharing" line. */
  const sharingCount = familyMembers.filter((m) => m.lat != null && m.lon != null).length;
  // A notice about someone opens Wander as ?person=<username>, focused on them
  // until another card is tapped.
  const personParam = searchParams.get('person')?.toLowerCase();
  const focusMember =
    chosenMember ??
    familyMembers.find(
      (m) =>
        personParam &&
        personParam !== dismissedPerson &&
        m.id.replace(/^(person|user)\./, '').toLowerCase() === personParam,
    )?.id ??
    null;
  /** The chosen member's card data, for the sheet's person-card branch. */
  const focusCard = focusMember ? familyMembers.find((m) => m.id === focusMember) ?? null : null;
  /** Who the person card's requests are about (their username). */
  const focusUsername = focusCard
    ? (memberPeople.get(focusCard.id)?.username ?? focusCard.id.replace(/^(person|user)\./, '')).toLowerCase()
    : '';


  /** Close the person card: back to the list, and keep a ?person= card closed. */
  const closeMember = useCallback(() => {
    setFocusMember(null);
    setDismissedPerson(personParam ?? null);
  }, [personParam]);
  useEffect(() => {
    closeMemberRef.current = closeMember;
  });
  // Meetup hands its chosen place to directions: close the meetup first so the
  // Back guard has no stale meetup entry left behind.
  const openDirectionsFromMeetup = useCallback(
    (to: RouteEnd) => {
      closeMeetup();
      closeMember();
      openDirections(to);
    },
    [closeMeetup, closeMember, openDirections],
  );
  /** Choose a member: show their card, raised halfway on a phone. */
  const chooseMember = useCallback(
    (id: string) => {
      setFocusMember(id);
      // On a phone the card lives in the sheet, raised halfway so the map and
      // the card read together. Desktop has no sheet to raise.
      if (phone) setSheetSnap('half');
    },
    [phone],
  );

  /** Set by a pin tap on desktop: scroll the card that opens into view. */
  const scrollToPersonRef = useRef(false);
  const personCardRef = useRef<HTMLDivElement | null>(null);
  const selectMemberFromMap = useCallback(
    (userId: string) => {
      const needle = userId.toLowerCase();
      const byUsername = familyMembers.find((m) => {
        const username = (memberPeople.get(m.id)?.username ?? m.id.replace(/^(person|user)\./, '')).toLowerCase();
        return username === needle;
      });
      const match = byUsername ?? familyMembers.find((m) => m.name.toLowerCase() === needle);
      if (!match) return;
      // Desktop shows the card under the map, often below the fold: bring it
      // into view, or the tap looks like it did nothing.
      if (!phone && match.id === focusMember) {
        personCardRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        return;
      }
      if (!phone) scrollToPersonRef.current = true;
      chooseMember(match.id);
    },
    [familyMembers, memberPeople, chooseMember, phone, focusMember],
  );
  useEffect(() => {
    if (!scrollToPersonRef.current || !focusMember) return;
    scrollToPersonRef.current = false;
    personCardRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }, [focusMember]);
  // A notification can choose the member through ?person= instead of a tap.
  // Raise that card once too, without fighting a later manual sheet drag.
  const raisedMemberRef = useRef<string | null>(null);
  useEffect(() => {
    if (!focusMember) {
      raisedMemberRef.current = null;
      return;
    }
    if (!phone || raisedMemberRef.current === focusMember) return;
    raisedMemberRef.current = focusMember;
    setSheetSnap('half');
  }, [phone, focusMember]);

  // All Trips already owns a history entry of its own, so Back closes it
  // there; guarding the sheet would sit on top of that entry and swallow it.
  const needsBackGuard = phone && !showAllTrips && (navigation !== null || directionsTo !== null || meetup !== null || focusMember !== null || sheetSnap !== 'peek');
  // Keep the popstate handler's snapshot current without reading state through
  // a stale closure: the handler is registered once for the page's lifetime.
  useEffect(() => {
    backStateRef.current = { navigation: navigation !== null, directions: directionsTo !== null, meetup: meetup !== null, member: focusMember !== null, snap: sheetSnap };
  });
  useEffect(() => {
    if (!phone) return;
    if (needsBackGuard) {
      if (backGuardRef.current === 0) {
        backGuardRef.current = Date.now();
        window.history.pushState({ ...window.history.state, wanderSheetGuard: backGuardRef.current }, '');
      }
      return;
    }
    if (backGuardRef.current === 0) return;
    // A navigation (opening All Trips) can bury the guard below the new entry.
    // Only an entry that is still on top can be popped; a buried one is left
    // as a harmless same-page step.
    const state = window.history.state as { wanderSheetGuard?: number } | null;
    const onTop = state?.wanderSheetGuard === backGuardRef.current;
    if (onTop) {
      removingBackGuardRef.current = true;
      window.history.back();
    } else {
      backGuardRef.current = 0;
    }
  }, [phone, needsBackGuard]);

  const refreshAll = useCallback(() => {
    trigger('light');
    void Promise.all([
      tripsQuery.refetch(),
      vehiclesQuery.refetch(),
      peopleQuery.refetch(),
      locationsQuery.refetch(),
      zonesQuery.refetch(),
    ]);
  }, [tripsQuery, vehiclesQuery, peopleQuery, locationsQuery, zonesQuery, trigger]);

  // Every query the page renders from: a failed vehicle list or live-location
  // feed used to leave a silently empty dropdown and no banner at all.
  const loadError =
    tripsQuery.isError || peopleQuery.isError || zonesQuery.isError ||
    vehiclesQuery.isError || locationsQuery.isError;

  // Open the trip-locations map modal for a given trip
  const openTripLocations = useCallback(async (trip: Trip) => {
    setTripLocationsTitle(`${trip.user_name || 'Trip'}: Route Map`);
    // Seed from the trip card so the modal opens immediately even if the API is slow/fails.
    const seedStart = trip.start_location;
    const seedEnd = trip.end_location;
    setTripLocations({
      trip_id: trip.id,
      start: {
        name: seedStart?.name || 'Starting Point',
        lat: seedStart?.latitude ?? seedStart?.lat ?? null,
        lon: seedStart?.longitude ?? seedStart?.lon ?? null,
        source: 'stored',
      },
      end: {
        name: seedEnd?.name || 'Destination',
        lat: seedEnd?.latitude ?? seedEnd?.lat ?? null,
        lon: seedEnd?.longitude ?? seedEnd?.lon ?? null,
        source: 'stored',
      },
    });
    setTripLocationsPath(queryClient.getQueryData<RoutePoint[]>(routeQueryKey(trip.id)) || []);
    try {
      const [locs, route] = await Promise.allSettled([
        api.getTripLocations(trip.id),
        queryClient.fetchQuery({
          queryKey: routeQueryKey(trip.id),
          queryFn: () => tripRoutePoints(trip.id),
          staleTime: Infinity,
        }),
      ]);
      if (locs.status === 'fulfilled') {
        setTripLocations(locs.value);
      }
      if (route.status === 'fulfilled' && route.value.length > 0) {
        setTripLocationsPath(route.value);
      } else if (locs.status === 'fulfilled') {
        const s = locs.value.start;
        const e = locs.value.end;
        if (s.lat != null && e.lat != null && s.lon != null && e.lon != null) {
          setTripLocationsPath([
            { t: 0, lat: s.lat, lon: s.lon, spd: 0 },
            { t: 1, lat: e.lat, lon: e.lon, spd: 0 },
          ]);
        }
      }
    } catch {
      // Modal already open with card-seeded coords
    }
  }, [queryClient]);

  // Filtering and stats come from lib/wanderTrips, where they are unit-tested.
  const displayedTrips = useMemo(
    () => filterTrips(trips, filterTab, currentUsername),
    [trips, filterTab, currentUsername],
  );

  const stats = useMemo(() => tripStats(displayedTrips), [displayedTrips]);
  const recentTrips = useMemo(
    () => sortTripsNewestFirst(displayedTrips).slice(0, RECENT_TRIP_COUNT),
    [displayedTrips],
  );
  const periodView = useMemo(
    () => (showAllTrips ? tripsForPeriod(displayedTrips, tripPeriod, periodAt) : null),
    [showAllTrips, displayedTrips, tripPeriod, periodAt],
  );
  const atCurrentPeriod = isCurrentPeriod(tripPeriod, periodAt);
  const chooseTripPeriod = (period: TripPeriod) => {
    trigger('light');
    // Stay in the same stretch of time: zooming in (Week -> Day) lands on the
    // most recent day with a trip in what was on screen, not its empty first day.
    const newest = periodView?.trips[0]?.start_time;
    const at = newest ? new Date(newest * 1000) : periodAt;
    setSearchParams({ trips: 'all', by: period, at: toDateParam(at) }, { replace: true });
  };

  // Open Edit Modal
  const handleOpenEdit = (trip: Trip) => {
    trigger('light');
    if (!isTripOwner(trip, currentUsername)) {
      toast.error(`Only ${trip.user_name || 'the trip owner'} can edit this trip.`);
      return;
    }

    setEditingTrip(trip);
    setSelectedVehicleId(trip.vehicle_id || '');
    setEditVehicleName(trip.vehicle_name || '');
    setEditFuelType(trip.fuel_type || 'gasoline');
    setEditMpg(trip.mpg || 25.0);
    setEditCostPerGallon(trip.cost_per_gallon || 3.65);
    setEditActivityType(trip.activity_type || 'driving');
    setEditNotes(trip.notes || '');
    setEditStartName(trip.start_location?.name || '');
    setEditEndName(trip.end_location?.name || '');
    setEditStartAddress(trip.start_location?.address || '');
    setEditEndAddress(trip.end_location?.address || '');
    setSuggestTarget(null);
    setSuggestions([]);
  };

  // Coordinates for a trip endpoint (tolerates legacy lat/lon spelling)
  const tripLocationCoords = (loc?: TripLocation): { lat: number; lon: number } | null => {
    const lat = loc?.latitude ?? loc?.lat;
    const lon = loc?.longitude ?? loc?.lon;
    return typeof lat === 'number' && typeof lon === 'number' ? { lat, lon } : null;
  };

  // Load nearby store/restaurant/zone names for a trip endpoint
  const handleOpenSuggestions = async (target: 'start' | 'end') => {
    if (!editingTrip) return;
    const loc = target === 'start' ? editingTrip.start_location : editingTrip.end_location;
    const coords = tripLocationCoords(loc);
    if (!coords) {
      toast.error('No GPS coordinates recorded for this location.');
      return;
    }
    trigger('light');
    setSuggestTarget(target);
    setSuggestLoading(true);
    setSuggestions([]);
    try {
      const res = await api.getLocationSuggestions(coords.lat, coords.lon);
      setSuggestions(res.candidates || []);
    } catch {
      toast.error('Could not load nearby places.');
      setSuggestions([]);
    } finally {
      setSuggestLoading(false);
    }
  };

  // Apply a picked place: display name changes, address stays stored
  const applySuggestion = (s: TripLocationSuggestion) => {
    if (!suggestTarget) return;
    trigger('light');
    if (suggestTarget === 'start') {
      setEditStartName(s.name);
      if (s.address) setEditStartAddress(s.address);
    } else {
      setEditEndName(s.name);
      if (s.address) setEditEndAddress(s.address);
    }
    setSuggestTarget(null);
    setSuggestions([]);
  };

  // When user selects a vehicle from the dropdown, populate fields
  const handleVehicleSelect = (vehId: string) => {
    setSelectedVehicleId(vehId);
    const found = vehicles.find((v) => v.id === vehId);
    if (found) {
      setEditVehicleName(found.name);
      setEditFuelType(found.fuel_type || 'gasoline');
      setEditMpg(found.mpg);
      setEditCostPerGallon(found.cost_per_gallon);
    }
  };

  // Undo a vehicle chosen by hand: back to the one a linked car's Bluetooth detected.
  const handleUseDetectedVehicle = async () => {
    if (!editingTrip) return;
    setIsSavingTrip(true);
    try {
      const updated = await api.updateTrip(editingTrip.id, { vehicle_auto: true });
      queryClient.setQueryData<TripsResponse>(tripsQueryKey(), (prev) =>
        prev
          ? { ...prev, trips: prev.trips.map((t) => (t.id === updated.id ? { ...t, ...updated } : t)) }
          : prev,
      );
      toast.success(`Back to ${updated.vehicle_name ?? 'the detected car'}`);
      setEditingTrip(null);
    } catch (err: unknown) {
      toast.error(errorText(err, 'Could not change the vehicle'));
    } finally {
      setIsSavingTrip(false);
    }
  };

  // Save Trip updates (vehicle, fuel, activity type, notes)
  const handleSaveTrip = async () => {
    if (!editingTrip) return;
    trigger('medium');
    setIsSavingTrip(true);
    try {
      // A blank or unparseable figure used to be saved as 25 MPG and $3.65,
      // which put invented numbers in the trip's cost. Ask instead.
      const mpgText = String(editMpg).trim();
      const mpg = Number(mpgText);
      if (mpgText && (!Number.isFinite(mpg) || mpg <= 0)) {
        toast.error('Fuel economy has to be a number above zero.');
        return;
      }
      const costText = String(editCostPerGallon).trim();
      const cost = Number(costText);
      if (costText && (!Number.isFinite(cost) || cost < 0)) {
        toast.error('Fuel price has to be a number.');
        return;
      }
      const payload: TripUpdatePayload = {
        vehicle_id: selectedVehicleId || undefined,
        // '' clears the name on the server; undefined would leave the old one.
        vehicle_name: editVehicleName.trim(),
        fuel_type: editFuelType,
        ...(mpgText ? { mpg } : {}),
        ...(costText ? { cost_per_gallon: cost } : {}),
        activity_type: editActivityType,
        notes: editNotes.trim() || undefined,
        start_name: editStartName.trim() || undefined,
        end_name: editEndName.trim() || undefined,
        ...(editStartAddress.trim() ? { start_address: editStartAddress.trim() } : {}),
        ...(editEndAddress.trim() ? { end_address: editEndAddress.trim() } : {}),
      };

      const updated = await api.updateTrip(editingTrip.id, payload);
      toast.success('Trip updated!');

      // Update in local state
      queryClient.setQueryData<TripsResponse>(tripsQueryKey(), (prev) =>
        prev
          ? { ...prev, trips: prev.trips.map((t) => (t.id === updated.id ? { ...t, ...updated } : t)) }
          : prev,
      );
      setEditingTrip(null);
    } catch (err: unknown) {
      toast.error(errorText(err, 'Could not update the trip'));
    } finally {
      setIsSavingTrip(false);
    }
  };

  // Share trip with manually-chosen riders
  const handleOpenShare = (trip: Trip) => {
    trigger('light');
    if (!isTripOwner(trip, currentUsername)) {
      toast.error(`Only ${trip.user_name || 'the trip owner'} can share this trip.`);
      return;
    }
    setSharingTrip(trip);
    setShareSelection((trip.shared_with || []).map((r) => r.user_id));
  };

  const handleSaveShare = async () => {
    if (!sharingTrip) return;
    trigger('medium');
    setIsSavingShare(true);
    try {
      const updated = await api.shareTrip(sharingTrip.id, shareSelection);
      queryClient.setQueryData<TripsResponse>(tripsQueryKey(), (prev) =>
        prev
          ? { ...prev, trips: prev.trips.map((t) => (t.id === updated.id ? { ...t, ...updated } : t)) }
          : prev,
      );
      toast.success(shareSelection.length > 0 ? 'Trip shared!' : 'Sharing removed');
      setSharingTrip(null);
    } catch (err: unknown) {
      toast.error(errorText(err, 'Could not share the trip'));
    } finally {
      setIsSavingShare(false);
    }
  };

  const formatActivityLabel = (trip: Trip) => ACTIVITY_LABELS[trip.activity_type || 'driving'] || 'Drive';

  // Recalculated values in edit modal preview
  const previewFuelUsed = useMemo(() => {
    if (!editingTrip) return 0;
    if (editActivityType !== 'driving') return 0;
    const mpgNum = Number(editMpg);
    if (!mpgNum || mpgNum <= 0) return 0;
    return Number((editingTrip.distance_miles / mpgNum).toFixed(2));
  }, [editingTrip, editMpg, editActivityType]);

  const previewCost = useMemo(() => {
    if (editActivityType !== 'driving') return 0;
    const costNum = Number(editCostPerGallon);
    if (!costNum || costNum < 0) return 0;
    return Number((previewFuelUsed * costNum).toFixed(2));
  }, [previewFuelUsed, editCostPerGallon, editActivityType]);

  /** One trip card; the recent list and the all-trips view share it. */
  const renderTripCard = (trip: Trip) => {
            const canEdit = isTripOwner(trip, currentUsername);
            const isShared = trip.is_shared;
            const ActivityIcon = ACTIVITY_ICONS[trip.activity_type || 'driving'] || Car;
            const isDrive = (trip.activity_type || 'driving') === 'driving';
            // Share / Edit for the owner, a lock for everyone else.
            const tripActions = canEdit ? (
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => handleOpenShare(trip)}
                  className="glass-button flex items-center gap-1.5 px-3 min-h-11 text-xs font-semibold text-indigo-300 hover:text-white border-indigo-500/30 rounded-lg transition-all"
                >
                  <Share2 size={12} />
                  <span>Share</span>
                </button>
                <button
                  type="button"
                  onClick={() => handleOpenEdit(trip)}
                  className="glass-button flex items-center gap-1.5 px-3 min-h-11 text-xs font-semibold text-purple-300 hover:text-white border-purple-500/30 rounded-lg transition-all"
                >
                  <Edit2 size={12} />
                  <span>{isDrive ? 'Edit Vehicle & Fuel' : 'Edit Activity'}</span>
                </button>
              </div>
            ) : (
              <div
                className="flex items-center gap-1.5 text-xs text-slate-500 px-2 py-1 bg-white/[0.02] rounded-lg border border-white/5"
                title={`Only ${trip.user_name || 'the trip owner'} can edit this trip`}
              >
                <Lock size={11} className="text-slate-500" />
                <span>Owner locked</span>
              </div>
            );

            return (
              <div
                key={trip.id}
                data-testid="trip-card"
                className={`glass-card p-5 rounded-2xl border transition-all relative overflow-hidden shadow-lg ${
                  isShared
                    ? 'border-purple-500/40 bg-gradient-to-r from-purple-950/20 via-slate-900/40 to-indigo-950/20'
                    : 'border-white/5 hover:border-white/10'
                }`}
              >
                {/* Top Badge Row */}
                <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
                  <div className="flex flex-wrap items-center gap-2 min-w-0">
                    {/* User Badge */}
                    <div className="flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-800/80 text-xs font-semibold text-slate-200 border border-white/5">
                      <span className="w-2 h-2 rounded-full bg-purple-400" />
                      <span>{displayName(trip)}</span>
                    </div>

                    {/* Activity Type Badge */}
                    <div className="flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-white/[0.04] text-xs font-semibold text-slate-300 border border-white/10">
                      <ActivityIcon size={12} className="text-purple-400" />
                      <span>{formatActivityLabel(trip)}</span>
                    </div>

                    {/* Shared Ride Badge: renders rider names properly (no [object Object]) */}
                    {isShared && trip.shared_with && trip.shared_with.length > 0 && (
                      <div className="flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-purple-500/20 text-purple-300 border border-purple-500/40 text-xs font-semibold">
                        <Users size={12} />
                        <span>
                          Shared with{' '}
                          {trip.shared_with
                            .map((r) => (typeof r === 'string' ? r : r.user_name || r.user_id))
                            .join(', ')}
                        </span>
                      </div>
                    )}

                    {/* Status Badge */}
                    {trip.status === 'in_progress' ? (
                      <span className="px-2 py-0.5 rounded-full text-xs font-bold uppercase tracking-wider bg-amber-500/20 text-amber-300 border border-amber-500/30 flex items-center gap-1">
                        <span className="w-1.5 h-1.5 rounded-full bg-amber-400 animate-ping" />
                        In Progress
                      </span>
                    ) : (
                      <span className="px-2 py-0.5 rounded-full text-xs font-bold uppercase tracking-wider bg-emerald-500/20 text-emerald-300 border border-emerald-500/30 flex items-center gap-1">
                        <CheckCircle2 size={10} />
                        Completed
                      </span>
                    )}
                  </div>

                  {/* Date and Duration */}
                  <div className="flex items-center gap-2 text-xs text-slate-400">
                    <CalendarIcon size={13} className="text-slate-500" />
                    <span>{formatTimeRange(trip.start_time, trip.end_time)}</span>
                    <span className="text-slate-600">|</span>
                    <Clock size={13} className="text-slate-500" />
                    <span className="font-semibold text-slate-300">{formatDuration(trip.duration_seconds)}</span>
                  </div>
                </div>

                {/* Route Visualization */}
                <div className="grid grid-cols-1 md:grid-cols-12 gap-4 items-center bg-black/20 p-3.5 rounded-xl border border-white/5">
                  {/* Origin & Destination */}
                  <div className="md:col-span-6 flex items-center gap-3">
                    <div className="flex flex-col items-center">
                      <div className="w-3 h-3 rounded-full bg-emerald-400 shadow-sm shadow-emerald-400/50" />
                      <div className="w-0.5 h-6 bg-slate-700 my-0.5" />
                      <div className="w-3 h-3 rounded-full bg-rose-400 shadow-sm shadow-rose-400/50" />
                    </div>

                    <div
                      role="button"
                      tabIndex={0}
                      title="Open route map"
                      className="flex-1 min-w-0 space-y-2 cursor-pointer hover:bg-white/5 rounded px-1 -mx-1 transition-colors"
                      onClick={() => openTripLocations(trip)}
                      onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); void openTripLocations(trip); } }}
                    >
                      <div>
                        <span className="text-xs text-slate-500 uppercase font-semibold">Start</span>
                        <p className="text-xs font-medium text-slate-200 break-words [overflow-wrap:anywhere]">
                          {formatTripLocation(trip.start_location, 'Starting Point')}
                        </p>
                      </div>
                      <div>
                        <span className="text-xs text-slate-500 uppercase font-semibold">Destination</span>
                        <p className="text-xs font-medium text-slate-200 break-words [overflow-wrap:anywhere]">
                          {formatTripLocation(trip.end_location, 'Destination')}
                        </p>
                      </div>
                    </div>
                  </div>

                  {/* Telemetry Metrics */}
                  <div className="md:col-span-6 grid grid-cols-3 gap-2 text-center pt-2 md:pt-0 border-t md:border-t-0 md:border-l border-white/5 md:pl-4">
                    <div className="flex flex-col items-center justify-center p-2 rounded-lg bg-white/[0.02]">
                      <span className="text-xs text-slate-400 flex items-center gap-1">
                        <span title="GPS Distance is locked and immutable" className="inline-flex">
                          <Lock size={10} className="text-slate-500" aria-label="GPS Distance is locked and immutable" />
                        </span>
                        Distance
                      </span>
                      <span className="text-sm font-bold text-white mt-0.5">{roundForDisplay(trip.distance_miles)} mi</span>
                    </div>

                    <div className="flex flex-col items-center justify-center p-2 rounded-lg bg-white/[0.02]">
                      <span className="text-xs text-slate-400 flex items-center gap-1">
                        <Zap size={10} className="text-amber-400" />
                        Top Speed
                      </span>
                      <span className="text-sm font-bold text-amber-300 mt-0.5">{trip.top_speed_mph != null ? `${trip.top_speed_mph} mph` : 'No data'}</span>
                    </div>

                    <div className="flex flex-col items-center justify-center p-2 rounded-lg bg-white/[0.02]">
                      <span className="text-xs text-slate-400 flex items-center gap-1">
                        {isDrive ? <DollarSign size={10} className="text-emerald-400" /> : <Activity size={10} className="text-purple-400" />}
                        {isDrive ? 'Trip Cost' : 'Activity'}
                      </span>
                      {isDrive ? (
                        <span className="text-sm font-bold text-emerald-400 mt-0.5">${Number(trip.trip_cost_usd ?? 0).toFixed(2)}</span>
                      ) : (
                        <span className="text-sm font-bold text-purple-300 mt-0.5">{formatActivityLabel(trip)}</span>
                      )}
                    </div>
                  </div>
                </div>

                {/* Vehicle & Fuel Details Row (driving only) */}
                {isDrive && (
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 mt-3 pt-3 border-t border-white/5 text-xs">
                    <div className="flex flex-wrap items-center gap-3 text-slate-300">
                      {/* Vehicle Name */}
                      <div className="flex items-center gap-1.5 font-medium">
                        <Car size={14} className="text-purple-400 shrink-0" />
                        <span>{trip.vehicle_name || 'Assigned Vehicle'}</span>
                      </div>

                      {/* Who it was taken with (phones close together, or the same linked car) */}
                      {togetherLine(trip.together, (id) => peopleDirectory(id)?.display_name) && (
                        <span data-testid="trip-together" className="font-medium text-emerald-200">
                          {togetherLine(trip.together, (id) => peopleDirectory(id)?.display_name)}
                        </span>
                      )}

                      {/* How the vehicle was decided: a linked car's Bluetooth, or by hand */}
                      {vehicleSourceLabel(trip.vehicle_source) && (
                        <span
                          data-testid="trip-vehicle-source"
                          className={`text-xs font-semibold px-2 py-0.5 rounded border ${
                            trip.vehicle_source === 'bluetooth'
                              ? 'bg-sky-500/15 text-sky-200 border-sky-500/30'
                              : 'bg-white/5 text-slate-300 border-white/10'
                          }`}
                        >
                          {vehicleSourceLabel(trip.vehicle_source)}
                        </span>
                      )}

                      {/* Fuel Type Badge */}
                      <span
                        className={`text-xs uppercase font-bold px-2 py-0.5 rounded border ${
                          (trip.fuel_type || '').toLowerCase() === 'diesel'
                            ? 'bg-amber-500/20 text-amber-300 border-amber-500/30'
                            : 'bg-indigo-500/20 text-indigo-300 border-indigo-500/30'
                        }`}
                      >
                        {trip.fuel_type || 'Gasoline'}
                      </span>

                      {/* MPG & Gas Price */}
                      <div className="flex items-center gap-2 text-slate-400">
                        <span className="flex items-center gap-1">
                          <Gauge size={12} className="text-slate-500" />
                          <span>{roundForDisplay(trip.mpg)} MPG</span>
                        </span>
                        <span>|</span>
                        <span className="flex items-center gap-1">
                          <Fuel size={12} className="text-slate-500" />
                          <span>${Number(trip.cost_per_gallon ?? 0).toFixed(2)}/gal</span>
                        </span>
                        <span>|</span>
                        <span>{Number(trip.fuel_used_gal ?? 0).toFixed(2)} gal used</span>
                      </div>
                    </div>

                    {tripActions}
                  </div>
                )}

                {/* Non-drive action row */}
                {!isDrive && (
                  <div className="flex items-center justify-end gap-2 mt-3 pt-3 border-t border-white/5 text-xs">
                    {tripActions}
                  </div>
                )}

                {trip.notes && (
                  <p className="text-xs text-slate-400 mt-2 italic flex items-center gap-1.5">
                    <Activity size={11} className="text-slate-500" />
                    {trip.notes}
                  </p>
                )}

                <RoutePreview
                  id={trip.id}
                  completed={trip.status === 'completed'}
                  fetcher={() => tripRoutePoints(trip.id)}
                  onOpenMap={() => openTripLocations(trip)}
                  hidden={Boolean(tripLocations)}
                />
              </div>
            );
  };

  const toggleGroup = (key: string) =>
    setExpandedGroups((prev) => (prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]));

  const renderMemberCard = (member: FamilyMemberStatus) => {
    const person = memberPeople.get(member.id);
    return (
      <div
        key={member.id}
        role="button"
        tabIndex={0}
        data-testid={`member-card-${member.id.replace(/^(person|user)\./, '')}`}
        onClick={() => setFocusMember(member.id)}
        onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') setFocusMember(member.id); }}
        title="Show on the live map"
        className={`glass-card p-4 rounded-2xl border transition-all flex flex-col justify-between gap-3 shadow-lg cursor-pointer ${
          focusMember === member.id ? 'border-purple-400/70 ring-1 ring-purple-400/40' : 'border-white/5 hover:border-purple-500/30'
        }`}
      >
        <div className="flex items-start justify-between">
          <div className="flex items-center gap-3">
            <UserAvatar
              username={person?.username ?? member.id.replace(/^(person|user)\./, '')}
              avatar={person?.avatar}
              name={person?.display_name ?? member.name}
              size={40}
              className="shadow-md"
            />
            <div>
              <h3 className="font-semibold text-slate-100 flex items-center gap-2">
                {member.name}
                {member.name.toLowerCase() === currentUsername && (
                  <span className="text-xs uppercase font-bold px-1.5 py-0.5 rounded bg-purple-500/20 text-purple-300 border border-purple-500/30">
                    You
                  </span>
                )}
              </h3>
              {nearOf(nearQuery.data?.near, person?.username ?? member.id) && (
                <span data-testid="member-near" className="inline-block text-xs font-semibold px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-200 border border-emerald-500/30">
                  {bandLabel(nearOf(nearQuery.data?.near, person?.username ?? member.id)?.band)}
                </span>
              )}
              <div className="flex items-center gap-1.5 text-xs text-slate-400">
                <MapPin size={12} className="text-purple-400" />
                <span>{member.zone}</span>
                {member.accuracy != null && (
                  <span className="text-xs text-slate-500" title="GPS accuracy">
                    ±{Math.round(member.accuracy)} m
                  </span>
                )}
              </div>
              {roomLabel(member, (iso) => relativeTime(iso)) && (
                <p className={`text-xs ${member.roomStale ? 'text-slate-500' : 'text-emerald-300'}`} data-testid="member-room">
                  {roomLabel(member, (iso) => relativeTime(iso))}
                </p>
              )}
            </div>
          </div>

          {member.battery !== null && (
            <div className="flex items-center gap-1 text-xs text-slate-400 bg-slate-900/60 px-2 py-1 rounded-lg border border-white/5">
              {member.charging ? (
                <BatteryCharging size={13} className="text-emerald-400" aria-label="Charging" />
              ) : (
                <Battery size={13} className={member.battery < 20 ? 'text-rose-400' : 'text-emerald-400'} />
              )}
              <span>{member.battery}%</span>
            </div>
          )}
        </div>

        {(member.inZones?.length ?? 0) > 0 && (
          <div className="flex flex-wrap gap-1">
            {member.inZones!.slice(0, 3).map((zone) => (
              <span
                key={zone}
                className="text-xs px-1.5 py-0.5 rounded-full bg-indigo-500/15 text-indigo-300 border border-indigo-500/25"
              >
                {zone.replace(/^zone\./, '').replace(/_/g, ' ')}
              </span>
            ))}
          </div>
        )}

        <div className="flex items-center justify-between text-xs pt-2 border-t border-white/5 text-slate-400">
          <div className="flex items-center gap-1.5">
            <Gauge size={13} className={member.isMoving || member.activity === 'driving' ? 'text-emerald-400 animate-pulse' : 'text-slate-500'} />
            <span data-testid="member-motion">
              {member.isMoving ? (
                <span className="text-emerald-400 font-semibold">{member.speedMph} mph (In Motion)</span>
              ) : (
                motionLabel(member) ?? 'Speed not known'
              )}
            </span>
          </div>
          {member.lastUpdated && (
            <span className="text-xs text-slate-500" title={new Date(member.lastUpdated).toLocaleString()}>
              {relativeTime(member.lastUpdated)}
            </span>
          )}
        </div>
        {member.lat != null && member.lon != null && member.name.toLowerCase() !== currentUsername && (
          <MemberDirections
            me={currentUsername}
            name={member.name}
            lat={member.lat}
            lon={member.lon}
            onRoute={() => openDirections({ name: member.name, lat: member.lat!, lon: member.lon! })}
          />
        )}
        {member.name.toLowerCase() !== currentUsername && (
          <MemberHeading
            username={member.id.replace(/^(person|user)\./, '')}
            isMoving={member.isMoving}
          />
        )}
      </div>
    );
  };

  /** One card for everyone in the same place, with a tap to expand. */
  const renderMergedCard = (group: MemberGroup) => {
    const expanded = expandedGroups.includes(group.key);
    const anyMoving = group.members.some((m) => m.isMoving);
    const focusHere = group.members.some((m) => m.id === focusMember);
    return (
      <div
        key={group.key}
        role="button"
        tabIndex={0}
        data-testid={`merged-${group.key}`}
        aria-expanded={expanded}
        onClick={() => toggleGroup(group.key)}
        onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') toggleGroup(group.key); }}
        title={expanded ? 'Collapse this place' : 'Expand to see everyone here'}
        className={`glass-card p-4 rounded-2xl border transition-all flex flex-col justify-between gap-3 shadow-lg cursor-pointer ${
          focusHere ? 'border-purple-400/70 ring-1 ring-purple-400/40' : 'border-white/5 hover:border-purple-500/30'
        }`}
      >
        <div className="flex items-start justify-between">
          <div className="flex items-center gap-3 min-w-0">
            <div className="flex -space-x-3 shrink-0">
              {group.members.slice(0, 4).map((member) => {
                const person = memberPeople.get(member.id);
                return (
                  <UserAvatar
                    key={member.id}
                    username={person?.username ?? member.id.replace(/^(person|user)\./, '')}
                    avatar={person?.avatar}
                    name={person?.display_name ?? member.name}
                    size={40}
                    className="shadow-md ring-2 ring-slate-900"
                  />
                );
              })}
            </div>
            <div className="min-w-0">
              <h3 className="font-semibold text-slate-100">{group.members.length} people</h3>
              <div className="flex items-center gap-1.5 text-xs text-slate-400">
                <MapPin size={12} className="text-purple-400 shrink-0" />
                <span className="min-w-0 break-words [overflow-wrap:anywhere] capitalize">{group.label}</span>
              </div>
            </div>
          </div>
          <span className="text-slate-400 shrink-0" aria-hidden>
            {expanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
          </span>
        </div>

        <p className="text-xs text-slate-400 break-words [overflow-wrap:anywhere]">{group.members.map((m) => m.name).join(', ')}</p>

        <div className="flex items-center justify-between text-xs pt-2 border-t border-white/5 text-slate-400">
          <div className="flex items-center gap-1.5">
            <Gauge size={13} className={anyMoving ? 'text-emerald-400 animate-pulse' : 'text-slate-500'} />
            <span>{anyMoving ? 'Some in motion' : 'All stationary'}</span>
          </div>
          <span className="text-xs text-slate-500">{expanded ? 'Tap to collapse' : 'Tap to expand'}</span>
        </div>
      </div>
    );
  };

  /** One phone row: avatar, name, status and last-seen, tap to focus on the map. */
  const renderMemberRow = (member: FamilyMemberStatus) => {
    const person = memberPeople.get(member.id);
    const near = nearOf(nearQuery.data?.near, person?.username ?? member.id);
    const room = roomLabel(member, (iso) => relativeTime(iso));
    const lat = member.lat;
    const lon = member.lon;
    const focused = focusMember === member.id;
    return (
      <div
        key={member.id}
        role="button"
        tabIndex={0}
        data-testid={`member-row-${member.id.replace(/^(person|user)\./, '')}`}
        onClick={() => chooseMember(member.id)}
        onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') chooseMember(member.id); }}
        title="Show on the live map"
        className={`flex w-full cursor-pointer items-center gap-2 rounded-xl border px-2 py-2 transition-colors ${
          focused ? 'border-purple-400/70 bg-purple-500/10' : 'border-white/5 hover:border-purple-500/30'
        }`}
      >
        <UserAvatar
          username={person?.username ?? member.id.replace(/^(person|user)\./, '')}
          avatar={person?.avatar}
          name={person?.display_name ?? member.name}
          size={36}
          className="shrink-0"
        />
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 flex-wrap items-center gap-x-1.5">
            <span className="min-w-0 break-words [overflow-wrap:anywhere] text-sm font-semibold text-slate-100">{member.name}</span>
            {member.name.toLowerCase() === currentUsername && (
              <span className="shrink-0 rounded bg-purple-500/20 px-1 text-xs font-bold uppercase text-purple-300">
                You
              </span>
            )}
            {near && (
              <span
                data-testid="member-near"
                className="shrink-0 rounded border border-emerald-500/30 bg-emerald-500/15 px-1 text-xs font-semibold text-emerald-200"
              >
                {bandLabel(near.band)}
              </span>
            )}
          </div>
          <div className="mt-0.5 flex min-w-0 items-center gap-1.5 text-xs text-slate-400">
            <MapPin size={11} className="shrink-0 text-purple-400" />
            <span className="min-w-0 break-words [overflow-wrap:anywhere]">{member.zone}</span>
            {room && (
              <span
                data-testid="member-room"
                className={`min-w-0 break-words [overflow-wrap:anywhere] ${member.roomStale ? 'text-slate-500' : 'text-emerald-300'}`}
              >
                {room}
              </span>
            )}
          </div>
          <div className="mt-0.5 flex min-w-0 items-center gap-1.5 text-xs text-slate-500">
            <Gauge
              size={11}
              className={`shrink-0 ${member.isMoving || member.activity === 'driving' ? 'animate-pulse text-emerald-400' : 'text-slate-500'}`}
            />
            <span data-testid="member-motion" className="min-w-0 break-words [overflow-wrap:anywhere]">
              {member.isMoving ? `${member.speedMph} mph (In Motion)` : motionLabel(member) ?? 'Speed not known'}
            </span>
          </div>
          {member.name.toLowerCase() !== currentUsername && (
            <MemberHeading
              username={member.id.replace(/^(person|user)\./, '')}
              isMoving={member.isMoving}
            />
          )}
        </div>
        <div className="flex shrink-0 flex-col items-end gap-0.5">
          {member.lastUpdated && (
            <span className="text-xs text-slate-500" title={new Date(member.lastUpdated).toLocaleString()}>
              {relativeTime(member.lastUpdated)}
            </span>
          )}
          {lat != null && lon != null && member.name.toLowerCase() !== currentUsername && (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                openDirections({ name: member.name, lat, lon });
              }}
              aria-label={`Directions to ${member.name}`}
              className="flex min-h-11 min-w-11 items-center justify-center rounded-lg text-sky-300 hover:bg-white/10"
            >
              <Route size={16} />
            </button>
          )}
        </div>
      </div>
    );
  };

  /** The merged-by-place row; tapping it fans the people out underneath. */
  const renderMergedRow = (group: MemberGroup) => {
    const expanded = expandedGroups.includes(group.key);
    const anyMoving = group.members.some((m) => m.isMoving);
    const focusHere = group.members.some((m) => m.id === focusMember);
    return (
      <div key={group.key}>
        <div
          role="button"
          tabIndex={0}
          data-testid={`merged-${group.key}`}
          aria-expanded={expanded}
          onClick={() => toggleGroup(group.key)}
          onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') toggleGroup(group.key); }}
          title={expanded ? 'Collapse this place' : 'Expand to see everyone here'}
          className={`flex w-full cursor-pointer items-center gap-2 rounded-xl border px-2 py-2 ${
            focusHere ? 'border-purple-400/70 bg-purple-500/10' : 'border-white/5'
          }`}
        >
          <div className="flex shrink-0 -space-x-3">
            {group.members.slice(0, 3).map((member) => {
              const person = memberPeople.get(member.id);
              return (
                <UserAvatar
                  key={member.id}
                  username={person?.username ?? member.id.replace(/^(person|user)\./, '')}
                  avatar={person?.avatar}
                  name={person?.display_name ?? member.name}
                  size={32}
                  className="shadow-md ring-2 ring-slate-900"
                />
              );
            })}
          </div>
          <div className="min-w-0 flex-1">
            <p className="min-w-0 break-words [overflow-wrap:anywhere] text-sm font-semibold text-slate-100">{group.members.length} people</p>
            <p className="min-w-0 break-words [overflow-wrap:anywhere] text-xs capitalize text-slate-400">{group.label}</p>
          </div>
          <span className="shrink-0 text-xs text-slate-500">{anyMoving ? 'Some in motion' : 'All stationary'}</span>
          <span className="shrink-0 text-slate-400" aria-hidden>
            {expanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
          </span>
        </div>
        {expanded && <div className="mt-1 space-y-1 pl-3">{group.members.map(renderMemberRow)}</div>}
      </div>
    );
  };

  const directionsPanel = (
    <>
      {directionsTo && (
        <DirectionsPanel
          from={routeStart}
          locating={locating}
          to={directionsTo}
          mode={travelMode}
          selected={chosenRoute}
          onModeChange={(mode) => {
            setTravelMode(mode);
            setChosenRoute(0);
          }}
          onSelect={setChosenRoute}
          onStart={phone && routeStart ? startNavigation : undefined}
          onClose={() => {
            setNavigation(null);
            setDirectionsTo(null);
          }}
        />
      )}
    </>
  );

  const placesVehicles = (
    <>
      <PlacesPanel
        places={places.filter((p) => p.id.startsWith('zone.') && !p.custom)}
        members={familyMembers.map((m) => ({ username: m.id.replace(/^(person|user)\./, '').toLowerCase(), name: m.name }))}
        canEdit={Boolean(user?.is_admin)}
        currentUser={currentUsername}
        isAdmin={Boolean(user?.is_admin)}
        onSaved={() => void queryClient.invalidateQueries({ queryKey: geoZonesQueryKey() })}
        prefill={placePrefill}
      />

      <VehicleBluetoothPanel
        vehicles={vehiclesQuery.data?.vehicles ?? []}
        currentUser={currentUsername}
        isAdmin={Boolean(user?.is_admin)}
        onChanged={() => void queryClient.invalidateQueries({ queryKey: vehiclesQueryKey() })}
      />

      {/* Find family nearby, the offline chat, offline mode and car detection are
          switched in Settings; the chat is in Chat and the parent controls in Guardian. */}
      <Link
        to="/settings#nearby-offline"
        className="flex min-h-11 items-center gap-2 rounded-xl px-2 text-xs font-semibold text-purple-300 hover:bg-white/5"
        data-testid="wander-nearby-link"
      >
        <Radio size={14} aria-hidden /> Nearby &amp; offline settings
      </Link>
    </>
  );

  const statsRibbon = (
    <>
    {/* Aggregate Statistics Ribbon */}
    <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
      <div className="glass-panel p-4 rounded-xl border border-white/5 flex flex-col">
        <span className="text-xs text-slate-400 uppercase tracking-wider font-semibold">Total Trips</span>
        <span className="text-xl sm:text-2xl font-bold text-white mt-1">{stats.count}</span>
        <span className="text-xs text-slate-500 mt-0.5">{stats.sharedCount} shared rides</span>
      </div>

      <div className="glass-panel p-4 rounded-xl border border-white/5 flex flex-col">
        <span className="text-xs text-slate-400 uppercase tracking-wider font-semibold">Total Distance</span>
        <span className="text-xl sm:text-2xl font-bold text-indigo-400 mt-1">{Number.isFinite(stats.miles) ? stats.miles.toFixed(1) : '0.0'} mi</span>
        <span className="text-xs text-slate-500 mt-0.5">Immutable GPS distance</span>
      </div>

      <div className="glass-panel p-4 rounded-xl border border-white/5 flex flex-col">
        <span className="text-xs text-slate-400 uppercase tracking-wider font-semibold">Fuel Consumed</span>
        <span className="text-xl sm:text-2xl font-bold text-purple-400 mt-1">{formatFuelSummary(stats.fuel)}</span>
        <span className="text-xs text-slate-500 mt-0.5">Driving trips only</span>
      </div>

      <div className="glass-panel p-4 rounded-xl border border-white/5 flex flex-col">
        <span className="text-xs text-slate-400 uppercase tracking-wider font-semibold">Estimated Cost</span>
        <span className="text-xl sm:text-2xl font-bold text-emerald-400 mt-1">{formatCostSummary(stats.cost)}</span>
        <span className="text-xs text-slate-500 mt-0.5">Gas / Diesel fuel price</span>
      </div>
    </div>
    </>
  );

  const tripsSection = (
    <>
    {/* Trips Section Header with Filter Tabs */}
    <div ref={tripsHeaderRef} className="scroll-mt-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 pt-2">
      {showAllTrips ? (
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={closeAllTrips}
            aria-label="Back to Wander"
            className="min-h-11 min-w-11 rounded-xl flex items-center justify-center text-slate-300 hover:text-white hover:bg-white/5"
          >
            <ChevronLeft size={22} />
          </button>
          <div>
            <h2 className="text-lg font-bold text-slate-100">All Trips</h2>
            <p className="text-xs text-slate-400">
              {displayedTrips.length} trip{displayedTrips.length === 1 ? '' : 's'} | {roundForDisplay(stats.miles)} mi | {formatCostSummary(stats.cost)}
            </p>
          </div>
        </div>
      ) : (
        <div>
          <h2 className="text-lg font-bold text-slate-100 flex items-center gap-2">
            <Route size={20} className="text-purple-400" />
            Recent Trips
          </h2>
          <p className="text-xs text-slate-400">
            Driving trips log automatically over 10 MPH. Workouts are manual. Vehicle, fuel, and activity editable by trip owner.
          </p>
        </div>
      )}

      {/* Tab Filters */}
      <div className="flex items-center p-1 bg-slate-900/80 rounded-xl border border-white/10 self-start sm:self-auto">
        <button
          onClick={() => {
            trigger('light');
            setFilterTab('all');
          }}
          aria-pressed={filterTab === 'all'}
          className={`px-3 py-2 rounded-lg text-xs font-medium transition-all min-h-11 pointer-coarse:min-h-11 ${
            filterTab === 'all'
              ? 'bg-purple-600 text-white shadow-md'
              : 'text-slate-400 hover:text-white'
          }`}
        >
          Family trips
        </button>
        <button
          onClick={() => {
            trigger('light');
            setFilterTab('mine');
          }}
          aria-pressed={filterTab === 'mine'}
          className={`px-3 py-2 rounded-lg text-xs font-medium transition-all min-h-11 pointer-coarse:min-h-11 ${
            filterTab === 'mine'
              ? 'bg-purple-600 text-white shadow-md'
              : 'text-slate-400 hover:text-white'
          }`}
        >
          My trips
        </button>
      </div>
    </div>

    {/* Trips List */}
    {isLoading ? (
      <div className="glass-panel p-12 text-center rounded-2xl border border-white/5">
        <RefreshCw size={28} className="animate-spin text-purple-400 mx-auto mb-3" />
        <p className="text-sm text-slate-400">Loading trips and telemetry...</p>
      </div>
    ) : displayedTrips.length === 0 && !loadError ? (
      <div className="glass-panel p-12 text-center rounded-2xl border border-white/5 space-y-3">
        <div className="p-3 bg-purple-500/10 text-purple-400 rounded-full w-fit mx-auto">
          <Car size={32} />
        </div>
        <h3 className="text-base font-semibold text-slate-200">No recorded trips found</h3>
        <p className="text-xs text-slate-400 max-w-md mx-auto">
          Trips are logged automatically whenever GPS speed exceeds 10 MPH. With real telemetry, there&apos;s nothing to seed or simulate.
        </p>
      </div>
    ) : (
      showAllTrips ? (
      <div className="space-y-6" data-testid="all-trips">
        <div role="radiogroup" aria-label="Group trips by" className="flex p-1 bg-slate-900/80 rounded-xl border border-white/10 w-full sm:w-fit">
          {(['day', 'week', 'month', 'year'] as const).map((p) => (
            <button
              key={p}
              type="button"
              role="radio"
              aria-checked={tripPeriod === p}
              onClick={() => chooseTripPeriod(p)}
              className={`flex-1 sm:flex-none px-4 min-h-11 rounded-lg text-xs font-medium capitalize transition-all ${
                tripPeriod === p ? 'bg-purple-600 text-white shadow-md' : 'text-slate-400 hover:text-white'
              }`}
            >
              {p}
            </button>
          ))}
        </div>
        {periodView && (
          <>
            <div className="flex items-center justify-between gap-2 glass-panel rounded-2xl border border-white/5 px-2 py-1.5" data-testid="period-nav">
              <button
                type="button"
                onClick={() => stepPeriod(-1)}
                aria-label={`Previous ${tripPeriod}`}
                className="min-h-11 min-w-11 rounded-xl flex items-center justify-center text-slate-300 hover:text-white hover:bg-white/5"
              >
                <ChevronLeft size={20} />
              </button>
              <div className="text-center min-w-0">
                <p className="text-sm font-semibold text-slate-100" data-testid="period-title">{periodView.title}</p>
                <p className="text-xs text-slate-400">
                  {periodView.stats.count} trip{periodView.stats.count === 1 ? '' : 's'} | {roundForDisplay(periodView.stats.miles)} mi | {formatCostSummary(periodView.stats.cost)}
                </p>
              </div>
              <button
                type="button"
                onClick={() => stepPeriod(1)}
                disabled={atCurrentPeriod}
                aria-label={`Next ${tripPeriod}`}
                className="min-h-11 min-w-11 rounded-xl flex items-center justify-center text-slate-300 hover:text-white hover:bg-white/5 disabled:opacity-25 disabled:pointer-events-none"
              >
                <ChevronRight size={20} />
              </button>
            </div>
            {periodView.trips.length === 0 ? (
              <p className="text-center text-sm text-slate-400 py-10" data-testid="period-empty">
                No trips {tripPeriod === 'day' ? 'on this day' : `this ${tripPeriod}`}.
              </p>
            ) : periodView.sections.length === 0 ? (
              <div className="space-y-4">{periodView.trips.map(renderTripCard)}</div>
            ) : (
              periodView.sections.map((group) => (
                <section key={group.key} className="space-y-3" data-testid="trip-group">
                  <div className="flex items-baseline justify-between gap-3 border-b border-white/5 pb-1.5">
                    <h3 className="text-sm font-semibold text-slate-200">{group.label}</h3>
                    <span className="text-xs text-slate-500">
                      {group.stats.count} trip{group.stats.count === 1 ? '' : 's'} | {roundForDisplay(group.stats.miles)} mi | {formatCostSummary(group.stats.cost)}
                    </span>
                  </div>
                  <div className="space-y-4">{group.trips.map(renderTripCard)}</div>
                </section>
              ))
            )}
          </>
        )}
      </div>
      ) : (
      <div className="space-y-4">
        {recentTrips.map(renderTripCard)}
        {displayedTrips.length > RECENT_TRIP_COUNT && (
          <button
            type="button"
            onClick={openAllTrips}
            data-testid="see-all-trips"
            className="w-full min-h-12 rounded-2xl border border-white/10 bg-slate-900/60 text-sm font-medium text-purple-300 hover:text-white hover:border-purple-500/40 flex items-center justify-center gap-2"
          >
            <CalendarDays size={16} /> See all {displayedTrips.length} trips by day, week, month or year
          </button>
        )}
      </div>
      )
    )}
    </>
  );

  const modals = (
    <>
    {/* Edit Trip Modal */}
    <Modal
      isOpen={Boolean(editingTrip)}
      onClose={() => setEditingTrip(null)}
      title="Edit Trip Details"
      size="lg"
    >
      {editingTrip && (
        <div className="space-y-5">
          {/* Explanatory Notice */}
          <div className="p-3.5 rounded-xl bg-purple-500/10 border border-purple-500/20 text-xs text-purple-200 space-y-1">
            <div className="flex items-center gap-2 font-semibold">
              <Lock size={14} className="text-purple-400" />
              <span>GPS Verified Trip</span>
            </div>
            <p className="text-slate-400">
              Distance ({roundForDisplay(editingTrip.distance_miles)} miles) comes from recorded GPS and can&apos;t be altered. Place names can be edited, or picked from nearby stores, restaurants, and zones; the street address stays stored with the coordinates.
            </p>
          </div>

          {/* Route Locations: editable display names + nearby place picker */}
          <div className="space-y-4">
            <span className="text-xs font-semibold text-slate-300 uppercase tracking-wider flex items-center gap-1.5">
              <MapPinned size={14} className="text-purple-400" />
              Route Locations
            </span>
            {[
              { target: 'start' as const, label: 'Starting Place', value: editStartName, setValue: setEditStartName, address: editStartAddress },
              { target: 'end' as const, label: 'Destination', value: editEndName, setValue: setEditEndName, address: editEndAddress },
            ].map((field) => (
              <div key={field.target} className="space-y-1.5 p-3 rounded-xl bg-slate-900/50 border border-white/5">
                <p className="text-xs font-semibold text-slate-400 uppercase tracking-wider">{field.label}</p>
                <input
                  type="text"
                  value={field.value}
                  onChange={(e) => field.setValue(e.target.value)}
                  placeholder={field.target === 'start' ? 'Starting place' : 'Destination'}
                  aria-label={field.label}
                  className="w-full min-h-11 bg-slate-900/90 border border-white/10 rounded-xl px-3.5 py-2 text-base text-white focus:outline-none focus:border-purple-500"
                />
                {field.address && (
                  <p className="text-xs text-slate-500 break-words [overflow-wrap:anywhere]" title={field.address}>
                    {field.address}
                  </p>
                )}
                <button
                  type="button"
                  onClick={() => void handleOpenSuggestions(field.target)}
                  disabled={suggestLoading && suggestTarget === field.target}
                  className="inline-flex max-sm:min-h-11 items-center gap-1.5 px-3 py-1.5 rounded-full text-xs bg-slate-800/80 border border-white/10 text-slate-200 hover:border-purple-500/50 hover:text-white transition-colors disabled:opacity-50"
                >
                  {suggestLoading && suggestTarget === field.target ? (
                    <Loader2 size={13} className="animate-spin" />
                  ) : (
                    <MapPinned size={13} />
                  )}
                  Pick nearby place
                </button>
                {suggestTarget === field.target && (
                  <div className="flex flex-wrap gap-2 pt-1" data-testid={`suggestions-${field.target}`}>
                    {suggestLoading && <p className="text-xs text-slate-500">Looking around...</p>}
                    {!suggestLoading && suggestions.length === 0 && (
                      <p className="text-xs text-slate-500">
                        No named places nearby. Keep the address or type a name.
                      </p>
                    )}
                    {suggestions.map((s) => (
                      <button
                        key={`${s.kind}-${s.name}`}
                        type="button"
                        onClick={() => applySuggestion(s)}
                        className="inline-flex max-sm:min-h-11 items-center gap-1.5 px-3 py-1.5 rounded-full text-xs bg-slate-800/80 border border-white/10 text-slate-200 hover:border-purple-500/50 hover:text-white transition-colors max-w-full"
                      >
                        <span className="min-w-0 break-words [overflow-wrap:anywhere]">{s.name}</span>
                        <span className="text-slate-500 shrink-0">
                          | {s.kind}
                          {formatDistanceMeters(s.distance_m)}
                        </span>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>

          {/* Activity Type */}
          <div className="space-y-1.5">
            <label htmlFor="wander-activity-type" className="text-xs font-semibold text-slate-300 uppercase tracking-wider flex items-center gap-1.5">
              <Activity size={14} className="text-purple-400" />
              Activity Type
            </label>
            <select id="wander-activity-type"
              value={editActivityType}
              onChange={(e) => setEditActivityType(e.target.value)}
              className="w-full min-h-11 bg-slate-900/90 border border-white/10 rounded-xl px-3.5 py-2.5 text-base text-white focus:outline-none focus:border-purple-500"
            >
              {Object.entries(ACTIVITY_LABELS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
            {editActivityType !== 'driving' && (
              <p className="text-xs text-slate-500">Non-driving activities don&apos;t consume fuel, so cost fields will be zeroed.</p>
            )}
          </div>

          {/* Quick Vehicle Selector */}
          <div className="space-y-1.5">
            <label htmlFor="wander-saved-vehicle" className="text-xs font-semibold text-slate-300 uppercase tracking-wider flex items-center gap-1.5">
              <Car size={14} className="text-purple-400" />
              Choose Saved Vehicle
            </label>
            <select id="wander-saved-vehicle"
              value={selectedVehicleId}
              onChange={(e) => handleVehicleSelect(e.target.value)}
              className="w-full min-h-11 bg-slate-900/90 border border-white/10 rounded-xl px-3.5 py-2.5 text-base text-white focus:outline-none focus:border-purple-500"
            >
              <option value="">Custom Vehicle Override</option>
              {vehicles.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.name} ({roundForDisplay(v.mpg)} MPG, {v.fuel_type || 'gasoline'}, ${Number(v.cost_per_gallon ?? 0).toFixed(2)}/gal)
                </option>
              ))}
            </select>
          </div>
          {editingTrip.vehicle_source === 'manual' && editingTrip.bt_vehicle_id && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-sky-500/30 bg-sky-500/10 px-3 py-2 text-xs text-sky-100" data-testid="trip-vehicle-detected">
              <span>
                Bluetooth saw {vehicles.find((v) => v.id === editingTrip.bt_vehicle_id)?.name ?? 'a linked car'} on this trip.
              </span>
              <button
                type="button"
                onClick={() => void handleUseDetectedVehicle()}
                disabled={isSavingTrip}
                className="min-h-11 rounded-lg px-3 font-semibold text-sky-200 underline disabled:opacity-50"
              >
                Use the detected car
              </button>
            </div>
          )}

          {/* Vehicle Name input */}
          <div className="space-y-1.5">
            <label htmlFor="wander-vehicle-name" className="text-xs font-semibold text-slate-300 uppercase tracking-wider">
              Vehicle Name
            </label>
            <input id="wander-vehicle-name"
              type="text"
              value={editVehicleName}
              onChange={(e) => setEditVehicleName(e.target.value)}
              placeholder="e.g. 2011 Ford F-250 Super Duty"
              className="w-full min-h-11 bg-slate-900/90 border border-white/10 rounded-xl px-3.5 py-2 text-base text-white focus:outline-none focus:border-purple-500"
            />
          </div>

          {/* Fuel Type & MPG Grid */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            {/* Fuel Type */}
            <div className="space-y-1.5">
              <label htmlFor="wander-fuel-type" className="text-xs font-semibold text-slate-300 uppercase tracking-wider">
                Fuel Type
              </label>
              <select id="wander-fuel-type"
                value={editFuelType}
                onChange={(e) => setEditFuelType(e.target.value)}
                className="w-full min-h-11 bg-slate-900/90 border border-white/10 rounded-xl px-3.5 py-2 text-base text-white focus:outline-none focus:border-purple-500"
              >
                <option value="gasoline">Gasoline</option>
                <option value="diesel">Diesel</option>
                <option value="premium">Premium Gas</option>
                <option value="e85">E85 / Flex Fuel</option>
              </select>
            </div>

            {/* MPG */}
            <div className="space-y-1.5">
              <label htmlFor="wander-vehicle-mpg" className="text-xs font-semibold text-slate-300 uppercase tracking-wider">
                Vehicle MPG
              </label>
              <input id="wander-vehicle-mpg"
                type="number"
                step="0.1"
                min="1"
                value={editMpg}
                onChange={(e) => setEditMpg(e.target.value)}
                className="w-full min-h-11 bg-slate-900/90 border border-white/10 rounded-xl px-3.5 py-2 text-base text-white focus:outline-none focus:border-purple-500"
              />
            </div>

            {/* Price per Gallon */}
            <div className="space-y-1.5">
              <label htmlFor="wander-fuel-price" className="text-xs font-semibold text-slate-300 uppercase tracking-wider">
                Fuel Price ($/gal)
              </label>
              <input id="wander-fuel-price"
                type="number"
                step="0.01"
                min="0"
                value={editCostPerGallon}
                onChange={(e) => setEditCostPerGallon(e.target.value)}
                className="w-full min-h-11 bg-slate-900/90 border border-white/10 rounded-xl px-3.5 py-2 text-base text-white focus:outline-none focus:border-purple-500"
              />
            </div>
          </div>

          {/* Notes */}
          <div className="space-y-1.5">
            <label htmlFor="wander-notes" className="text-xs font-semibold text-slate-300 uppercase tracking-wider">
              Notes
            </label>
            <input id="wander-notes"
              type="text"
              value={editNotes}
              onChange={(e) => setEditNotes(e.target.value)}
              placeholder="e.g. Evening trail ride"
              className="w-full min-h-11 bg-slate-900/90 border border-white/10 rounded-xl px-3.5 py-2 text-base text-white focus:outline-none focus:border-purple-500"
            />
          </div>

          {/* Live Recalculation Preview */}
          <div className="p-4 rounded-xl bg-slate-900/80 border border-white/10 grid grid-cols-3 gap-3 text-center">
            <div>
              <span className="text-xs text-slate-400 uppercase font-semibold">Distance</span>
              <p className="text-base font-bold text-white mt-0.5">{roundForDisplay(editingTrip.distance_miles)} mi</p>
            </div>
            <div>
              <span className="text-xs text-slate-400 uppercase font-semibold">New Fuel Used</span>
              <p className="text-base font-bold text-purple-300 mt-0.5">{previewFuelUsed} gal</p>
            </div>
            <div>
              <span className="text-xs text-slate-400 uppercase font-semibold">Recalculated Cost</span>
              <p className="text-base font-bold text-emerald-400 mt-0.5">${previewCost}</p>
            </div>
          </div>

          {/* Modal Actions */}
          <div className="flex items-center justify-end gap-3 pt-3 border-t border-white/10">
            <button
              type="button"
              onClick={() => setEditingTrip(null)}
              disabled={isSavingTrip}
              className="max-sm:min-h-11 px-4 py-2 rounded-xl text-xs font-semibold text-slate-400 hover:text-white transition-all"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={handleSaveTrip}
              disabled={isSavingTrip}
              className="glass-button px-5 py-2 rounded-xl text-xs font-bold text-white bg-purple-600 hover:bg-purple-500 transition-all flex items-center gap-2 shadow-lg shadow-purple-600/30"
            >
              {isSavingTrip ? (
                <>
                  <RefreshCw size={14} className="animate-spin" />
                  <span>Saving...</span>
                </>
              ) : (
                <>
                  <CheckCircle2 size={14} />
                  <span>Save Changes</span>
                </>
              )}
            </button>
          </div>
        </div>
      )}
    </Modal>

    {/* Share Trip Modal */}
    <Modal
      isOpen={Boolean(sharingTrip)}
      onClose={() => setSharingTrip(null)}
      title="Share Trip"
      size="md"
    >
      {sharingTrip && (
        <div className="space-y-5">
          <p className="text-xs text-slate-400">
            Choose which family members rode along on this trip. This trip will appear in their history too.
          </p>

          {familyMembers.length === 0 ? (
            <p className="text-xs text-slate-500">No family members available to share with.</p>
          ) : (
            <div className="space-y-2">
              {familyMembers
                .filter((m) => m.id.replace('person.', '').toLowerCase() !== currentUsername)
                .map((member) => {
                  const riderId = member.id.replace(/^(person|user)\./, '').toLowerCase();
                  const selected = shareSelection.includes(riderId);
                  return (
                    <label
                      key={member.id}
                      className={`flex items-center gap-3 p-3 rounded-xl border cursor-pointer transition-all ${
                        selected
                          ? 'bg-purple-500/10 border-purple-500/40'
                          : 'bg-white/[0.02] border-white/5 hover:border-white/15'
                      }`}
                    >
                      <input
                        type="checkbox"
                        checked={selected}
                        onChange={(e) => {
                          setShareSelection((prev) =>
                            e.target.checked ? [...prev, riderId] : prev.filter((id) => id !== riderId)
                          );
                        }}
                        className="h-4 w-4 shrink-0 accent-purple-500"
                      />
                      <div className="h-8 w-8 shrink-0 rounded-full bg-gradient-to-tr from-purple-600 to-indigo-600 flex items-center justify-center text-xs font-bold text-white">
                        {member.name.charAt(0).toUpperCase()}
                      </div>
                      <div className="min-w-0 break-words">
                        <p className="text-sm font-semibold text-slate-200">{member.name}</p>
                        <p className="text-xs text-slate-500">{member.zone}</p>
                      </div>
                    </label>
                  );
                })}
            </div>
          )}

          {/* Modal Actions */}
          <div className="flex items-center justify-end gap-3 pt-3 border-t border-white/10">
            <button
              type="button"
              onClick={() => setSharingTrip(null)}
              disabled={isSavingShare}
              className="max-sm:min-h-11 px-4 py-2 rounded-xl text-xs font-semibold text-slate-400 hover:text-white transition-all"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={handleSaveShare}
              disabled={isSavingShare}
              className="glass-button px-5 py-2 rounded-xl text-xs font-bold text-white bg-indigo-600 hover:bg-indigo-500 transition-all flex items-center gap-2 shadow-lg shadow-indigo-600/30"
            >
              {isSavingShare ? (
                <>
                  <RefreshCw size={14} className="animate-spin" />
                  <span>Saving...</span>
                </>
              ) : (
                <>
                  <Users size={14} />
                  <span>Save Sharing</span>
                </>
              )}
            </button>
          </div>
        </div>
      )}
    </Modal>

    {/* Trip Locations Map Modal */}
    <Modal
      isOpen={Boolean(tripLocations)}
      onClose={() => { setTripLocations(null); setTripLocationsPath([]); }}
      title={tripLocationsTitle || 'Trip Map'}
      size="lg"
    >
      {tripLocations && (
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-3 text-xs">
            <div className="bg-black/30 rounded-lg p-3">
              <div className="flex items-center gap-2 text-emerald-400 mb-1">
                <div className="w-2 h-2 rounded-full bg-emerald-400" />
                <span className="font-semibold uppercase text-xs">{tripLocations.start.name}</span>
              </div>
              {tripLocations.start.lat != null && tripLocations.start.lon != null ? (
                <p className="text-slate-400">{tripLocations.start.lat.toFixed(4)}, {tripLocations.start.lon.toFixed(4)}</p>
              ) : (
                <p className="text-slate-400">unknown</p>
              )}
            </div>
            <div className="bg-black/30 rounded-lg p-3">
              <div className="flex items-center gap-2 text-rose-400 mb-1">
                <div className="w-2 h-2 rounded-full bg-rose-400" />
                <span className="font-semibold uppercase text-xs">{tripLocations.end.name}</span>
              </div>
              {tripLocations.end.lat != null && tripLocations.end.lon != null ? (
                <p className="text-slate-400">{tripLocations.end.lat.toFixed(4)}, {tripLocations.end.lon.toFixed(4)}</p>
              ) : (
                <p className="text-slate-400">unknown</p>
              )}
            </div>
          </div>
          <TripLocationsMap
            start={tripLocations.start}
            end={tripLocations.end}
            path={tripLocationsPath}
          />
        </div>
      )}
    </Modal>
    </>
  );

  /**
   * The chosen person's card: Directions, their day and place alerts. Meet in
   * the middle lives in the phone sheet only; desktop has no meetup panel.
   */
  const renderPersonCard = (member: FamilyMemberStatus, withMeet: boolean) => (
    <PersonCard
      member={member}
      username={focusUsername}
      avatar={memberPeople.get(member.id)?.avatar}
      places={places}
      onClose={closeMember}
      onDirections={
        member.lat != null && member.lon != null
          ? () => openDirections({ name: member.name, lat: member.lat!, lon: member.lon! })
          : undefined
      }
      onMeet={withMeet ? () => openMeetup('person', focusUsername) : undefined}
    />
  );

  if (phone) {
    return (
      <div className="space-y-4">
        {/* The map owns the space between the app bar and the bottom bar. It is
            fixed so panning and zooming never scroll it, and the sheet rides
            above it instead of dimming it with a backdrop. */}
        <div
          ref={mapHostRef}
          className="wander-map-layer fixed inset-x-0 z-0"
          data-sheet-snap={sheetSnap}
          style={{ top: mapTop, bottom: 'var(--bottom-bar)' }}
          data-testid="wander-map-layer"
        >
          <LiveFamilyMap
            height="fill"
            compactAttribution
            bottomInset={navigation ? 0 : snapSheetHeightPx(sheetSnap)}
            focusUserId={familyMembers.find((m) => m.id === focusMember)?.name.toLowerCase() ?? null}
            zones={places}
            people={peopleDirectory}
            searchable
            onSaveSearchResult={integrations.homehub ? savePickAsPlace : undefined}
            onDirectionsTo={directionsToPick}
            routes={navigation ? [navigation.route] : directionsTo ? directions.data?.routes ?? null : null}
            selectedRoute={navigation ? 0 : chosenRoute}
            onSelectRoute={navigation ? undefined : setChosenRoute}
            followActive={Boolean(navigation)}
            followPosition={navFollowPosition}
            following={mapFollowing}
            onFollowingChange={setMapFollowing}
            routeDurationLabels={!navigation}
            meetupPlaces={meetupPlaces}
            selectedMeetup={selectedMeetup}
            onSelectMeetup={setSelectedMeetup}
            onSelectMember={navigation ? undefined : selectMemberFromMap}
          />
          {navigation && (
            <NavigationView
              route={navigation.route}
              destination={navigation.destination}
              mode={navigation.mode}
              position={navPosition}
              positionError={navError}
              onRouteChange={changeNavigationRoute}
              onEnd={endNavigation}
              following={mapFollowing}
              onRecentre={() => setMapFollowing(true)}
            />
          )}
        </div>

        {!navigation && (
        <SnapSheet
          snap={sheetSnap}
          onSnapChange={setSheetSnap}
          label="Wander family"
          testId="wander-sheet"
        >
          {meetup ? (
            <div className="pt-1">
              <MeetupPanel
                currentUsername={currentUsername}
                members={meetupMembers}
                focusUsername={meetup.focus ?? null}
                onClose={closeMeetup}
                onDirections={openDirectionsFromMeetup}
                onPlacesChange={setMeetupPlaces}
                selected={selectedMeetup}
                onSelect={setSelectedMeetup}
              />
            </div>
          ) : directionsTo ? (
            <div className="pt-1">{directionsPanel}</div>
          ) : showAllTrips ? (
            <div className="space-y-4">{tripsSection}</div>
          ) : focusCard ? (
            <div className="pt-1" data-testid="wander-sheet-person">
              {renderPersonCard(focusCard, true)}
            </div>
          ) : (
            <div className="space-y-4" data-testid="wander-sheet-family">
              {/* Tracking warnings sit at the top of the sheet, next to the map,
                  instead of pushing it below the fold. */}
              <SensorStatusBanner />
              {loadError && (
                <div
                  role="alert"
                  data-testid="wander-load-error"
                  className="bg-red-500/20 border border-red-500/30 rounded-xl p-3 text-red-400 text-sm flex items-center justify-between gap-3"
                >
                  <span>Could not load trips and family locations.</span>
                  <button
                    onClick={refreshAll}
                    className="underline text-xs shrink-0 min-h-11 pointer-coarse:min-h-11"
                  >
                    Retry
                  </button>
                </div>
              )}

              <div className="flex items-start justify-between gap-2 px-1">
                <div>
                  <h2 className="text-base font-bold text-slate-100">Family</h2>
                  <p className="text-xs text-slate-400">
                    {sharingCount} of {familyMembers.length} sharing
                  </p>
                </div>
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    data-testid="merge-nearby"
                    aria-pressed={mergeNearby}
                    onClick={() => setMergeNearby((on) => !on)}
                    title={mergeNearby ? 'Show everyone separately' : 'Merge people who are in the same place'}
                    className={`glass-button min-h-11 px-3 text-xs flex items-center gap-1.5 ${
                      mergeNearby ? 'ring-1 ring-purple-400/50 text-purple-200' : 'text-slate-400'
                    }`}
                  >
                    <Layers size={14} />
                    {mergeNearby ? 'Merged' : 'Merge nearby'}
                  </button>
                  <button
                    onClick={refreshAll}
                    disabled={isRefreshing}
                    aria-label="Refresh"
                    title="Refresh trips and locations"
                    className="glass-button flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-xl text-slate-300 hover:text-white"
                  >
                    <RefreshCw size={16} className={isRefreshing ? 'animate-spin text-purple-400' : ''} />
                  </button>
                </div>
              </div>

              {/* Meet in the middle opens the meetup sheet with only you picked. */}
              <button
                type="button"
                data-testid="meetup-open-family"
                onClick={() => openMeetup('family')}
                className="flex min-h-11 w-full items-center justify-center gap-2 rounded-xl bg-sky-500/15 text-sm font-semibold text-sky-200 ring-1 ring-sky-400/30 hover:bg-sky-500/25"
              >
                <Users size={16} />
                Meet in the middle
              </button>

              <SafetyButtons fill />

              {familyMembers.length === 0 ? (
                <div className="glass-panel rounded-2xl border border-white/5 p-4 text-center">
                  <p className="text-sm text-slate-400">No family presence entities reporting yet.</p>
                  <p className="mt-1 text-xs text-slate-500">
                    Location tracking starts automatically once family members share their GPS from the mobile app.
                  </p>
                </div>
              ) : (
                <div className="space-y-1" data-testid="family-member-list">
                  {mergeNearby
                    ? memberGroups.map((group) =>
                        group.members.length > 1 && !expandedGroups.includes(group.key)
                          ? renderMergedRow(group)
                          : group.members.map((member) => renderMemberRow(member)),
                      )
                    : familyMembers.map((member) => renderMemberRow(member))}
                </div>
              )}

              {placesVehicles}
              {statsRibbon}
              {tripsSection}
            </div>
          )}
        </SnapSheet>
        )}

        {modals}
      </div>
    );
  }

  return (
    <div data-testid="wander-page" className="space-y-6 max-w-7xl mx-auto pb-12">
      {/* A phone that stopped reporting must never look like "nobody moved". */}
      <SensorStatusBanner />

      {/* A failed fetch must not render as "no trips"; prefer a visible
          warning over a silent empty state. */}
      {loadError && (
        <div
          role="alert"
          data-testid="wander-load-error"
          className="bg-red-500/20 border border-red-500/30 rounded-xl p-3 text-red-400 text-sm flex items-center justify-between gap-3"
        >
          <span>Could not load trips and family locations.</span>
          <button
            onClick={refreshAll}
            className="underline text-xs shrink-0 min-h-11 pointer-coarse:min-h-11"
          >
            Retry
          </button>
        </div>
      )}

      {!showAllTrips && (<>
      {/* Page Header */}
      {/* On a phone: the title with Refresh at its right, the line under it,
          then On my way / Check in / SOS as one even row. From sm up the
          buttons sit at the right of the title. */}
      <div className="flex flex-col gap-4 glass-panel p-4 sm:p-6 rounded-2xl border border-white/10 shadow-xl sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 items-start gap-3">
          <div className="shrink-0 p-2.5 rounded-xl bg-purple-500/20 text-purple-400 border border-purple-500/30">
            <Compass size={24} />
          </div>
          <div className="min-w-0 flex-1 space-y-1">
            <h1 className="text-2xl sm:text-3xl font-bold bg-gradient-to-r from-purple-300 via-pink-300 to-indigo-300 bg-clip-text text-transparent">
              Wander
            </h1>
            <p className="text-sm text-slate-400">
              Family presence, places, and trips. Inspired by Elijah&apos;s journey in the wilderness (1 Kings 17:3-6). Steps and workouts live on Health.
            </p>
          </div>
          <button
            onClick={refreshAll}
            disabled={isRefreshing}
            aria-label="Refresh"
            title="Refresh trips and locations"
            className="glass-button sm:hidden shrink-0 flex min-h-11 min-w-11 items-center justify-center rounded-xl text-slate-300 hover:text-white"
          >
            <RefreshCw size={16} className={isRefreshing ? 'animate-spin text-purple-400' : ''} />
          </button>
        </div>

        <div className="flex min-w-0 flex-wrap items-center gap-2 sm:justify-end">
          <SafetyButtons fill />
          <button
            onClick={refreshAll}
            disabled={isRefreshing}
            title="Refresh trips and locations"
            className="glass-button hidden shrink-0 sm:flex items-center gap-2 px-3 min-h-11 text-xs font-semibold text-slate-300 hover:text-white rounded-xl"
          >
            <RefreshCw size={14} className={isRefreshing ? 'animate-spin text-purple-400' : ''} />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {/* Live Family Circle Members Section */}
      <div className="space-y-3 scroll-mt-4" ref={mapSectionRef}>
        <div className="flex items-center justify-between px-1">
          <h2 className="text-sm font-semibold text-slate-300 uppercase tracking-wider flex items-center gap-2">
            <Users size={16} className="text-purple-400" />
            Family Presence
          </h2>
          <button
            type="button"
            data-testid="merge-nearby"
            aria-pressed={mergeNearby}
            onClick={() => setMergeNearby((on) => !on)}
            title={mergeNearby ? 'Show everyone separately' : 'Merge people who are in the same place'}
            className={`glass-button min-h-11 sm:min-h-9 px-3 text-xs flex items-center gap-1.5 ${
              mergeNearby ? 'ring-1 ring-purple-400/50 text-purple-200' : 'text-slate-400'
            }`}
          >
            <Layers size={14} />
            {mergeNearby ? 'Merged' : 'Merge nearby'}
          </button>
        </div>

        {/* Live GPS map renders whenever anyone is sharing, independent of HA presence */}
        <LiveFamilyMap
          height={320}
          focusUserId={familyMembers.find((m) => m.id === focusMember)?.name.toLowerCase() ?? null}
          zones={places}
          people={peopleDirectory}
          searchable
          onSaveSearchResult={integrations.homehub ? savePickAsPlace : undefined}
          onDirectionsTo={directionsToPick}
          routes={directionsTo ? directions.data?.routes ?? null : null}
          selectedRoute={chosenRoute}
          onSelectRoute={setChosenRoute}
          meetupPlaces={meetupPlaces}
          selectedMeetup={selectedMeetup}
          onSelectMeetup={setSelectedMeetup}
          onSelectMember={selectMemberFromMap}
        />

        {focusCard && !directionsTo && (
          <div ref={personCardRef} data-testid="wander-person">{renderPersonCard(focusCard, false)}</div>
        )}

        {directionsPanel}

        {familyMembers.length === 0 ? (
          <div className="glass-panel p-6 rounded-2xl border border-white/5 text-center">
            <p className="text-sm text-slate-400">No family presence entities reporting yet.</p>
            <p className="text-xs text-slate-500 mt-1">Location tracking starts automatically once family members share their GPS from the mobile app.</p>
          </div>
        ) : (
          <>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
              {mergeNearby
                ? memberGroups.map((group) =>
                    group.members.length > 1 && !expandedGroups.includes(group.key)
                      ? renderMergedCard(group)
                      : group.members.map((member) => renderMemberCard(member)),
                  )
                : familyMembers.map((member) => renderMemberCard(member))}
            </div>
          </>
        )}

        {placesVehicles}

      </div>

      {statsRibbon}

      </>)}

      {tripsSection}

      {modals}

    </div>
  );
};

export default Wander;
