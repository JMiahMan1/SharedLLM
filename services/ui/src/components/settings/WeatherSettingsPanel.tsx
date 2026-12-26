import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CloudSun } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../services/api';
import {
  WEATHER_KINDS,
  parseLocation,
  type MyWeatherPrefs,
  type PersonalWeatherReminder,
  type WeatherLocation,
  type WeatherNotifications,
  type WeatherReminderKind,
  type WeatherUnits,
} from '../../lib/weather';
import type { SavedPlace } from '../../types/api';

/**
 * Settings > Weather: where *your* forecast is for (docs/WEATHER.md).
 *
 * The admin sets the household's location and units; anyone can keep that
 * default, follow where their phone is (the location it already shares with
 * the app), or choose their own place (typed in, this device's location, or
 * one of Wander's saved places), and pick their own units. It changes the
 * dashboard widget, calendar and calendar reminder notes for this person
 * only; household reminders keep the places the admin gave them.
 */

const PREFS_KEY = ['weather', 'mine'];

const DEFAULT_NOTIFICATIONS: WeatherNotifications = {
  storms: true,
  warnings: true,
  outlook: true,
  reminders: true,
};

const NOTIFICATION_ROWS: ReadonlyArray<readonly [keyof WeatherNotifications, string, string]> = [
  ['storms', 'Storms and events', 'Thunderstorms, heavy rain, snow, wind, heat, cold and big drops.'],
  ['warnings', 'Official warnings', 'Tornado, flood and other US National Weather Service warnings.'],
  ['outlook', 'Morning outlook', 'High, low, rain, wind, UV, sunrise and sunset once a day.'],
  ['reminders', 'Weather reminders', "The household's reminders that name you."],
];

type Choice = 'household' | 'follow' | 'own';

const CHOICES: ReadonlyArray<readonly [Choice, string]> = [
  ['household', 'Household default'],
  ['follow', 'Follow my phone'],
  ['own', 'A place I choose'],
];

function OwnPlaceForm({ initial, places, saving, onSave }: {
  initial: WeatherLocation | null;
  places: SavedPlace[];
  saving: boolean;
  onSave: (loc: WeatherLocation) => void;
}) {
  const [name, setName] = useState(initial?.name ?? '');
  const [lat, setLat] = useState(initial ? String(initial.latitude) : '');
  const [lon, setLon] = useState(initial ? String(initial.longitude) : '');

  const fromDevice = () => {
    if (!navigator.geolocation) {
      toast.error('This device cannot share its location');
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setLat(pos.coords.latitude.toFixed(4));
        setLon(pos.coords.longitude.toFixed(4));
        if (!name) setName('My place');
      },
      () => toast.error('Could not read this device\'s location'),
      { timeout: 10000 },
    );
  };

  const pick = (id: string) => {
    const place = places.find((p) => p.id === id);
    if (!place) return;
    setName(place.name);
    setLat(String(place.lat));
    setLon(String(place.lon));
  };

  const save = () => {
    const loc = parseLocation({ name, latitude: lat, longitude: lon });
    if (!loc) {
      toast.error('Latitude must be -90 to 90 and longitude -180 to 180');
      return;
    }
    onSave(loc);
  };

  return (
    <div className="space-y-3 rounded-xl border border-white/5 bg-black/20 p-3">
      {places.length > 0 && (
        <select
          defaultValue=""
          onChange={(e) => pick(e.target.value)}
          aria-label="Use a saved place"
          className="glass-input text-base w-full bg-black/30"
        >
          <option value="" disabled>Use a saved place...</option>
          {places.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
      )}
      <input
        value={name}
        onChange={(e) => setName(e.target.value)}
        placeholder="Name, e.g. Grandma's"
        aria-label="My weather place name"
        maxLength={60}
        className="glass-input text-base w-full bg-black/30"
      />
      <div className="grid grid-cols-2 gap-2">
        <input value={lat} onChange={(e) => setLat(e.target.value)} inputMode="decimal" placeholder="Latitude"
          aria-label="My weather latitude" className="glass-input text-base min-w-0 bg-black/30" />
        <input value={lon} onChange={(e) => setLon(e.target.value)} inputMode="decimal" placeholder="Longitude"
          aria-label="My weather longitude" className="glass-input text-base min-w-0 bg-black/30" />
      </div>
      <div className="flex flex-wrap gap-2">
        <button type="button" onClick={fromDevice}
          className="min-h-11 flex-1 rounded-xl bg-white/5 px-3 text-sm text-slate-300 hover:bg-white/10">
          Use where I am
        </button>
        <button type="button" onClick={save} disabled={saving}
          className="min-h-11 flex-1 rounded-xl border border-[var(--site-accent-border)] bg-[var(--site-accent-soft)] px-3 text-sm font-medium text-[var(--site-accent-text)] disabled:opacity-50">
          Save my place
        </button>
      </div>
    </div>
  );
}

