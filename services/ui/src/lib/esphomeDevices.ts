/**
 * ESPHome device discovery from the Home Hub hardware registry and entity states.
 *
 * The Devices page lists every ESPHome device the hub manages. Voice controls
 * (wake word, Do Not Disturb, mute) appear only when the device exposes those
 * entities. Echo/hassmic-only controls (Drop-In, light ring) appear only when
 * those entities exist, and "Echo" labels are used only for hassmic models.
 *
 * Pure module: grouping never fetches and never invents values. A missing
 * control stays null so callers can say so.
 */

export interface EchoState {
  entity_id: string;
  state: string;
  /** Home Hub's `GET /api/entities` puts the label here, not in attributes. */
  friendly_name?: string;
  attributes?: Record<string, unknown>;
}

export type DropInState = 'idle' | 'calling' | 'ringing' | 'connected' | 'unknown';

export interface EchoDeviceSummary {
  /** Home Hub node slug, e.g. `crown` from `sensor.crown_drop_in`. */
  node: string;
  name: string;
  satelliteEntityId: string | null;
  dropInEntityId: string | null;
  /** hassmic's `button.<node>_end_drop_in`, pressed to end an active Drop-In. */
  endDropInEntityId: string | null;
  dropInState: DropInState;
  dropInWith: string | null;
  dndEntityId: string | null;
  dndOn: boolean;
  muteEntityId: string | null;
  muted: boolean;
  wakeWordEntityId: string | null;
  wakeWord: string | null;
  wakeWordOptions: string[];
  lightRingEntityId: string | null;
  /** hassmic's own web UI (usually on :28931); only safe http(s) URLs survive. */
  webUiUrl: string | null;
  /** The Sendspin address hassmic publishes for Music Assistant pairing. */
  sendspinAddress: string | null;
  updateEntityId: string | null;
  updateAvailable: boolean;
  installedVersion: string | null;
  latestVersion: string | null;
  lastHeard: string | null;
  lastReply: string | null;
  whisperEnabled: boolean;
  /** False when the drop-in or satellite entity says the node is unavailable. */
  online: boolean;
  /** Bluetooth speaker entity IDs and state. */
  btPairingEntityId: string | null;
  btPairingOn: boolean;
  btDisconnectEntityId: string | null;
  btConnectedDevice: string | null;
}

export interface EspHomeDeviceEntity {
  entity_id: string;
  domain: string;
  state: string;
  attributes?: Record<string, unknown>;
  name?: string | null;
}

export interface EspHomeHardwareDevice {
  id: string;
  name: string;
  name_by_user: string | null;
  model: string | null;
  manufacturer: string | null;
  area: string | null;
  area_id: string | null;
  status: string;
  domain: string | null;
  views?: Array<{ id: string; domain?: string | null }>;
}

export interface EspHomeDeviceSummary {
  deviceId: string;
  name: string;
  model: string | null;
  area: string | null;
  online: boolean;
  isEcho: boolean;
  node: string | null;
  satelliteEntityId: string | null;
  dropInEntityId: string | null;
  endDropInEntityId: string | null;
  dropInState: DropInState;
  dropInWith: string | null;
  dndEntityId: string | null;
  dndOn: boolean;
  muteEntityId: string | null;
  muted: boolean;
  wakeWordEntityId: string | null;
  wakeWord: string | null;
  wakeWordOptions: string[];
  wakeWord2EntityId: string | null;
  wakeWord2: string | null;
  wakeWord2Options: string[];
  lightRingEntityId: string | null;
  lightRingOn: boolean;
  webUiUrl: string | null;
  /** Bluetooth speaker entity IDs and state. */
  btPairingEntityId: string | null;
  btPairingOn: boolean;
  btDisconnectEntityId: string | null;
  btConnectedDevice: string | null;
  updateEntityId: string | null;
  updateAvailable: boolean;
  installedVersion: string | null;
  latestVersion: string | null;
}

