import { useState, type FC } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CloudRain, Send, Trash2 } from 'lucide-react';
import toast from 'react-hot-toast';
import type { SavedPlace, UserProfile } from '../../types/api';
import { api } from '../../services/api';
import { useIntegrations } from '../../hooks/useIntegrations';
import { PLACES_ADMIN_LINK } from '../../lib/homeSetup';
import EntitySearchDropdown from '../ui/EntitySearchDropdown';
import HelpTooltip from '../ui/HelpTooltip';
import { confirmDialog } from '../ui/confirmDialog';
import {
  WEATHER_CONDITION_FIELDS,
  WEATHER_KINDS,
  WEATHER_ROLES,
  conditionOps,
  loadWeatherSettings,
  newReminderId,
  parseLocation,
  removeReminder,
  saveWeatherPlace,
  saveWeatherReminders,
  unitSuffix,
  upsertReminder,
  type WeatherAction,
  type WeatherCondition,
  type WeatherConditionField,
  type WeatherLocation,
  type WeatherRecipientRole,
  type WeatherReminder,
  type WeatherReminderKind,
  type WeatherSettings,
  type WeatherUnits,
} from '../../lib/weather';

/**
 * Admin: where the household forecast is for, and the weather reminders that
 * go to phones ("Cover the hay" when rain is likely, "Drip the taps" before a
 * freeze). Each reminder picks its weather and conditions, who hears it (people
 * or roles), its message, lead time and quiet hours, and what it may do on a
 * device or the garden's watering. The forecast is Open-Meteo's
 * (docs/WEATHER.md).
 */

const KINDS = Object.keys(WEATHER_KINDS) as WeatherReminderKind[];
const QUERY_KEY = ['weather-settings'];

type Draft = {
  id: string;
  kind: WeatherReminderKind;
  title: string;
  note: string;
  hours: string;
  threshold: string;
  place: string;
  people: string[];
  roles: WeatherRecipientRole[];
  enabled: boolean;
  notify: boolean;
  leadTime: string;
  whenStarted: boolean;
  priority: string;
  quietHours: boolean;
  acknowledge: boolean;
  followupOn: boolean;
  followupHours: string;
  followupTitle: string;
  followupNote: string;
  conditionMatch: 'all' | 'any';
  conditions: WeatherCondition[];
  warningEvent: string;
  warningSeverity: string;
  /** One Home Assistant action, e.g. cover.close_cover on cover.barn_door. */
  haService: string;
  haEntity: string;
  haIfEntity: string;
  haIfState: string;
  haIfFresh: string;
  pauseGarden: boolean;
  pauseHours: string;
  pauseReason: string;
  /** Other actions on the rule (calls to services), kept as they are. */
  otherActions: WeatherAction[];
};

const emptyDraft = (): Draft => ({
  id: '', kind: 'rain', title: '', note: '', hours: '', threshold: '', place: 'home', people: [], roles: [],
  enabled: true, notify: true, leadTime: '', whenStarted: false, priority: '', quietHours: false,
  acknowledge: false, followupOn: false, followupHours: '3', followupTitle: '', followupNote: '',
  conditionMatch: 'all', conditions: [], warningEvent: '', warningSeverity: '', haService: '', haEntity: '', haIfEntity: '', haIfState: '',
  haIfFresh: '', pauseGarden: false, pauseHours: '24', pauseReason: '', otherActions: [],
});

const actionLabel = (a: WeatherAction) => {
  if (a.type === 'garden_pause') {
    return `pauses watering for ${a.hours ?? 24} h`;
  }
  if (a.type === 'ha_service') {
    return `runs ${a.service}${a.entity_id ? ` on ${a.entity_id}` : ''}${
      a.if ? ` only if ${a.if.entity_id ?? 'it'} says ${a.if.state ?? 'anything'}` : ''}`;
  }
  return `calls ${a.service}${a.path}`;
};

const placeKey = (loc: WeatherLocation | null | undefined) =>
  loc ? `${loc.latitude.toFixed(4)},${loc.longitude.toFixed(4)}` : 'home';

/**
 * The disabled examples an admin can add and then turn On. They are never
 * saved until added; each says what it is for.
 */
const EXAMPLE_RULES: WeatherReminder[] = [
  {
    id: 'example-hay', kind: 'rain', title: 'Cover the hay before rain',
    note: 'Cover the hay before it rains: about {amount} {precip_unit} from {start_time} ({chance}% chance).',
    people: [], roles: ['everyone'], threshold: 60, lead_time: 3, acknowledge: true,
    followup: { hours: 3, title: 'Did you cover the hay?', note: 'The rain is here. Cover the hay if you have not.' },
    enabled: false,
  },
  {
    id: 'example-yard', kind: 'thunderstorm', title: 'Check the yard for loose items',
    note: 'Thunderstorms from {start_time} with gusts to {gust} {wind_unit}. Bring in anything that could blow away.',
    people: [], roles: ['everyone'], lead_time: 2, acknowledge: true,
    conditions: { match: 'all', items: [{ field: 'gust', op: '>=', value: 30 }] },
    enabled: false,
  },
  {
    id: 'example-watering', kind: 'rain', title: 'Pause watering when rain is coming',
    note: 'Rain is coming, so I paused the garden watering for a day.',
    people: [], roles: ['everyone'], threshold: 50, lead_time: 6,
    actions: [{ type: 'garden_pause', hours: 24, reason: 'Rain is coming' }],
    enabled: false,
  },
  {
    id: 'example-garage', kind: 'combined', title: 'Close the garage when it is windy and rainy',
    note: 'It is windy and rainy, so I am closing the garage.',
    people: [], roles: ['everyone'],
    conditions: { match: 'all', items: [{ field: 'gust', op: '>=', value: 25 }, { field: 'chance', op: '>=', value: 60 }] },
    actions: [{
      type: 'ha_service', service: 'cover.close_cover', entity_id: 'cover.garage_door',
      if: { entity_id: 'cover.garage_door', state: 'open', fresh_s: 900 },
    }],
    enabled: false,
  },
];

