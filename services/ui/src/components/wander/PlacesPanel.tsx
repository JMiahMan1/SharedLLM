import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Crosshair, MapPin, Pencil, Plus, ShieldAlert, Trash2, X } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../services/api';
import { errorText } from '../../lib/errorText';
import { confirmDialog } from '../ui/confirmDialog';
import Toggle from '../ui/Toggle';
import type { SavedPlace, SavedPlaceInput, VisitSuggestion } from '../../types/api';
import { PLACE_KINDS, placeKind, placePinHtml } from '../../lib/avatarMarker';
import { PLACES_ADMIN_LINK } from '../../lib/homeSetup';
import { useIntegrations } from '../../hooks/useIntegrations';
import PlaceSearch from '../geo/PlaceSearch';

export interface PlaceSetting {
  id: string;
  name: string;
  important: boolean;
  notify: string[];
  /** The map icon chosen for it; absent or "" means automatic. */
  icon?: string;
}

export interface PlaceMember {
  username: string;
  name: string;
}

interface Props {
  places: PlaceSetting[];
  members: PlaceMember[];
  /** Whether the viewer may change the household places' settings
   *  (admins only; the server refuses everyone else). */
  canEdit: boolean;
  /** Called after a household place is saved, so the caller can reload. */
  onSaved: () => void;
  /** The signed-in person, so their own saved places can be edited. */
  currentUser: string;
  /** Admins may edit anyone's saved place. */
  isAdmin: boolean;
  /** A place picked elsewhere (the map's search) to start a new saved place from. */
  prefill?: { name: string; lat: number; lon: number } | null;
}

interface Draft {
  id?: string;
  name: string;
  lat: string;
  lon: string;
  radius: string;
  scope: 'family' | 'user';
  important: boolean;
  notify: string[];
  /** "" is automatic (from the name). */
  icon: string;
}

const EMPTY_DRAFT: Draft = {
  name: '',
  lat: '',
  lon: '',
  radius: '150',
  scope: 'user',
  important: false,
  notify: [],
  icon: '',
};

/**
 * The icon a place's pin wears on the family map: automatic (worked out from
 * its name) or one picked from the list, with the pin it gives shown beside.
 */
function IconPicker({ name, value, disabled, onChange }: { name: string; value: string; disabled?: boolean; onChange: (icon: string) => void }) {
  const kind = placeKind({ name, icon: value });
  return (
    <span className="flex min-w-0 items-center gap-2 text-xs text-slate-400">
      <span
        aria-hidden
        className="shrink-0 scale-75"
        // Static SVG from avatarMarker; the name in it is escaped there.
        dangerouslySetInnerHTML={{ __html: placePinHtml({ name, kind }) }}
      />
      <select
        aria-label={`Map icon for ${name || 'this place'}`}
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value)}
        className="glass-input min-h-11 min-w-0 max-w-full px-2 text-base"
      >
        <option value="">Automatic</option>
        {PLACE_KINDS.map((k) => (
          <option key={k.kind} value={k.kind}>
            {k.label}
          </option>
        ))}
      </select>
    </span>
  );
}

/** A saved place's owner may edit it; admins may edit any. */
function mayEdit(place: SavedPlace, currentUser: string, isAdmin: boolean): boolean {
  return isAdmin || place.owner.toLowerCase() === currentUser.toLowerCase();
}

function minutesLabel(seconds: number): string {
  const mins = Math.round(seconds / 60);
  return mins >= 60 ? `${Math.round(mins / 60)} h` : `${mins} min`;
}

/**
 * The family's places, all kept on the home hub (HomeHub), in two kinds.
 *
 * Home and the household's zones (a school, a grandparent's house) are drawn
 * by an admin on Devices > Rooms & places; an admin marks one important so
 * arriving or leaving becomes a family safety notice to the people picked, or
 * everyone who may see the person. Places saved here are added from Wander:
 * one shared family list plus each person's own private places, and whoever
 * adds one owns it. With no home hub there are no places at all.
 */