const DROP_IN_STATES: readonly DropInState[] = ['idle', 'calling', 'ringing', 'connected', 'unknown'];

/** Suffixes are longest first: `_do_not_disturb` must win over `_dnd`. */
const PURPOSE_SUFFIXES: Record<string, readonly string[]> = {
  dnd: ['_do_not_disturb', '_dnd_enabled', '_dnd'],
  mute: ['_microphone_mute', '_muted', '_mute'],
  wakeWord: ['_wake_word_2', '_wake_word', '_wakeword'],
  lightRing: ['_light_ring', '_led_ring', '_lights', '_ring'],
  webUi: ['_web_ui_address', '_webui_address'],
  sendspin: ['_sendspin_address', '_sendspin'],
  update: ['_firmware', '_update'],
  lastHeard: ['_last_heard'],
  lastReply: ['_last_reply'],
};

const PURPOSE_DOMAINS: Record<string, readonly string[]> = {
  dnd: ['input_boolean', 'switch', 'binary_sensor'],
  mute: ['input_boolean', 'switch', 'binary_sensor'],
  wakeWord: ['select', 'input_select'],
  lightRing: ['light'],
  webUi: ['sensor'],
  sendspin: ['sensor'],
  update: ['update'],
  lastHeard: ['sensor'],
  lastReply: ['sensor'],
};

interface Group {
  dropIn?: EchoState;
  satellite?: EchoState;
  dropInWith?: EchoState;
  endDropIn?: EchoState;
  dnd?: EchoState;
  mute?: EchoState;
  microphone?: EchoState;
  wakeWord?: EchoState;
  wakeWord2?: EchoState;
  lightRing?: EchoState;
  webUi?: EchoState;
  sendspin?: EchoState;
  update?: EchoState;
  lastHeard?: EchoState;
  lastReply?: EchoState;
  whisper?: EchoState;
}

function attrs(state: EchoState | EspHomeDeviceEntity | undefined): Record<string, unknown> {
  return state?.attributes ?? {};
}

function text(value: unknown): string | null {
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  return trimmed || null;
}

function on(value: unknown): boolean {
  return value === true || value === 'on' || value === 'true' || value === 1;
}

function domainOf(entityId: string): string {
  return entityId.split('.', 1)[0] ?? '';
}

function objectIdOf(entityId: string): string {
  const dot = entityId.indexOf('.');
  return dot < 0 ? entityId : entityId.slice(dot + 1);
}

/** True when the text holds an ASCII control character (U+0000 to U+001F). */
function hasControlChars(raw: string): boolean {
  for (let i = 0; i < raw.length; i += 1) {
    if (raw.charCodeAt(i) < 0x20) return true;
  }
  return false;
}

/** Only absolute http(s) URLs are safe to put in `href`/`src`; never `javascript:`. */
export function isSafeHttpUrl(value: unknown): value is string {
  const raw = text(value);
  if (!raw || hasControlChars(raw)) return false;
  let parsed: URL;
  try {
    parsed = new URL(raw);
  } catch {
    return false;
  }
  return (parsed.protocol === 'http:' || parsed.protocol === 'https:')
    && Boolean(parsed.hostname)
    && !parsed.username
    && !parsed.password;
}

/** hassmic reports `host:port` for Sendspin, not a URL; reject anything script-like. */
function safeSendspinAddress(value: unknown): string | null {
  const raw = text(value);
  if (!raw) return null;
  if (raw.includes('://')) return isSafeHttpUrl(raw) ? raw : null;
  return /^[A-Za-z0-9._-]+:\d{1,5}$/.test(raw) ? raw : null;
}

function normaliseDropInState(value: unknown): DropInState {
  const raw = (text(value) ?? '').toLowerCase();
  if (DROP_IN_STATES.includes(raw as DropInState)) return raw as DropInState;
  if (raw === 'on' || raw === 'detected' || raw === 'active' || raw === 'in_call') return 'connected';
  if (raw === 'off' || raw === 'clear' || raw === 'none') return 'idle';
  if (raw === 'ring') return 'ringing';
  if (raw === 'call') return 'calling';
  return 'unknown';
}