/**
 * Where the forecast is for, and its units; starts from the saved values. With a home hub the forecast is
 * for Home (one home location, moved on Devices > Rooms & places), so only the units are chosen here; the
 * latitude and longitude below are the home only on a setup with no hub.
 */
const ForecastPlaceForm: FC<{
  initial: WeatherSettings;
  saving: boolean;
  onSave: (location: WeatherLocation | null, units: WeatherUnits) => void;
}> = ({ initial, saving, onSave }) => {
  const [locName, setLocName] = useState(initial.location?.name ?? '');
  const [lat, setLat] = useState(initial.location ? String(initial.location.latitude) : '');
  const [lon, setLon] = useState(initial.location ? String(initial.location.longitude) : '');
  const [units, setUnits] = useState<WeatherUnits>(initial.units);
  const { anyHub } = useIntegrations();

  const fillFromDevice = () => {
    if (!navigator.geolocation) {
      toast.error('This device cannot share its location');
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setLat(pos.coords.latitude.toFixed(4));
        setLon(pos.coords.longitude.toFixed(4));
      },
      () => toast.error('Could not read this device\'s location'),
      { timeout: 10000 },
    );
  };

  const saveLocation = () => {
    if (anyHub) {
      onSave(initial.location ?? null, units);
      return;
    }
    if (!lat.trim() && !lon.trim()) {
      onSave(null, units);
      return;
    }
    const location = parseLocation({ name: locName, latitude: lat, longitude: lon });
    if (!location) {
      toast.error('Latitude must be -90 to 90 and longitude -180 to 180');
      return;
    }
    onSave(location, units);
  };

  return (
    <fieldset className="mb-6 rounded-xl border border-white/5 bg-black/20 p-3">
      <legend className="px-1 text-xs font-semibold text-slate-300">Forecast location and units</legend>
      {anyHub ? (
        <p className="mb-3 text-xs text-slate-400" data-testid="forecast-is-home">
          The forecast is for Home, the home hub&apos;s location. Move it on{' '}
          <Link to={PLACES_ADMIN_LINK} className="inline-flex min-h-11 items-center text-purple-300 underline">Devices &gt; Rooms &amp; places</Link>.
        </p>
      ) : (
        <p className="mb-3 text-xs text-slate-500">
          With no home hub, this is the home location (the forecast, and the time zone when it is derived from it).
        </p>
      )}
      {!anyHub && (
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,1fr)_120px_120px_auto]">
        <input
          value={locName}
          onChange={(e) => setLocName(e.target.value)}
          placeholder="Name (Home)"
          aria-label="Forecast location name"
          className="glass-input text-base bg-black/30"
        />
        <input
          value={lat}
          onChange={(e) => setLat(e.target.value)}
          inputMode="decimal"
          placeholder="Latitude"
          aria-label="Forecast latitude"
          className="glass-input text-base bg-black/30"
        />
        <input
          value={lon}
          onChange={(e) => setLon(e.target.value)}
          inputMode="decimal"
          placeholder="Longitude"
          aria-label="Forecast longitude"
          className="glass-input text-base bg-black/30"
        />
        <button
          type="button"
          onClick={fillFromDevice}
          className="glass-button px-3 py-2 text-xs font-black uppercase tracking-widest pointer-coarse:min-h-11"
        >
          Use mine
        </button>
      </div>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <label className="flex items-center gap-2 text-xs text-slate-400">
          Units
          <select
            value={units}
            onChange={(e) => setUnits(e.target.value as WeatherUnits)}
            aria-label="Weather units"
            className="glass-input text-base bg-black/30"
          >
            <option value="imperial">°F, mph, inches</option>
            <option value="metric">°C, km/h, mm</option>
          </select>
        </label>
        <button
          type="button"
          disabled={saving}
          onClick={saveLocation}
          className="glass-button px-4 py-2 text-xs font-black uppercase tracking-widest disabled:opacity-40 pointer-coarse:min-h-11"
        >
          {anyHub ? 'Save units' : 'Save location'}
        </button>
      </div>
    </fieldset>
  );
};