export default function PlacesPanel({ places, members, canEdit, onSaved, currentUser, isAdmin, prefill }: Props) {
  const queryClient = useQueryClient();
  const [saving, setSaving] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const formRef = useRef<HTMLDivElement | null>(null);

  // "Save as place" on the map's search pin opens a new place here, filled in.
  // Each pick is a new object, so each one opens the form once.
  const [appliedPrefill, setAppliedPrefill] = useState<Props['prefill']>(null);
  if (prefill && prefill !== appliedPrefill) {
    setAppliedPrefill(prefill);
    setDraft({ ...EMPTY_DRAFT, name: prefill.name, lat: prefill.lat.toFixed(5), lon: prefill.lon.toFixed(5) });
  }
  useEffect(() => {
    if (appliedPrefill) formRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }, [appliedPrefill]);

  const integrations = useIntegrations();
  const noHub = integrations.settled && !integrations.homehub;
  const savedQuery = useQuery<SavedPlace[]>({
    queryKey: ['saved-places'], queryFn: api.getSavedPlaces, enabled: integrations.homehub, retry: false,
  });
  const suggestionsQuery = useQuery<VisitSuggestion[]>({ queryKey: ['visit-suggestions'], queryFn: api.getVisitSuggestions });
  const savedPlaces = savedQuery.data ?? [];
  const suggestions = suggestionsQuery.data ?? [];

  const refreshSaved = () => void queryClient.invalidateQueries({ queryKey: ['saved-places'] });

  const saveZone = async (place: PlaceSetting, important: boolean, notify: string[], icon?: string) => {
    setSaving(place.id);
    try {
      await api.setPlaceSettings(place.id, { important, notify, ...(icon !== undefined ? { icon } : {}) });
      onSaved();
    } catch (err) {
      toast.error(errorText(err, `Could not save ${place.name}`));
    } finally {
      setSaving(null);
    }
  };

  const toggleMember = (place: PlaceSetting, username: string) => {
    const next = place.notify.includes(username)
      ? place.notify.filter((u) => u !== username)
      : [...place.notify, username];
    void saveZone(place, true, next);
  };

  const savePlace = useMutation({
    mutationFn: (payload: { id?: string; body: SavedPlaceInput }) =>
      payload.id ? api.updateSavedPlace(payload.id, payload.body) : api.addSavedPlace(payload.body),
    onSuccess: (place, payload) => {
      toast.success(payload.id ? `Saved ${place.name}` : `Added ${place.name}`);
      setDraft(null);
      refreshSaved();
      onSaved(); // the map's places, so a new icon shows at once
    },
    onError: (err) => toast.error(errorText(err, 'Could not save the place')),
  });

  const removePlace = useMutation({
    mutationFn: (place: SavedPlace) => api.deleteSavedPlace(place.id),
    onSuccess: () => {
      toast.success('Place removed');
      refreshSaved();
    },
    onError: (err) => toast.error(errorText(err, 'Could not remove the place')),
  });

  const dismiss = useMutation({
    mutationFn: (spot: VisitSuggestion) => api.dismissVisitSuggestion(spot.lat, spot.lon),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['visit-suggestions'] }),
    onError: (err) => toast.error(errorText(err, 'Could not dismiss that')),
  });

  const useMyLocation = () => {
    if (!navigator.geolocation) {
      toast.error('This device cannot share its location');
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => setDraft((d) => (d ? { ...d, lat: pos.coords.latitude.toFixed(5), lon: pos.coords.longitude.toFixed(5) } : d)),
      () => toast.error('Could not read your location'),
    );
  };

  const submitDraft = () => {
    if (!draft) return;
    const name = draft.name.trim();
    const lat = Number(draft.lat);
    const lon = Number(draft.lon);
    const radius = Number(draft.radius);
    if (!name) return toast.error('Give the place a name');
    if (!Number.isFinite(lat) || lat < -90 || lat > 90) return toast.error('Latitude must be between -90 and 90');
    if (!Number.isFinite(lon) || lon < -180 || lon > 180) return toast.error('Longitude must be between -180 and 180');
    const body: SavedPlaceInput = {
      name,
      lat,
      lon,
      radius: Number.isFinite(radius) ? radius : 150,
      scope: draft.scope,
      important: draft.important,
      notify: draft.important ? draft.notify : [],
      icon: draft.icon,
    };
    savePlace.mutate({ id: draft.id, body });
  };

  const toggleDraftMember = (username: string) =>
    setDraft((d) =>
      d ? { ...d, notify: d.notify.includes(username) ? d.notify.filter((u) => u !== username) : [...d.notify, username] } : d,
    );

  if (noHub) {
    return (
      <div id="wander-places" className="glass-panel scroll-mt-4 space-y-2 rounded-2xl border border-white/5 p-4" data-testid="places-panel">
        <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-200">
          <MapPin size={15} className="text-purple-400" /> Places
        </h3>
        <p className="text-xs text-slate-400" data-testid="places-need-hub">
          Places live on the home hub, which is not connected, so there are none to show.{' '}
          {isAdmin ? (
            <Link to="/identity" className="inline-flex min-h-11 items-center text-purple-300 underline">Connect HomeHub in Accounts &amp; Integrations</Link>
          ) : (
            'Ask an admin to connect it.'
          )}
        </p>
      </div>
    );
  }

  const showPanel = places.length > 0 || savedPlaces.length > 0 || suggestions.length > 0 || draft !== null;
  if (!showPanel) return null;

  const notifyPicker = (on: boolean, notify: string[], disabled: boolean, toggle: (u: string) => void) => (
    <div className="flex flex-wrap items-center gap-2 pb-1">
      <span className="text-xs text-slate-500">{notify.length === 0 ? 'Alerts go to everyone. Or only:' : 'Alerts go to:'}</span>
      {members.map((m) => {
        const on2 = notify.includes(m.username);
        return (
          <button
            key={m.username}
            type="button"
            aria-pressed={on2}
            disabled={disabled || !on}
            onClick={() => toggle(m.username)}
            className={`min-h-11 rounded-full border px-3 text-base transition ${
              on2 ? 'border-purple-400/60 bg-purple-500/20 text-purple-100' : 'border-white/10 text-slate-400 hover:text-slate-200'
            }`}
          >
            {m.name}
          </button>
        );
      })}
    </div>
  );

  return (
    <div id="wander-places" className="glass-panel scroll-mt-4 space-y-4 rounded-2xl border border-white/5 p-4" data-testid="places-panel">
      <div>
        <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-200">
          <MapPin size={15} className="text-purple-400" /> Places
        </h3>
        <p className="mt-1 text-xs text-slate-500" data-testid="places-help">
          {canEdit ? (
            <>
              Mark a place important to get a safety alert when someone arrives or leaves. Home and the household&apos;s
              zones are drawn on{' '}
              <Link to={PLACES_ADMIN_LINK} className="inline-flex min-h-11 items-center text-purple-300 underline">Devices &gt; Rooms &amp; places</Link>;
              the ones you add here are yours, shared with the family or just for you.
            </>
          ) : (
            'Arriving at or leaving an important place sends a safety alert. You can add your own places here, shared with the family or just for you.'
          )}
        </p>
      </div>

      {places.length > 0 && (
        <ul className="divide-y divide-white/5">
          {places.map((place) => (
            <li key={place.id} className="py-2" data-testid={`place-${place.id}`}>
              <div className="flex min-h-11 flex-wrap items-center justify-between gap-x-3 gap-y-1">
                <span className="flex min-w-0 grow basis-[11em] items-center gap-2 text-sm text-slate-200">
                  {place.important && <ShieldAlert size={14} className="shrink-0 text-amber-300" />}
                  <span className="min-w-0 break-words [overflow-wrap:anywhere]">{place.name}</span>
                </span>
                {canEdit ? (
                  <span className="flex flex-wrap items-center justify-end gap-2 text-xs text-slate-400">
                    <IconPicker
                      name={place.name}
                      value={place.icon && PLACE_KINDS.some((k) => k.kind === place.icon) ? place.icon : ''}
                      disabled={saving === place.id}
                      onChange={(icon) => void saveZone(place, place.important, place.notify, icon)}
                    />
                    Important
                    <Toggle
                      checked={place.important}
                      disabled={saving === place.id}
                      ariaLabel={`${place.name} is important`}
                      onChange={(next) => void saveZone(place, next, next ? place.notify : [])}
                    />
                  </span>
                ) : (
                  place.important && <span className="text-xs text-amber-300">Important</span>
                )}
              </div>
              {!canEdit && place.important && (
                <p className="pb-1 text-xs text-slate-500">
                  Alerts go to{' '}
                  {place.notify.length === 0
                    ? 'everyone'
                    : place.notify.map((u) => members.find((m) => m.username === u)?.name ?? u).join(', ')}
                  .
                </p>
              )}
              {canEdit && place.important && members.length > 0 &&
                notifyPicker(true, place.notify, saving === place.id, (u) => toggleMember(place, u))}
            </li>
          ))}
        </ul>
      )}

      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">Saved places</h4>
          <button
            type="button"
            data-testid="add-place"
            onClick={() => setDraft({ ...EMPTY_DRAFT })}
            className="glass-button flex min-h-11 items-center gap-1.5 px-3 text-xs text-slate-300"
          >
            <Plus size={14} /> Add place
          </button>
        </div>

        {savedPlaces.length === 0 && !draft && <p className="text-xs text-slate-500">No places saved yet.</p>}

        <ul className="divide-y divide-white/5">
          {savedPlaces.map((place) => {
            const editable = mayEdit(place, currentUser, isAdmin);
            return (
              <li key={place.id} className="py-2" data-testid={`saved-place-${place.id}`}>
                <div className="flex min-h-11 flex-wrap items-center justify-between gap-x-3 gap-y-1">
                  <span className="flex min-w-0 grow basis-[11em] flex-wrap items-center gap-x-2 gap-y-1 text-sm text-slate-200">
                    {place.important && <ShieldAlert size={14} className="shrink-0 text-amber-300" />}
                    <span className="min-w-0 break-words [overflow-wrap:anywhere]">{place.name}</span>
                    <span className="shrink-0 rounded-full border border-white/10 px-2 py-0.5 text-xs uppercase text-slate-400">
                      {place.scope === 'family' ? 'Family' : 'Private'}
                    </span>
                  </span>
                  {editable && (
                    <span className="flex shrink-0 items-center gap-1">
                      <button
                        type="button"
                        aria-label={`Edit ${place.name}`}
                        onClick={() =>
                          setDraft({
                            id: place.id,
                            name: place.name,
                            lat: String(place.lat),
                            lon: String(place.lon),
                            radius: String(place.radius),
                            scope: place.scope,
                            important: place.important,
                            notify: place.notify,
                            icon: place.icon ?? '',
                          })
                        }
                        className="glass-button flex h-11 w-11 items-center justify-center p-0 text-slate-300"
                      >
                        <Pencil size={14} />
                      </button>
                      <button
                        type="button"
                        aria-label={`Remove ${place.name}`}
                        onClick={async () => {
                          if (await confirmDialog({ title: `Remove ${place.name}?`, body: 'It will no longer send arrival alerts.' })) {
                            removePlace.mutate(place);
                          }
                        }}
                        className="glass-button flex h-11 w-11 items-center justify-center p-0 text-rose-300"
                      >
                        <Trash2 size={14} />
                      </button>
                    </span>
                  )}
                </div>
                {place.important && (
                  <p className="pb-1 text-xs text-slate-500">
                    Alerts go to{' '}
                    {place.notify.length === 0
                      ? 'everyone'
                      : place.notify.map((u) => members.find((m) => m.username === u)?.name ?? u).join(', ')}
                    .
                  </p>
                )}
              </li>
            );
          })}
        </ul>

        {draft && (
          <div ref={formRef} className="space-y-2 rounded-xl border border-white/10 p-3" data-testid="place-form">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-300">{draft.id ? 'Edit place' : 'New place'}</span>
              <button type="button" aria-label="Close" onClick={() => setDraft(null)} className="flex items-center justify-center text-slate-400 hover:text-slate-200 max-sm:-my-3 max-sm:min-h-11 max-sm:min-w-11">
                <X size={14} />
              </button>
            </div>
            <input
              aria-label="Place name"
              value={draft.name}
              onChange={(e) => setDraft({ ...draft, name: e.target.value })}
              placeholder="Place name"
              className="glass-input min-h-11 w-full min-w-[14em] px-2 py-1.5 text-base"
            />
            <PlaceSearch
              label="Find the place's address"
              placeholder="Find an address or business"
              onPick={(pick) =>
                setDraft((d) =>
                  d ? { ...d, name: d.name.trim() ? d.name : pick.name, lat: pick.lat.toFixed(5), lon: pick.lon.toFixed(5) } : d,
                )
              }
            />
            <div className="flex flex-wrap items-center gap-2">
              <input
                aria-label="Latitude"
                value={draft.lat}
                onChange={(e) => setDraft({ ...draft, lat: e.target.value })}
                placeholder="Latitude"
                className="glass-input min-h-11 w-full min-w-0 flex-1 px-2 py-1.5 text-base min-w-24 sm:w-32"
              />
              <input
                aria-label="Longitude"
                value={draft.lon}
                onChange={(e) => setDraft({ ...draft, lon: e.target.value })}
                placeholder="Longitude"
                className="glass-input min-h-11 w-full min-w-0 flex-1 px-2 py-1.5 text-base min-w-24 sm:w-32"
              />
              <button type="button" onClick={useMyLocation} className="glass-button flex min-h-11 items-center gap-1.5 px-2 text-xs text-slate-300">
                <Crosshair size={13} /> Use mine
              </button>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <input
                aria-label="Radius in metres"
                value={draft.radius}
                onChange={(e) => setDraft({ ...draft, radius: e.target.value })}
                placeholder="Radius (m)"
                className="glass-input min-h-11 w-[7em] px-2 py-1.5 text-base"
              />
              <div className="flex items-center gap-1 text-xs text-slate-400">
                {(['user', 'family'] as const).map((scope) => (
                  <button
                    key={scope}
                    type="button"
                    aria-pressed={draft.scope === scope}
                    onClick={() => setDraft({ ...draft, scope })}
                    className={`min-h-11 rounded-full border px-3 text-base ${
                      draft.scope === scope
                        ? 'border-purple-400/60 bg-purple-500/20 text-purple-100'
                        : 'border-white/10 text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    {scope === 'family' ? 'Whole family' : 'Just me'}
                  </button>
                ))}
              </div>
              <span className="flex items-center gap-2 text-xs text-slate-400">
                Important
                <Toggle
                  checked={draft.important}
                  ariaLabel="New place is important"
                  onChange={(next) => setDraft({ ...draft, important: next, notify: next ? draft.notify : [] })}
                />
              </span>
            </div>
            {draft.important && members.length > 0 && notifyPicker(true, draft.notify, false, toggleDraftMember)}
            <IconPicker name={draft.name} value={draft.icon} onChange={(icon) => setDraft({ ...draft, icon })} />
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={submitDraft}
                disabled={savePlace.isPending}
                className="glass-button min-h-11 px-3 text-xs text-emerald-200 disabled:opacity-60"
              >
                {draft.id ? 'Save place' : 'Add place'}
              </button>
              <button type="button" onClick={() => setDraft(null)} className="glass-button min-h-11 px-3 text-xs text-slate-400">
                Cancel
              </button>
            </div>
          </div>
        )}
      </div>

      {suggestions.length > 0 && (
        <div className="space-y-2" data-testid="visit-suggestions">
          <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">Places you keep visiting</h4>
          <ul className="space-y-2">
            {suggestions.map((spot) => (
              <li
                key={`${spot.lat},${spot.lon}`}
                data-testid={`visit-suggestion-${spot.lat},${spot.lon}`}
                className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/10 p-3"
              >
                <span className="min-w-0 text-xs text-slate-300">
                  <span className="font-medium text-slate-200">{spot.place}</span>
                  <span className="text-slate-500">
                    {' '}
                    - {spot.count} visits, about {minutesLabel(spot.total_s / Math.max(1, spot.count))} each.
                  </span>
                </span>
                <span className="flex shrink-0 items-center gap-2">
                  <button
                    type="button"
                    onClick={() =>
                      setDraft({
                        ...EMPTY_DRAFT,
                        name: spot.place,
                        lat: spot.lat.toFixed(5),
                        lon: spot.lon.toFixed(5),
                        // A spot you keep going back to is the sort of place you
                        // want alerts from, so start with Important on.
                        important: true,
                      })
                    }
                    className="glass-button min-h-11 px-3 text-xs text-emerald-200"
                  >
                    Add as a place
                  </button>
                  <button
                    type="button"
                    aria-label={`Not a place: ${spot.place}`}
                    onClick={() => dismiss.mutate(spot)}
                    className="glass-button min-h-11 px-3 text-xs text-slate-400"
                  >
                    Not a place
                  </button>
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