const KIND_OPTIONS = Object.keys(WEATHER_KINDS) as WeatherReminderKind[];

type ReminderDraft = {
  id: string;
  kind: WeatherReminderKind;
  title: string;
  note: string;
  leadTime: string;
  whenStarted: boolean;
  acknowledge: boolean;
  followupHours: string;
  warningEvent: string;
  warningSeverity: string;
};

const emptyReminderDraft = (): ReminderDraft => ({
  id: '', kind: 'rain', title: '', note: '', leadTime: '', whenStarted: false, acknowledge: false,
  followupHours: '', warningEvent: '', warningSeverity: '',
});

/**
 * Settings > Weather > My reminders: a note to yourself when the weather
 * turns. It only ever notifies you, and it can never run a device or change a
 * schedule (those are household rules the admin sets).
 */
function MyReminders({ reminders, saving, onSave }: {
  reminders: PersonalWeatherReminder[];
  saving: boolean;
  onSave: (next: PersonalWeatherReminder[]) => void;
}) {
  const [draft, setDraft] = useState<ReminderDraft>(emptyReminderDraft);

  const edit = (rule: PersonalWeatherReminder) => setDraft({
    id: rule.id,
    kind: rule.kind,
    title: rule.title,
    note: rule.note ?? '',
    leadTime: rule.lead_time !== undefined ? String(rule.lead_time) : '',
    whenStarted: rule.when_started === true,
    acknowledge: rule.acknowledge === true,
    followupHours: rule.followup ? String(rule.followup.hours) : '',
    warningEvent: rule.warning_event ?? '',
    warningSeverity: rule.warning_severity ?? '',
  });

  const save = () => {
    const title = draft.title.trim();
    if (!title) {
      toast.error('Give your reminder a title');
      return;
    }
    const id = draft.id || `mine-${Math.random().toString(36).slice(2, 10)}`;
    const lead = draft.leadTime === '' ? undefined : Math.max(0, Math.min(168, Number(draft.leadTime) || 0));
    const followHours = draft.followupHours === '' ? undefined : Math.max(0.25, Math.min(72, Number(draft.followupHours) || 3));
    const rule: PersonalWeatherReminder = {
      id,
      kind: draft.kind,
      title: title.slice(0, 80),
      ...(draft.note.trim() ? { note: draft.note.trim().slice(0, 200) } : {}),
      ...(lead !== undefined ? { lead_time: lead } : {}),
      ...(draft.whenStarted ? { when_started: true } : {}),
      ...(draft.acknowledge ? { acknowledge: true } : {}),
      ...(followHours !== undefined ? { followup: { hours: followHours } } : {}),
      ...(draft.warningEvent.trim() ? { warning_event: draft.warningEvent.trim().slice(0, 120) } : {}),
      ...(draft.warningSeverity.trim() ? { warning_severity: draft.warningSeverity.trim().slice(0, 20) } : {}),
    };
    const next = reminders.some((r) => r.id === id)
      ? reminders.map((r) => (r.id === id ? rule : r))
      : [...reminders, rule];
    onSave(next);
    setDraft(emptyReminderDraft());
  };

  return (
    <div className="space-y-2 border-t border-white/5 pt-3" data-testid="my-weather-reminders">
      <h3 className="px-1 text-xs font-semibold uppercase tracking-wider text-slate-500">My reminders</h3>
      <p className="px-1 text-xs text-slate-500">
        A note to yourself when the weather turns. These only notify you, and never change a device or schedule.
      </p>
      {reminders.map((rule) => (
        <div key={rule.id} className="flex items-center justify-between gap-2 rounded-xl bg-black/20 px-3 py-2 text-sm text-slate-300">
          <span className="min-w-0">
            <span className="block font-medium min-w-0 break-words [overflow-wrap:anywhere]">{rule.title}</span>
            <span className="block text-xs text-slate-500">{WEATHER_KINDS[rule.kind].label}</span>
          </span>
          <span className="flex shrink-0 gap-1">
            <button type="button" onClick={() => edit(rule)} className="min-h-11 rounded-lg px-2 text-xs text-slate-400 hover:text-white">
              Edit
            </button>
            <button
              type="button"
              disabled={saving}
              onClick={() => onSave(reminders.filter((r) => r.id !== rule.id))}
              className="min-h-11 rounded-lg px-2 text-xs text-slate-400 hover:text-red-300 disabled:opacity-50"
              aria-label={`Remove my reminder ${rule.title}`}
            >
              Remove
            </button>
          </span>
        </div>
      ))}
      <div className="space-y-2 rounded-xl border border-white/5 bg-black/20 p-3">
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <select
            value={draft.kind}
            onChange={(e) => setDraft((d) => ({ ...d, kind: e.target.value as WeatherReminderKind }))}
            aria-label="My reminder kind"
            className="glass-input text-base w-full bg-black/30"
          >
            {KIND_OPTIONS.map((kind) => <option key={kind} value={kind}>{WEATHER_KINDS[kind].label}</option>)}
          </select>
          <input
            value={draft.title}
            onChange={(e) => setDraft((d) => ({ ...d, title: e.target.value }))}
            placeholder="Title"
            aria-label="My reminder title"
            maxLength={80}
            className="glass-input text-base w-full bg-black/30"
          />
        </div>
        <input
          value={draft.note}
          onChange={(e) => setDraft((d) => ({ ...d, note: e.target.value }))}
          placeholder="Message (optional)"
          aria-label="My reminder message"
          maxLength={200}
          className="glass-input text-base w-full bg-black/30"
        />
        {draft.kind === 'warning' && (
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <input
              value={draft.warningEvent}
              onChange={(e) => setDraft((d) => ({ ...d, warningEvent: e.target.value }))}
              placeholder="Warning event name (optional)"
              aria-label="My reminder warning event"
              maxLength={120}
              className="glass-input text-base w-full bg-black/30"
            />
            <select
              value={draft.warningSeverity}
              onChange={(e) => setDraft((d) => ({ ...d, warningSeverity: e.target.value }))}
              aria-label="My reminder warning severity"
              className="glass-input text-base w-full bg-black/30"
            >
              <option value="">Moderate or higher</option>
              <option value="Minor">Minor or higher</option>
              <option value="Moderate">Moderate or higher</option>
              <option value="Severe">Severe or higher</option>
              <option value="Extreme">Extreme only</option>
            </select>
          </div>
        )}
        <div className="flex flex-wrap items-center gap-3 text-xs text-slate-400">
          <label className="flex items-center gap-2">
            Tell me
            <input
              type="number"
              min={0}
              max={48}
              value={draft.leadTime}
              onChange={(e) => setDraft((d) => ({ ...d, leadTime: e.target.value }))}
              aria-label="My reminder lead time"
              placeholder="now"
              className="glass-input text-base w-20 bg-black/30"
            />
            hours before
          </label>
          <label className="flex min-h-11 items-center gap-2">
            <input
              type="checkbox"
              checked={draft.whenStarted}
              onChange={(e) => setDraft((d) => ({ ...d, whenStarted: e.target.checked }))}
              aria-label="My reminder waits until it starts"
              className="h-4 w-4 accent-[var(--site-accent)]"
            />
            Once it has started
          </label>
          <label className="flex min-h-11 items-center gap-2">
            <input
              type="checkbox"
              checked={draft.acknowledge}
              onChange={(e) => setDraft((d) => ({ ...d, acknowledge: e.target.checked }))}
              aria-label="My reminder asks for acknowledgement"
              className="h-4 w-4 accent-[var(--site-accent)]"
            />
            Acknowledge button
          </label>
          <label className="flex items-center gap-2">
            Ask again after
            <input
              type="number"
              min={1}
              max={72}
              value={draft.followupHours}
              onChange={(e) => setDraft((d) => ({ ...d, followupHours: e.target.value }))}
              aria-label="My reminder follow-up hours"
              placeholder="no"
              className="glass-input text-base w-20 bg-black/30"
            />
            hours
          </label>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={save}
            disabled={saving}
            className="min-h-11 rounded-xl border border-[var(--site-accent-border)] bg-[var(--site-accent-soft)] px-3 text-sm font-medium text-[var(--site-accent-text)] disabled:opacity-50"
          >
            {draft.id ? 'Save my reminder' : 'Add my reminder'}
          </button>
          {draft.id && (
            <button type="button" onClick={() => setDraft(emptyReminderDraft())} className="min-h-11 rounded-xl px-3 text-sm text-slate-400 hover:text-white">
              Cancel
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

export default function WeatherSettingsPanel() {
  const queryClient = useQueryClient();
  const prefs = useQuery<MyWeatherPrefs>({ queryKey: PREFS_KEY, queryFn: api.getMyWeather, retry: false });
  const places = useQuery<SavedPlace[]>({ queryKey: ['saved-places'], queryFn: api.getSavedPlaces, retry: false });
  const [choice, setChoice] = useState<Choice | null>(null);

  const save = useMutation({
    mutationFn: (next: Partial<MyWeatherPrefs>) => api.setMyWeather(next),
    onSuccess: (data) => {
      queryClient.setQueryData(PREFS_KEY, data);
      queryClient.invalidateQueries({ queryKey: ['weather'] });
      toast.success('Weather updated');
    },
    onError: (err: unknown) => toast.error(err instanceof Error ? err.message : 'Could not save'),
  });

  const current: Choice = choice ?? (prefs.data?.follow ? 'follow' : prefs.data?.location ? 'own' : 'household');
  const units = prefs.data?.units ?? 'household';
  const notifications = prefs.data?.notifications ?? DEFAULT_NOTIFICATIONS;
  const outlookTime = prefs.data?.outlook_time ?? '06:30';
  const setNotification = (key: keyof WeatherNotifications, value: boolean) =>
    save.mutate({ notifications: { ...notifications, [key]: value } });

  const choose = (next: Choice) => {
    setChoice(next);
    const data = prefs.data;
    if (next === 'household' && (data?.location || data?.follow)) save.mutate({ location: null, follow: false });
    if (next === 'follow' && !data?.follow) save.mutate({ follow: true });
    if (next === 'own' && data?.follow) save.mutate({ follow: false });
  };

  return (
    <section className="glass-panel space-y-3 rounded-2xl p-4" aria-labelledby="weather-settings-heading" data-testid="weather-settings">
      <div className="px-1">
        <h2 id="weather-settings-heading" className="flex items-center gap-2 text-sm font-semibold uppercase tracking-wider text-slate-400">
          <CloudSun size={16} className="text-sky-300" />
          Weather
        </h2>
        <p className="mt-1 text-xs text-slate-500">
          The place your dashboard and calendar forecast is for. Household reminders keep the places they were set for.
        </p>
      </div>

      {prefs.isError ? (
        <p className="px-1 text-xs text-slate-500" role="status">Weather settings are unavailable right now.</p>
      ) : (
        <>
          <div role="radiogroup" aria-label="Forecast place" className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            {CHOICES.map(([value, label]) => (
              <button
                key={value}
                type="button"
                role="radio"
                aria-checked={current === value}
                onClick={() => choose(value)}
                disabled={prefs.isPending}
                className={`min-h-11 rounded-xl px-3 text-sm font-medium transition-colors ${
                  current === value
                    ? 'border border-[var(--site-accent-border)] bg-[var(--site-accent-soft)] text-[var(--site-accent-text)]'
                    : 'bg-white/5 text-slate-300 hover:bg-white/10'
                }`}
              >
                {label}
              </button>
            ))}
          </div>

          {current === 'follow' && prefs.data && (
            <p className="px-1 text-xs text-slate-400" role="status" data-testid="weather-follow-status">
              {prefs.data.follow && prefs.data.live
                ? 'Using where your phone last shared its location.'
                : `Your phone has not shared its location in the last few hours, or sharing is paused, so this uses ${
                  prefs.data.location?.name ? prefs.data.location.name : 'the household forecast'} until it does.`}
            </p>
          )}

          {current === 'own' && prefs.data && (
            <OwnPlaceForm
              key={JSON.stringify(prefs.data.location)}
              initial={prefs.data.location}
              places={places.data ?? []}
              saving={save.isPending}
              onSave={(location) => save.mutate({ location })}
            />
          )}

          <label className="flex items-center justify-between gap-3 px-1 text-sm text-slate-300">
            Units
            <select
              value={units}
              onChange={(e) => save.mutate({ units: e.target.value === 'household' ? null : (e.target.value as WeatherUnits) })}
              aria-label="My weather units"
              className="glass-input text-base bg-black/30"
            >
              <option value="household">Household default</option>
              <option value="imperial">°F, mph, inches</option>
              <option value="metric">°C, km/h, mm</option>
            </select>
          </label>

          <div className="space-y-2 border-t border-white/5 pt-3" data-testid="weather-notifications">
            <h3 className="px-1 text-xs font-semibold uppercase tracking-wider text-slate-500">Notifications</h3>
            {NOTIFICATION_ROWS.map(([key, label, hint]) => (
              <label
                key={key}
                className="flex min-h-11 items-center justify-between gap-3 rounded-xl bg-black/20 px-3 py-2 text-sm text-slate-300"
              >
                <span className="min-w-0">
                  <span className="block font-medium">{label}</span>
                  <span className="mt-0.5 block text-xs text-slate-500">{hint}</span>
                </span>
                <input
                  type="checkbox"
                  role="switch"
                  aria-label={label}
                  checked={notifications[key]}
                  disabled={prefs.isPending || save.isPending}
                  onChange={(e) => setNotification(key, e.target.checked)}
                  className="h-6 w-11 shrink-0 accent-[var(--site-accent)]"
                />
              </label>
            ))}
            {notifications.outlook && (
              <label className="flex min-h-11 items-center justify-between gap-3 rounded-xl bg-black/20 px-3 py-2 text-sm text-slate-300">
                <span>
                  <span className="block font-medium">Morning time</span>
                  <span className="mt-0.5 block text-xs text-slate-500">Local time for the outlook.</span>
                </span>
                <input
                  type="time"
                  aria-label="Morning outlook time"
                  value={outlookTime}
                  disabled={prefs.isPending || save.isPending}
                  onChange={(e) => e.target.value && save.mutate({ outlook_time: e.target.value })}
                  className="glass-input text-base shrink-0 bg-black/30"
                />
              </label>
            )}
          </div>

          <MyReminders
            reminders={prefs.data?.reminders ?? []}
            saving={prefs.isPending || save.isPending}
            onSave={(reminders) => save.mutate({ reminders })}
          />
        </>
      )}
    </section>
  );
}