export const WeatherRemindersPanel: FC<{ users: UserProfile[] }> = ({ users }) => {
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<Draft>(emptyDraft);

  const { data, isPending, error } = useQuery<WeatherSettings>({ queryKey: QUERY_KEY, queryFn: loadWeatherSettings });
  const { data: places = [] } = useQuery<SavedPlace[]>({ queryKey: ['saved-places'], queryFn: api.getSavedPlaces });
  const reminders = data?.reminders ?? [];
  // Thresholds are in the saved units (what the server compares against).
  const units: WeatherUnits = data?.units ?? 'imperial';
  const family = users.filter((u) => !u.is_system_default && !u.is_household);
  const info = WEATHER_KINDS[draft.kind];

  const placeOptions: { key: string; label: string; location: WeatherLocation | null }[] = [
    { key: 'home', label: 'Home (the forecast location)', location: null },
    ...places.map((p) => {
      const location = { name: p.name, latitude: p.lat, longitude: p.lon };
      return { key: placeKey(location), label: p.name, location };
    }),
  ];
  // A rule's place that is no longer (or never was) a saved place stays
  // choosable, so editing the rule does not quietly move it to Home.
  for (const r of reminders) {
    if (r.location && !placeOptions.some((o) => o.key === placeKey(r.location))) {
      placeOptions.push({ key: placeKey(r.location), label: r.location.name ?? 'Custom place', location: r.location });
    }
  }

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: QUERY_KEY });
    queryClient.invalidateQueries({ queryKey: ['weather'] });
  };

  const saveRules = useMutation({
    mutationFn: (next: WeatherReminder[]) => saveWeatherReminders(next, units),
    onSuccess: invalidate,
    onError: (err: unknown) => toast.error(err instanceof Error ? err.message : 'Failed to save weather reminders'),
  });

  const savePlace = useMutation({
    mutationFn: ({ location, unitSystem }: { location: WeatherLocation | null; unitSystem: WeatherUnits }) =>
      saveWeatherPlace(location, unitSystem, reminders, units),
    onSuccess: () => {
      invalidate();
      toast.success('Forecast location saved');
    },
    onError: (err: unknown) => toast.error(err instanceof Error ? err.message : 'Failed to save the forecast location'),
  });

  const test = useMutation({
    mutationFn: (rule: WeatherReminder) => api.testWeatherReminder(rule),
    onSuccess: (res) =>
      res.sent ? toast.success(`Sent to your phone: ${res.body}`) : toast.error('The notice was not delivered'),
    onError: (err: unknown) => toast.error(err instanceof Error ? err.message : 'Test failed'),
  });

  const toRule = (d: Draft): WeatherReminder => {
    const actions: WeatherAction[] = [];
    if (d.haService.trim()) {
      const service = d.haService.trim().toLowerCase();
      const action: Extract<WeatherAction, { type: 'ha_service' }> = { type: 'ha_service', service };
      if (d.haEntity.trim()) action.entity_id = d.haEntity.trim();
      const condEntity = d.haIfEntity.trim() || d.haEntity.trim();
      const condState = d.haIfState.trim().toLowerCase();
      const fresh = d.haIfFresh === '' ? NaN : Number(d.haIfFresh) * 60;
      if (condEntity || condState || Number.isFinite(fresh)) {
        action.if = {
          ...(condEntity ? { entity_id: condEntity } : {}),
          ...(condState ? { state: condState } : {}),
          ...(Number.isFinite(fresh) ? { fresh_s: Math.max(60, fresh) } : {}),
        };
      }
      actions.push(action);
    }
    if (d.pauseGarden) {
      const action: Extract<WeatherAction, { type: 'garden_pause' }> = { type: 'garden_pause', hours: Number(d.pauseHours) || 24 };
      if (d.pauseReason.trim()) action.reason = d.pauseReason.trim();
      actions.push(action);
    }
    actions.push(...d.otherActions);
    return {
      id: d.id || newReminderId(),
      kind: d.kind,
      title: d.title,
      note: d.note,
      people: d.people,
      roles: d.roles,
      hours: d.hours ? Number(d.hours) : undefined,
      threshold: d.threshold ? Number(d.threshold) : undefined,
      location: placeOptions.find((o) => o.key === d.place)?.location ?? null,
      enabled: d.enabled,
      notify: d.notify,
      actions,
      conditions: d.conditions.length ? { match: d.conditionMatch, items: d.conditions } : undefined,
      warning_event: d.warningEvent.trim() || undefined,
      warning_severity: d.warningSeverity.trim() || undefined,
      lead_time: d.leadTime === '' ? undefined : Number(d.leadTime),
      when_started: d.whenStarted || undefined,
      priority: d.priority === '' ? undefined : Number(d.priority),
      quiet_hours: d.quietHours || undefined,
      acknowledge: d.acknowledge || undefined,
      followup: d.followupOn
        ? {
          hours: Number(d.followupHours) || 3,
          ...(d.followupTitle.trim() ? { title: d.followupTitle.trim() } : {}),
          ...(d.followupNote.trim() ? { note: d.followupNote.trim() } : {}),
        }
        : undefined,
    };
  };

  const submit = () => {
    if (draft.haService.trim() && !/^[a-z_]+\.[a-z0-9_]+$/.test(draft.haService.trim().toLowerCase())) {
      toast.error('A home hub action looks like cover.close_cover');
      return;
    }
    if (draft.kind === 'combined' && !draft.conditions.length) {
      toast.error('A combined reminder needs at least one condition');
      return;
    }
    if (!draft.notify && !draft.haService.trim() && !draft.pauseGarden && !draft.otherActions.length) {
      toast.error('Turn on the notice or add an action, or the reminder does nothing');
      return;
    }
    const rule = toRule(draft);
    saveRules.mutate(upsertReminder(reminders, rule), {
      onSuccess: () => {
        toast.success(`"${rule.title || info.title}" saved`);
        setDraft(emptyDraft());
      },
    });
  };

  const edit = (rule: WeatherReminder) => {
    const ha = (rule.actions ?? []).find((a) => a.type === 'ha_service');
    const pause = (rule.actions ?? []).find((a) => a.type === 'garden_pause');
    setDraft({
      id: rule.id,
      kind: rule.kind,
      title: rule.title,
      note: rule.note ?? '',
      hours: rule.hours ? String(rule.hours) : '',
      threshold: rule.threshold !== undefined ? String(rule.threshold) : '',
      place: placeKey(rule.location),
      people: rule.people,
      roles: rule.roles ?? [],
      enabled: rule.enabled !== false,
      notify: rule.notify !== false,
      leadTime: rule.lead_time !== undefined ? String(rule.lead_time) : '',
      whenStarted: rule.when_started === true,
      priority: rule.priority !== undefined ? String(rule.priority) : '',
      quietHours: rule.quiet_hours === true,
      acknowledge: rule.acknowledge === true,
      followupOn: Boolean(rule.followup),
      followupHours: String(rule.followup?.hours ?? 3),
      followupTitle: rule.followup?.title ?? '',
      followupNote: rule.followup?.note ?? '',
      conditionMatch: rule.conditions?.match ?? 'all',
      conditions: rule.conditions?.items ?? [],
      warningEvent: rule.warning_event ?? '',
      warningSeverity: rule.warning_severity ?? '',
      haService: ha?.type === 'ha_service' ? ha.service : '',
      haEntity: ha?.type === 'ha_service' ? ha.entity_id ?? '' : '',
      haIfEntity: ha?.type === 'ha_service' ? ha.if?.entity_id ?? '' : '',
      haIfState: ha?.type === 'ha_service' ? ha.if?.state ?? '' : '',
      haIfFresh: ha?.type === 'ha_service' && ha.if?.fresh_s !== undefined ? String(Math.round(ha.if.fresh_s / 60)) : '',
      pauseGarden: Boolean(pause),
      pauseHours: pause?.type === 'garden_pause' ? String(pause.hours ?? 24) : '24',
      pauseReason: pause?.type === 'garden_pause' ? pause.reason ?? '' : '',
      otherActions: (rule.actions ?? []).filter((a) => a !== ha && a !== pause),
    });
  };

  const togglePerson = (username: string) =>
    setDraft((d) => ({
      ...d,
      people: d.people.includes(username) ? d.people.filter((p) => p !== username) : [...d.people, username],
    }));

  const toggleRole = (role: WeatherRecipientRole) =>
    setDraft((d) => ({
      ...d,
      roles: d.roles.includes(role) ? d.roles.filter((r) => r !== role) : [...d.roles, role],
    }));

  const setCondition = (index: number, patch: Partial<WeatherCondition>) =>
    setDraft((d) => ({
      ...d,
      conditions: d.conditions.map((c, i) => (i === index ? { ...c, ...patch } : c)),
    }));

  const addExample = (example: WeatherReminder) => {
    if (reminders.some((r) => r.id === example.id)) {
      toast.error('That example is already in your list');
      return;
    }
    saveRules.mutate(upsertReminder(reminders, { ...example, people: [], roles: example.roles ?? [] }), {
      onSuccess: () => toast.success(`Added "${example.title}". Turn it On when you are ready.`),
    });
  };

  const placeName = (rule: WeatherReminder) => rule.location?.name ?? (rule.location ? 'Custom place' : 'Home');
  const suffix = unitSuffix(info.measure, units);
  const missingExamples = EXAMPLE_RULES.filter((e) => !reminders.some((r) => r.id === e.id));

  return (
    <section className="glass-panel min-w-0 overflow-hidden p-4 sm:p-6" data-testid="weather-reminders">
      <div className="mb-6 flex items-center justify-between gap-3">
        <div>
          <h3 className="flex items-center gap-3 text-xl font-bold text-white">
            <CloudRain size={20} className="text-sky-300" />
            Weather reminders
          </h3>
          <p className="mt-1 text-sm text-slate-400">
            Forecasts from Open-Meteo. Pick the weather and conditions that should reach someone&apos;s phone,
            who hears it, and what it may do around the house.
          </p>
        </div>
        <HelpTooltip docName="WEATHER.md" sectionTitle="## Weather reminders" label="Weather reminders" />
      </div>

      {data && (
        <ForecastPlaceForm
          key={`${placeKey(data.location)}:${data.location?.name ?? ''}:${data.units}`}
          initial={data}
          saving={savePlace.isPending}
          onSave={(location, unitSystem) => savePlace.mutate({ location, unitSystem })}
        />
      )}

      <div className="mb-3 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-[200px_minmax(0,1fr)_minmax(0,1fr)]">
        <select
          value={draft.kind}
          aria-label="Weather reminder kind"
          onChange={(e) => setDraft((d) => ({ ...d, kind: e.target.value as WeatherReminderKind, threshold: '', hours: '' }))}
          className="glass-input text-base bg-black/30"
        >
          {KINDS.map((key) => (
            <option key={key} value={key}>{WEATHER_KINDS[key].label}</option>
          ))}
        </select>
        <input
          value={draft.title}
          onChange={(e) => setDraft((d) => ({ ...d, title: e.target.value }))}
          placeholder={`Title (${info.title}), e.g. Cover the hay`}
          aria-label="Weather reminder title"
          maxLength={80}
          className="glass-input text-base bg-black/30"
        />
        <input
          value={draft.note}
          onChange={(e) => setDraft((d) => ({ ...d, note: e.target.value }))}
          placeholder="Message (optional), e.g. Cover the hay by {start_time}"
          aria-label="Weather reminder note"
          maxLength={200}
          className="glass-input text-base bg-black/30"
        />
      </div>
      <p className="mb-1 text-xs text-slate-500">{info.hint}</p>
      <p className="mb-3 text-xs text-slate-500">
        A message with {'{start_time}'}, {'{amount}'}, {'{gust}'}, {'{chance}'} or {'{temp}'} is filled in from
        the forecast; a message without them is added after the forecast sentence.
      </p>

      <div className="mb-4 flex flex-wrap gap-3">
        {!info.hideThreshold && (
          <label className="flex items-center gap-2 text-xs text-slate-400">
            {info.thresholdLabel}
            <input
              type="number"
              step="any"
              value={draft.threshold}
              placeholder={String(info.threshold[units])}
              onChange={(e) => setDraft((d) => ({ ...d, threshold: e.target.value }))}
              aria-label="Weather reminder threshold"
              className="glass-input text-base w-24 bg-black/30"
            />
            {suffix}
          </label>
        )}
        <label className="flex items-center gap-2 text-xs text-slate-400">
          Look ahead
          <input
            type="number"
            min={1}
            max={48}
            value={draft.hours}
            placeholder={String(info.hours)}
            onChange={(e) => setDraft((d) => ({ ...d, hours: e.target.value }))}
            aria-label="Weather reminder hours ahead"
            className="glass-input text-base w-20 bg-black/30"
          />
          hours
        </label>
        <label className="flex min-w-0 max-w-full items-center gap-2 text-xs text-slate-400">
          Where
          <select
            value={draft.place}
            onChange={(e) => setDraft((d) => ({ ...d, place: e.target.value }))}
            aria-label="Weather reminder place"
            className="glass-input text-base min-w-0 max-w-full bg-black/30"
          >
            {placeOptions.map((o) => (
              <option key={o.key} value={o.key}>{o.label}</option>
            ))}
          </select>
        </label>
        <label className="flex min-h-11 items-center gap-2 text-xs text-slate-400">
          <input
            type="checkbox"
            checked={draft.enabled}
            onChange={(e) => setDraft((d) => ({ ...d, enabled: e.target.checked }))}
            aria-label="Weather reminder on"
            className="h-4 w-4 accent-sky-500"
          />
          On
        </label>
        <label className="flex min-h-11 items-center gap-2 text-xs text-slate-400">
          <input
            type="checkbox"
            checked={draft.notify}
            onChange={(e) => setDraft((d) => ({ ...d, notify: e.target.checked }))}
            aria-label="Weather reminder sends a notice"
            className="h-4 w-4 accent-sky-500"
          />
          Send a notice
        </label>
      </div>

      <div className="mb-4 flex flex-wrap items-end gap-3 rounded-xl border border-white/5 bg-black/20 p-3">
        <label className="flex items-center gap-2 text-xs text-slate-400">
          Wait until
          <input
            type="number"
            min={0}
            max={48}
            value={draft.leadTime}
            onChange={(e) => setDraft((d) => ({ ...d, leadTime: e.target.value }))}
            aria-label="Weather reminder lead time"
            placeholder="now"
            className="glass-input text-base w-20 bg-black/30"
          />
          hours before
        </label>
        <label className="flex min-h-11 items-center gap-2 text-xs text-slate-400">
          <input
            type="checkbox"
            checked={draft.whenStarted}
            onChange={(e) => setDraft((d) => ({ ...d, whenStarted: e.target.checked }))}
            aria-label="Weather reminder waits until it starts"
            className="h-4 w-4 accent-sky-500"
          />
          Only once it has started
        </label>
        <label className="flex items-center gap-2 text-xs text-slate-400">
          Priority
          <select
            value={draft.priority}
            onChange={(e) => setDraft((d) => ({ ...d, priority: e.target.value }))}
            aria-label="Weather reminder priority"
            className="glass-input text-base bg-black/30"
          >
            <option value="">Automatic</option>
            <option value="5">5 (emergency)</option>
            <option value="4">4 (high)</option>
            <option value="3">3 (normal)</option>
            <option value="2">2</option>
            <option value="1">1 (low)</option>
          </select>
        </label>
        <label className="flex min-h-11 items-center gap-2 text-xs text-slate-400">
          <input
            type="checkbox"
            checked={draft.quietHours}
            onChange={(e) => setDraft((d) => ({ ...d, quietHours: e.target.checked }))}
            aria-label="Weather reminder quiet hours"
            className="h-4 w-4 accent-sky-500"
          />
          Hold at night (10 PM to 7 AM)
        </label>
      </div>

      {draft.kind === 'warning' && (
        <fieldset className="mb-4 rounded-xl border border-white/5 bg-black/20 p-3">
          <legend className="px-1 text-xs font-semibold text-slate-300">Official warning filter</legend>
          <p className="mb-2 text-xs text-slate-500">
            Match active National Weather Service warnings by event name or minimum severity. Leave both blank to match any Moderate-or-higher warning.
          </p>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,180px)]">
            <label className="flex flex-col gap-1 text-xs text-slate-400">
              Event name contains
              <input
                value={draft.warningEvent}
                onChange={(e) => setDraft((d) => ({ ...d, warningEvent: e.target.value }))}
                placeholder="e.g. Tornado Warning"
                aria-label="Warning event name"
                maxLength={120}
                className="glass-input text-base bg-black/30"
              />
            </label>
            <label className="flex flex-col gap-1 text-xs text-slate-400">
              Minimum severity
              <select
                value={draft.warningSeverity}
                onChange={(e) => setDraft((d) => ({ ...d, warningSeverity: e.target.value }))}
                aria-label="Warning minimum severity"
                className="glass-input text-base bg-black/30"
              >
                <option value="">Moderate or higher</option>
                <option value="Minor">Minor or higher</option>
                <option value="Moderate">Moderate or higher</option>
                <option value="Severe">Severe or higher</option>
                <option value="Extreme">Extreme only</option>
              </select>
            </label>
          </div>
        </fieldset>
      )}

      <fieldset className="mb-4 rounded-xl border border-white/5 bg-black/20 p-3">
        <legend className="px-1 text-xs font-semibold text-slate-300">
          Only when <span className="text-slate-500">(optional; required for a combined reminder)</span>
        </legend>
        {draft.kind === 'combined' && (
          <label className="mb-2 flex items-center gap-2 text-xs text-slate-400">
            Match
            <select
              value={draft.conditionMatch}
              onChange={(e) => setDraft((d) => ({ ...d, conditionMatch: e.target.value as 'all' | 'any' }))}
              aria-label="Weather condition match"
              className="glass-input text-base bg-black/30"
            >
              <option value="all">All of them</option>
              <option value="any">Any of them</option>
            </select>
          </label>
        )}
        <div className="space-y-2">
          {draft.conditions.map((cond, index) => {
            const meta = WEATHER_CONDITION_FIELDS[cond.field];
            return (
              <div key={index} className="grid grid-cols-1 gap-2 sm:grid-cols-[minmax(0,1fr)_90px_110px_auto]">
                <select
                  value={cond.field}
                  onChange={(e) => {
                    const field = e.target.value as WeatherConditionField;
                    setCondition(index, { field, op: conditionOps(field)[0], value: WEATHER_CONDITION_FIELDS[field].flag ? true : 0 });
                  }}
                  aria-label={`Condition ${index + 1} field`}
                  className="glass-input text-base min-w-0 bg-black/30"
                >
                  {(Object.keys(WEATHER_CONDITION_FIELDS) as WeatherConditionField[]).map((key) => (
                    <option key={key} value={key}>{WEATHER_CONDITION_FIELDS[key].label}</option>
                  ))}
                </select>
                <select
                  value={cond.op}
                  onChange={(e) => setCondition(index, { op: e.target.value as WeatherCondition['op'] })}
                  aria-label={`Condition ${index + 1} comparison`}
                  className="glass-input text-base bg-black/30"
                >
                  {conditionOps(cond.field).map((op) => <option key={op} value={op}>{op}</option>)}
                </select>
                {meta.flag ? (
                  <select
                    value={cond.value === true ? 'true' : 'false'}
                    onChange={(e) => setCondition(index, { value: e.target.value === 'true' })}
                    aria-label={`Condition ${index + 1} value`}
                    className="glass-input text-base bg-black/30"
                  >
                    <option value="true">yes</option>
                    <option value="false">no</option>
                  </select>
                ) : (
                  <label className="flex items-center gap-1 text-xs text-slate-400">
                    <input
                      type="number"
                      step="any"
                      value={typeof cond.value === 'number' ? cond.value : ''}
                      onChange={(e) => setCondition(index, { value: Number(e.target.value) })}
                      aria-label={`Condition ${index + 1} value`}
                      className="glass-input text-base w-full min-w-0 bg-black/30"
                    />
                    {meta.measure ? unitSuffix(meta.measure, units) : ''}
                  </label>
                )}
                <button
                  type="button"
                  onClick={() => setDraft((d) => ({ ...d, conditions: d.conditions.filter((_c, i) => i !== index) }))}
                  className="rounded-xl px-3 text-xs text-slate-400 hover:text-red-300 pointer-coarse:min-h-11"
                  aria-label={`Remove condition ${index + 1}`}
                >
                  Remove
                </button>
              </div>
            );
          })}
        </div>
        <button
          type="button"
          onClick={() => setDraft((d) => ({
            ...d, conditions: [...d.conditions, { field: 'gust', op: '>=', value: 30 }],
          }))}
          className="mt-2 glass-button px-3 py-2 text-xs font-black uppercase tracking-widest pointer-coarse:min-h-11"
        >
          Add condition
        </button>
      </fieldset>

      <fieldset className="mb-4 rounded-xl border border-white/5 bg-black/20 p-3">
        <legend className="px-1 text-xs font-semibold text-slate-300">
          Also run a home hub action <span className="text-slate-500">(optional)</span>
        </legend>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,200px)_minmax(0,1fr)]">
          <input
            value={draft.haService}
            onChange={(e) => setDraft((d) => ({ ...d, haService: e.target.value }))}
            placeholder="cover.close_cover"
            aria-label="Home hub action"
            autoCapitalize="none"
            className="glass-input text-base bg-black/30"
          />
          <EntitySearchDropdown
            value={draft.haEntity}
            onChange={(v) => setDraft((d) => ({ ...d, haEntity: v }))}
            placeholder="Entity it acts on (optional)"
            testId="weather-action-entity"
          />
        </div>
        <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,140px)_minmax(0,120px)]">
          <EntitySearchDropdown
            value={draft.haIfEntity}
            onChange={(v) => setDraft((d) => ({ ...d, haIfEntity: v }))}
            placeholder="Only if this device says... (optional)"
            testId="weather-action-condition-entity"
          />
          <input
            value={draft.haIfState}
            onChange={(e) => setDraft((d) => ({ ...d, haIfState: e.target.value }))}
            placeholder="State, e.g. open"
            aria-label="Weather action condition state"
            className="glass-input text-base bg-black/30"
          />
          <label className="flex items-center gap-2 text-xs text-slate-400">
            fresher than
            <input
              type="number"
              min={1}
              value={draft.haIfFresh}
              onChange={(e) => setDraft((d) => ({ ...d, haIfFresh: e.target.value }))}
              aria-label="Weather action condition fresh minutes"
              placeholder="any"
              className="glass-input text-base w-20 bg-black/30"
            />
            min
          </label>
        </div>
        <p className="mt-2 text-xs text-slate-500">
          Runs once when the weather starts, e.g. close the barn door. With a condition it only runs when the
          device reports that state; an unknown or stale reading is never acted on, and the people are told why.
        </p>
      </fieldset>

      <fieldset className="mb-4 rounded-xl border border-white/5 bg-black/20 p-3">
        <legend className="px-1 text-xs font-semibold text-slate-300">
          Pause garden watering <span className="text-slate-500">(optional)</span>
        </legend>
        <div className="flex min-h-11 flex-wrap items-center gap-2 text-xs text-slate-400">
          <label className="inline-flex min-h-11 items-center gap-2">
            <input
              type="checkbox"
              checked={draft.pauseGarden}
              onChange={(e) => setDraft((d) => ({ ...d, pauseGarden: e.target.checked }))}
              aria-label="Weather reminder pauses garden watering"
              className="h-4 w-4 accent-sky-500"
            />
            Skip watering schedules for
          </label>
          <input
            type="number"
            min={1}
            max={168}
            value={draft.pauseHours}
            onChange={(e) => setDraft((d) => ({ ...d, pauseHours: e.target.value }))}
            aria-label="Weather reminder pause hours"
            className="glass-input text-base w-20 bg-black/30"
          />
          <span>hours, then resume by itself</span>
        </div>
        {draft.pauseGarden && (
          <input
            value={draft.pauseReason}
            onChange={(e) => setDraft((d) => ({ ...d, pauseReason: e.target.value }))}
            placeholder="Why, e.g. Rain is coming"
            aria-label="Weather reminder pause reason"
            maxLength={200}
            className="glass-input text-base mt-2 w-full bg-black/30"
          />
        )}
      </fieldset>

      <fieldset className="mb-4 rounded-xl border border-white/5 bg-black/20 p-3">
        <legend className="px-1 text-xs font-semibold text-slate-300">Acknowledge and follow up</legend>
        <label className="flex min-h-11 items-center gap-2 text-xs text-slate-400">
          <input
            type="checkbox"
            checked={draft.acknowledge}
            onChange={(e) => setDraft((d) => ({ ...d, acknowledge: e.target.checked }))}
            aria-label="Weather reminder asks for acknowledgement"
            className="h-4 w-4 accent-sky-500"
          />
          Add an Acknowledge button
        </label>
        <div className="flex min-h-11 flex-wrap items-center gap-2 text-xs text-slate-400">
          <label className="inline-flex min-h-11 items-center gap-2">
            <input
              type="checkbox"
              checked={draft.followupOn}
              onChange={(e) => setDraft((d) => ({ ...d, followupOn: e.target.checked }))}
              aria-label="Weather reminder follow-up"
              className="h-4 w-4 accent-sky-500"
            />
            Ask again after
          </label>
          <input
            type="number"
            min={1}
            max={72}
            step="any"
            value={draft.followupHours}
            onChange={(e) => setDraft((d) => ({ ...d, followupHours: e.target.value }))}
            aria-label="Weather reminder follow-up hours"
            className="glass-input text-base w-20 bg-black/30"
          />
          <span>hours if nobody acknowledged</span>
        </div>
        {draft.followupOn && (
          <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
            <input
              value={draft.followupTitle}
              onChange={(e) => setDraft((d) => ({ ...d, followupTitle: e.target.value }))}
              placeholder="Follow-up title, e.g. Did you cover the hay?"
              aria-label="Weather reminder follow-up title"
              maxLength={80}
              className="glass-input text-base bg-black/30"
            />
            <input
              value={draft.followupNote}
              onChange={(e) => setDraft((d) => ({ ...d, followupNote: e.target.value }))}
              placeholder="Follow-up message (optional)"
              aria-label="Weather reminder follow-up note"
              maxLength={200}
              className="glass-input text-base bg-black/30"
            />
          </div>
        )}
      </fieldset>

      <fieldset className="mb-4 rounded-xl border border-white/5 bg-black/20 p-3">
        <legend className="px-1 text-xs font-semibold text-slate-300">
          Who is reminded{' '}
          {draft.people.length === 0 && draft.roles.length === 0 && <span className="text-slate-500">(nobody picked: everyone)</span>}
        </legend>
        <div className="mb-2 flex flex-wrap gap-2">
          {(Object.keys(WEATHER_ROLES) as WeatherRecipientRole[]).map((role) => (
            <label key={role} className="flex min-h-11 items-center gap-2 rounded-lg border border-white/5 bg-black/20 px-3 text-xs text-slate-300">
              <input
                type="checkbox"
                checked={draft.roles.includes(role)}
                onChange={() => toggleRole(role)}
                aria-label={`Remind role ${WEATHER_ROLES[role]}`}
                className="h-4 w-4 accent-sky-500"
              />
              {WEATHER_ROLES[role]}
            </label>
          ))}
        </div>
        <ul className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          {family.map((user) => {
            const name = user.username.toLowerCase();
            return (
              <li key={user.username}>
                <label className="flex min-h-11 items-center justify-between gap-3 rounded-lg border border-white/5 bg-black/20 p-2">
                  <span className="min-w-0 break-all text-xs text-slate-300">@{user.username}</span>
                  <input
                    type="checkbox"
                    checked={draft.people.includes(name)}
                    onChange={() => togglePerson(name)}
                    aria-label={`Remind @${user.username}`}
                    className="h-4 w-4 shrink-0 accent-sky-500"
                  />
                </label>
              </li>
            );
          })}
        </ul>
      </fieldset>

      <div className="mb-6 flex flex-wrap gap-2">
        <button
          type="button"
          disabled={saveRules.isPending}
          onClick={submit}
          className="glass-button px-4 py-3 text-xs font-black uppercase tracking-widest disabled:opacity-40 pointer-coarse:min-h-11"
        >
          {draft.id ? 'Save changes' : 'Add reminder'}
        </button>
        {draft.id && (
          <button
            type="button"
            onClick={() => setDraft(emptyDraft())}
            className="rounded-xl px-4 py-3 text-xs font-black uppercase tracking-widest text-slate-400 hover:text-white pointer-coarse:min-h-11"
          >
            Cancel
          </button>
        )}
      </div>

      {missingExamples.length > 0 && (
        <div className="mb-4 rounded-xl border border-white/5 bg-black/20 p-3" data-testid="weather-examples">
          <p className="mb-2 text-xs font-semibold text-slate-300">Examples to start from</p>
          <ul className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {missingExamples.map((example) => (
              <li key={example.id} className="flex items-center justify-between gap-2 rounded-lg border border-white/5 bg-black/20 p-2">
                <span className="min-w-0 text-xs text-slate-300">{example.title}</span>
                <button
                  type="button"
                  disabled={saveRules.isPending}
                  onClick={() => addExample(example)}
                  className="glass-button shrink-0 px-3 py-2 text-xs font-black uppercase tracking-widest disabled:opacity-40 pointer-coarse:min-h-11"
                  aria-label={`Add example ${example.title}`}
                >
                  Add
                </button>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-slate-500">Added turned Off, so nothing is sent until you enable it.</p>
        </div>
      )}

      <div className="max-h-[28rem] space-y-3 overflow-y-auto pr-2">
        {isPending && <p className="text-xs text-slate-400">Loading weather reminders...</p>}
        {error && (
          <p className="text-xs text-red-300">
            Could not load weather reminders: {error instanceof Error ? error.message : 'unknown error'}
          </p>
        )}
        {!isPending && !error && reminders.length === 0 && (
          <p className="text-xs text-slate-500">No weather reminders yet.</p>
        )}
        {reminders.map((rule) => {
          const kind = WEATHER_KINDS[rule.kind];
          const threshold = rule.threshold ?? kind.threshold[units];
          const who = rule.notify === false
            ? 'no notice'
            : rule.people.length || rule.roles?.length
              ? [...rule.people.map((p) => `@${p}`), ...(rule.roles ?? []).map((r) => WEATHER_ROLES[r])].join(', ')
              : 'everyone';
          return (
            <div key={rule.id} className="glass-card flex flex-wrap items-center justify-between gap-3 p-4">
              <div className="min-w-0 flex-1">
                <p className={`text-sm font-semibold ${rule.enabled === false ? 'text-slate-500 line-through' : 'text-white'} min-w-0 break-words [overflow-wrap:anywhere]`}>
                  {rule.title}
                </p>
                <p className="mt-1 text-xs text-slate-400">
                  {kind.label}{kind.hideThreshold ? '' : ` | ${kind.thresholdLabel.toLowerCase()} ${threshold}${unitSuffix(kind.measure, units)}`}
                  {' | '}next {rule.hours ?? kind.hours} h | {placeName(rule)} | {who}
                  {rule.lead_time !== undefined ? ` | ${rule.lead_time} h ahead` : ''}
                  {rule.when_started ? ' | once started' : ''}
                  {rule.acknowledge ? ' | acknowledge' : ''}
                  {rule.followup ? ` | follow-up ${rule.followup.hours} h` : ''}
                  {(rule.actions ?? []).map((a) => ` | ${actionLabel(a)}`).join('')}
                </p>
                {rule.note && <p className="mt-1 text-xs text-slate-500 min-w-0 break-words [overflow-wrap:anywhere]">{rule.note}</p>}
              </div>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => edit(rule)}
                  className="glass-button px-3 py-2 text-xs font-black uppercase tracking-widest pointer-coarse:min-h-11"
                >
                  Edit
                </button>
                <button
                  type="button"
                  disabled={test.isPending}
                  onClick={() => test.mutate(rule)}
                  className="rounded-xl p-2 text-slate-400 transition hover:bg-sky-500/10 hover:text-sky-300 disabled:opacity-40 pointer-coarse:min-h-11"
                  aria-label={`Send ${rule.title} to my phone now`}
                  title="Send to my phone now"
                >
                  <Send size={16} />
                </button>
                <button
                  type="button"
                  disabled={saveRules.isPending}
                  onClick={async () => {
                    const ok = await confirmDialog({
                      title: 'Remove this reminder?',
                      body: `Stop sending "${rule.title}"?`,
                      confirmLabel: 'Remove',
                      danger: true,
                    });
                    if (ok) saveRules.mutate(removeReminder(reminders, rule.id));
                  }}
                  className="rounded-xl p-2 text-slate-400 transition hover:bg-red-500/10 hover:text-red-300 disabled:opacity-40 pointer-coarse:min-h-11"
                  aria-label={`Remove ${rule.title}`}
                >
                  <Trash2 size={16} />
                </button>
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
};

export default WeatherRemindersPanel;