function usefulState(state: EchoState | EspHomeDeviceEntity | undefined): string | null {
  const value = text(state?.state);
  if (!value || value === 'unknown' || value === 'unavailable' || value === 'none') return null;
  return value;
}

function prettyName(node: string): string {
  return node
    .split(/[_-]+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(' ');
}

function dropInName(raw: string): string {
  return raw.replace(/\s*[-\u2013\u2014]?\s*drop[\s-]?in\s*$/i, '').trim();
}

export function isHassmicEchoModel(model: string | null | undefined): boolean {
  const raw = (model ?? '').toLowerCase();
  return raw.includes('hassmic') || raw.includes('echo-dot-assist');
}

function isEspHomeDomain(device: Pick<EspHomeHardwareDevice, 'domain' | 'views'>): boolean {
  if (device.domain === 'esphome') return true;
  return (device.views ?? []).some((view) => view.domain === 'esphome');
}

function deviceDisplayName(device: EspHomeHardwareDevice): string {
  return (device.name_by_user ?? '').trim() || device.name || 'ESPHome device';
}

function optionsFromState(state: EchoState | EspHomeDeviceEntity | undefined, selected: string | null): string[] {
  const rawOptions = attrs(state).options;
  const options = Array.isArray(rawOptions)
    ? rawOptions.filter((option): option is string => typeof option === 'string' && option.trim() !== '')
    : [];
  if (selected && !options.includes(selected)) return [selected, ...options];
  return options;
}

function assign(group: Group, purpose: string, state: EchoState): void {
  switch (purpose) {
    case 'dnd': group.dnd ??= state; break;
    case 'mute': group.mute ??= state; break;
    case 'wakeWord': {
      const objectId = objectIdOf(state.entity_id);
      if (objectId.endsWith('_wake_word_2') || objectId.endsWith('_wakeword_2')) group.wakeWord2 ??= state;
      else group.wakeWord ??= state;
      break;
    }
    case 'lightRing': group.lightRing ??= state; break;
    case 'webUi': group.webUi ??= state; break;
    case 'sendspin': group.sendspin ??= state; break;
    case 'update': group.update ??= state; break;
    case 'lastHeard': group.lastHeard ??= state; break;
    case 'lastReply': group.lastReply ??= state; break;
    default: break;
  }
}

/** The one entity that proves a state belongs to an adopted Echo/hassmic node. */
function anchorNode(state: EchoState): { node: string; kind: 'dropIn' | 'satellite' } | null {
  const objectId = objectIdOf(state.entity_id);
  const domain = domainOf(state.entity_id);
  if (domain === 'sensor') {
    const dropIn = /^(.+)_drop_in$/.exec(objectId);
    if (dropIn) return { node: dropIn[1], kind: 'dropIn' };
  }
  if (domain === 'assist_satellite') {
    return { node: objectId.replace(/_assist_satellite$/, ''), kind: 'satellite' };
  }
  return null;
}

function entityToState(entity: EspHomeDeviceEntity): EchoState {
  return {
    entity_id: entity.entity_id,
    state: entity.state,
    friendly_name: entity.name ?? undefined,
    attributes: entity.attributes,
  };
}

function findWakeWordEntities(entities: EchoState[]): { primary?: EchoState; secondary?: EchoState } {
  const wakeWords = entities.filter((state) => {
    const domain = domainOf(state.entity_id);
    if (!PURPOSE_DOMAINS.wakeWord.includes(domain)) return false;
    const objectId = objectIdOf(state.entity_id);
    return PURPOSE_SUFFIXES.wakeWord.some((suffix) => objectId.endsWith(suffix));
  }).sort((a, b) => a.entity_id.localeCompare(b.entity_id));
  let primary: EchoState | undefined;
  let secondary: EchoState | undefined;
  for (const state of wakeWords) {
    const objectId = objectIdOf(state.entity_id);
    if (objectId.endsWith('_wake_word_2') || objectId.endsWith('_wakeword_2')) secondary ??= state;
    else primary ??= state;
  }
  return { primary, secondary };
}

function firstBySuffix(entities: EchoState[], purpose: string): EchoState | undefined {
  const domains = PURPOSE_DOMAINS[purpose] ?? [];
  const suffixes = PURPOSE_SUFFIXES[purpose] ?? [];
  return entities.find((state) => domains.includes(domainOf(state.entity_id))
    && suffixes.some((suffix) => objectIdOf(state.entity_id).endsWith(suffix)));
}

function findByExactObjectSuffix(entities: EchoState[], domain: string, suffix: string): EchoState | undefined {
  return entities.find((state) => domainOf(state.entity_id) === domain && objectIdOf(state.entity_id).endsWith(suffix));
}

/**
 * Group a Home Hub entity snapshot into one row per adopted Echo/hassmic node.
 * States without an anchor (a `sensor.*_drop_in` or `assist_satellite.*`) are
 * ignored; a node with no known service is still returned with null controls.
 *
 * Kept for compatibility with callers that discover echo rooms from entity
 * states alone (Family calls, display kiosk).
 */
export function extractEchoFleet(states: EchoState[]): EchoDeviceSummary[] {
  const groups = new Map<string, Group>();
  const byId = new Map(states.map((state) => [state.entity_id.toLowerCase(), state]));

  for (const state of states) {
    const anchor = anchorNode(state);
    if (!anchor) continue;
    const group = groups.get(anchor.node) ?? {};
    if (anchor.kind === 'dropIn') group.dropIn ??= state;
    else group.satellite ??= state;
    groups.set(anchor.node, group);
  }

  for (const state of states) {
    const domain = domainOf(state.entity_id);
    const objectId = objectIdOf(state.entity_id);
    if (domain === 'sensor' && objectId.endsWith('_drop_in_with')) {
      const node = objectId.slice(0, -'_drop_in_with'.length);
      const group = groups.get(node);
      if (group) group.dropInWith ??= state;
      continue;
    }
    if (domain === 'button' && objectId.endsWith('_end_drop_in')) {
      const node = objectId.slice(0, -'_end_drop_in'.length);
      const group = groups.get(node);
      if (group) group.endDropIn ??= state;
      continue;
    }
    if ((domain === 'switch' || domain === 'binary_sensor') && objectId.endsWith('_microphone')) {
      const node = objectId.slice(0, -'_microphone'.length);
      const group = groups.get(node);
      if (group) group.microphone ??= state;
      continue;
    }
    if (domain === 'binary_sensor' && objectId.endsWith('_last_request_whispered')) {
      const node = objectId.slice(0, -'_last_request_whispered'.length);
      const group = groups.get(node);
      if (group) group.whisper ??= state;
      continue;
    }
    for (const [purpose, suffixes] of Object.entries(PURPOSE_SUFFIXES)) {
      if (!PURPOSE_DOMAINS[purpose]?.includes(domain)) continue;
      const suffix = suffixes.find((candidate) => objectId.endsWith(candidate));
      if (!suffix) continue;
      const node = objectId.slice(0, -suffix.length);
      const group = groups.get(node);
      if (group) assign(group, purpose, state);
      break;
    }
  }

  return [...groups.entries()]
    .map(([node, group]): EchoDeviceSummary => {
      const dropInAttrs = attrs(group.dropIn);
      const satelliteAttrs = attrs(group.satellite);
      const named = (text(group.satellite?.friendly_name)
        ?? text(satelliteAttrs.friendly_name)
        ?? dropInName(text(group.dropIn?.friendly_name) ?? text(dropInAttrs.friendly_name) ?? '')
        ?? '') || prettyName(node);
      const wakeWord = usefulState(group.wakeWord);
      const wakeWord2 = usefulState(group.wakeWord2);
      const webUiCandidate = usefulState(group.webUi)
        ?? text(attrs(group.webUi).url)
        ?? text(attrs(group.webUi).address);
      const online = [group.satellite, group.dropIn]
        .filter((state): state is EchoState => Boolean(state))
        .every((state) => state.state !== 'unavailable' && state.state !== 'unknown');

      const bt = (domain: string, suffix: string): EchoState | undefined =>
        byId.get(`${domain}.${node}_${suffix}`);
      const pairing = bt('switch', 'bluetooth_pairing') ?? bt('switch', 'pairing');
      const disconnect = bt('button', 'bluetooth_disconnect');
      const connected = usefulState(bt('sensor', 'bluetooth_device'));

      return {
        node,
        name: dropInName(named) || prettyName(node),
        satelliteEntityId: group.satellite?.entity_id ?? null,
        dropInEntityId: group.dropIn?.entity_id ?? null,
        endDropInEntityId: group.endDropIn?.entity_id ?? null,
        dropInState: normaliseDropInState(group.dropIn?.state ?? dropInAttrs.state),
        dropInWith: usefulState(group.dropInWith)
          ?? text(dropInAttrs.drop_in_with)
          ?? text(dropInAttrs.with)
          ?? text(dropInAttrs.caller)
          ?? text(dropInAttrs.peer),
        dndEntityId: group.dnd?.entity_id ?? null,
        dndOn: on(group.dnd?.state),
        muteEntityId: group.mute?.entity_id ?? group.microphone?.entity_id ?? null,
        muted: on(group.mute?.state) || group.microphone?.state === 'off',
        wakeWordEntityId: group.wakeWord?.entity_id ?? null,
        wakeWord,
        wakeWordOptions: optionsFromState(group.wakeWord, wakeWord),
        lightRingEntityId: group.lightRing?.entity_id ?? null,
        webUiUrl: isSafeHttpUrl(webUiCandidate) ? webUiCandidate : null,
        sendspinAddress: safeSendspinAddress(
          usefulState(group.sendspin) ?? text(attrs(group.sendspin).address),
        ),
        updateEntityId: group.update?.entity_id ?? null,
        updateAvailable: on(group.update?.state),
        installedVersion: text(attrs(group.update).installed_version),
        latestVersion: text(attrs(group.update).latest_version),
        lastHeard: usefulState(group.lastHeard),
        lastReply: usefulState(group.lastReply),
        whisperEnabled: Boolean(group.whisper),
        online,
        btPairingEntityId: pairing?.entity_id ?? null,
        btPairingOn: on(pairing?.state),
        btDisconnectEntityId: disconnect?.entity_id ?? null,
        btConnectedDevice: connected,
        ...(wakeWord2 ? { wakeWord2, wakeWord2Options: optionsFromState(group.wakeWord2, wakeWord2) } : {}),
      } as EchoDeviceSummary & { wakeWord2?: string | null; wakeWord2Options?: string[] };
    })
    .sort((a, b) => a.name.localeCompare(b.name));
}

/** Build device rows for the ESPHome devices section from hardware + entities. */
export function buildEspHomeDevices(
  devices: EspHomeHardwareDevice[],
  entitiesByDevice: Record<string, EspHomeDeviceEntity[] | undefined>,
): EspHomeDeviceSummary[] {
  return devices
    .filter((device) => isEspHomeDomain(device))
    .map((device) => {
      const rawEntities = (entitiesByDevice[device.id] ?? []).map(entityToState);
      const satellite = rawEntities.find((state) => domainOf(state.entity_id) === 'assist_satellite');
      const dropIn = rawEntities.find((state) => domainOf(state.entity_id) === 'sensor' && objectIdOf(state.entity_id).endsWith('_drop_in'));
      const node = (satellite ? anchorNode(satellite)?.node : null)
        ?? (dropIn ? anchorNode(dropIn)?.node : null)
        ?? null;
      const dropInWith = findByExactObjectSuffix(rawEntities, 'sensor', '_drop_in_with');
      const endDropIn = findByExactObjectSuffix(rawEntities, 'button', '_end_drop_in');
      const microphone = findByExactObjectSuffix(rawEntities, 'switch', '_microphone')
        ?? findByExactObjectSuffix(rawEntities, 'binary_sensor', '_microphone');
      const dnd = firstBySuffix(rawEntities, 'dnd');
      const mute = firstBySuffix(rawEntities, 'mute');
      const wakeWords = findWakeWordEntities(rawEntities);
      const lightRing = firstBySuffix(rawEntities, 'lightRing');
      const webUi = firstBySuffix(rawEntities, 'webUi');
      const btPairing = findByExactObjectSuffix(rawEntities, 'switch', '_bluetooth_pairing')
        ?? findByExactObjectSuffix(rawEntities, 'switch', '_pairing');
      const btDisconnect = findByExactObjectSuffix(rawEntities, 'button', '_bluetooth_disconnect');
      const btConnected = findByExactObjectSuffix(rawEntities, 'sensor', '_bluetooth_device');
      const update = rawEntities.find((state) => domainOf(state.entity_id) === 'update');
      const dropInAttrs = attrs(dropIn);
      const wakeWord = usefulState(wakeWords.primary);
      const wakeWord2 = usefulState(wakeWords.secondary);
      const webUiCandidate = usefulState(webUi) ?? text(attrs(webUi).url) ?? text(attrs(webUi).address);
      const online = device.status !== 'offline' && device.status !== 'not_loaded';

      return {
        deviceId: device.id,
        name: deviceDisplayName(device),
        model: device.model ?? null,
        area: device.area ?? null,
        online,
        isEcho: isHassmicEchoModel(device.model),
        node,
        satelliteEntityId: satellite?.entity_id ?? null,
        dropInEntityId: dropIn?.entity_id ?? null,
        endDropInEntityId: endDropIn?.entity_id ?? null,
        dropInState: normaliseDropInState(dropIn?.state ?? dropInAttrs.state),
        dropInWith: usefulState(dropInWith)
          ?? text(dropInAttrs.drop_in_with)
          ?? text(dropInAttrs.with)
          ?? text(dropInAttrs.caller)
          ?? text(dropInAttrs.peer),
        dndEntityId: dnd?.entity_id ?? null,
        dndOn: on(dnd?.state),
        muteEntityId: mute?.entity_id ?? microphone?.entity_id ?? null,
        muted: on(mute?.state) || microphone?.state === 'off',
        wakeWordEntityId: wakeWords.primary?.entity_id ?? null,
        wakeWord,
        wakeWordOptions: optionsFromState(wakeWords.primary, wakeWord),
        wakeWord2EntityId: wakeWords.secondary?.entity_id ?? null,
        wakeWord2,
        wakeWord2Options: optionsFromState(wakeWords.secondary, wakeWord2),
        lightRingEntityId: lightRing?.entity_id ?? null,
        lightRingOn: on(lightRing?.state),
        webUiUrl: isSafeHttpUrl(webUiCandidate) ? webUiCandidate : null,
        btPairingEntityId: btPairing?.entity_id ?? null,
        btPairingOn: on(btPairing?.state),
        btDisconnectEntityId: btDisconnect?.entity_id ?? null,
        btConnectedDevice: usefulState(btConnected),
        updateEntityId: update?.entity_id ?? null,
        updateAvailable: on(update?.state),
        installedVersion: text(attrs(update).installed_version),
        latestVersion: text(attrs(update).latest_version),
      };
    })
    .sort((a, b) => a.name.localeCompare(b.name));
}

export function espHomeUpdateCount(devices: EspHomeDeviceSummary[]): number {
  return devices.filter((device) => device.updateAvailable && device.updateEntityId).length;
}
