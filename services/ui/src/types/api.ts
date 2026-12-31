/**
 * API TypeScript Interfaces
 * Synchronized with backend schemas in services/gateway/schemas.py
 */

export interface ServiceDetail {
  git_sha?: string;
  start_time?: number | null;
}

export interface HealthStatus {
  status: 'READY' | 'DEGRADED' | 'NOT_READY';
  services: Record<string, string>;
  service_details?: Record<string, ServiceDetail>;
}

export interface ServiceInfo {
  service: string;
  version: string;
  git_sha: string;
  git_branch: string;
  build_date: string;
}

export interface LogEntry {
  id?: number;
  timestamp: string;
  service: string;
  level: string;
  message: string;
  audit?: boolean;
  context?: Record<string, unknown> | null;
}

/** One fault group from the logging service (services/logging/faults.py):
 *  the same problem, counted across the last 30 days. */
export interface FaultEntry {
  fingerprint: string;
  service: string;
  message: string;
  count_today: number;
  count_total: number;
  first_seen: number;
  last_seen: number;
  state: 'new' | 'known' | 'solved';
}

/** The readiness board: the same answer /health/ready gives (gateway/readiness.py). */
export interface ReadinessBoard {
  status: string;
  services: Record<string, string>;
  service_details?: Record<string, ServiceDetail>;
  inventory?: { source?: string; error?: string; as_of?: number };
  config?: {
    functional?: boolean;
    degraded?: boolean;
    critical_failures?: string[];
    required_failures?: string[];
    summary?: string;
  };
}

/** An announcement whose targets missed it and await the outbox's one retry. */
export interface FailedAnnouncement {
  announce_id: string;
  message: string;
  user?: string | null;
  room?: string | null;
  targets: string[];
  missed: string[];
  attempts: number;
  next_attempt?: string | null;
  expires_at?: string | null;
  digest_sent: boolean;
  emergency_bypass: boolean;
}

/** A timer automation parked after its dispatch attempt budget ran out. */
export interface ParkedTimer {
  id: string;
  title?: string | null;
  user_id?: string | null;
  recurrence?: string | null;
  attempts: number;
  max_attempts?: number | null;
  last_status?: string | null;
  last_error?: string | null;
  failed_at?: string | null;
  expires_at?: string | null;
}

/** One outbound circuit breaker's state (services/common/circuit_breaker.py). */
export interface BreakerSnapshot {
  name: string;
  state: string;
  failures: number;
  fail_max: number;
  reset_timeout_s: number;
  retry_after_s: number;
}

/** The combined admin view (GET /api/admin/health-overview, gateway/health_overview.py). */
export interface HealthOverview {
  generated_at: string;
  readiness: ReadinessBoard | null;
  failed_announcements: FailedAnnouncement[];
  parked_timers: ParkedTimer[];
  breakers: BreakerSnapshot[];
  audit_events: LogEntry[];
  /** Per-section failure notes; the view stays usable when one source is down. */
  errors: Record<string, string>;
}

export interface Workspace {
  id: string;
  display_name: string;
  local_path: string;
  resolved_path?: string | null;
  available?: boolean;
  nextcloud_path?: string | null;
  repo_url?: string | null;
  git_remote?: string | null;
  default_branch?: string | null;
  sync_mode: string;
  scope: string;
  capabilities: string[];
  owner_user?: string | null;
  is_default?: boolean;
  privacy?: 'private' | 'dev';
  /** True when the workspace is backed by a Nextcloud sync; Curator linking is refused. */
  nextcloud_synced?: boolean | null;
  curator_worktree?: string | null;
  /** What it is used for; none means nobody has chosen yet. */
  mode?: WorkspaceMode | null;
  auto_pull_enabled: boolean;
  auto_backup_enabled?: boolean;
  webhook_token?: string | null;
  quarantined?: boolean;
  last_raven_mission_id?: number | null;
  excludes?: string[];
  created_at?: string | null;
  /** Identity user whose Nextcloud account backs the sync (set on first sync). */
  sync_owner?: string | null;
  last_sync_at?: string | null;
  last_sync_status?: 'ok' | 'conflicts' | 'error' | null;
  last_sync_error?: string | null;
  quota_mb?: number | null;
}

export interface WorkspaceStorageWorkspaceRow {
  workspace_id: string;
  display_name: string;
  owner_user?: string | null;
  quota_mb?: number | null;
  used_bytes: number;
  file_count: number;
  artifact_count: number;
}

export interface WorkspaceStorageUserRow {
  username: string;
  workspace_count: number;
  used_bytes: number;
  quota_mb?: number | null;
}

export interface WorkspaceStorageSummaryResponse {
  status: string;
  workspaces: WorkspaceStorageWorkspaceRow[];
  users: WorkspaceStorageUserRow[];
}

export interface UserWorkspaceQuotaRow {
  username: string;
  quota_mb?: number | null;
  updated_at?: string | null;
  updated_by?: string | null;
}

/**
 * Where a workspace's files live. Both git modes are git-only; "git" follows its
 * remote (push webhooks fast-forward it), local_git_authoritative does not.
 */
export type WorkspaceMode = 'everything' | 'music' | 'writing' | 'code' | 'pictures' | 'slides' | 'games' | 'social';

export type WorkspaceSyncMode = 'local_git_authoritative' | 'git' | 'nextcloud' | 'git_and_nextcloud';
export type WorkspaceSyncDirection = 'both' | 'push' | 'pull';

export interface WorkspaceSyncResult {
  direction: WorkspaceSyncDirection;
  remote_root: string;
  dry_run: boolean;
  uploaded: string[];
  downloaded: string[];
  deleted_local: string[];
  deleted_remote: string[];
  created_local_dirs: string[];
  created_remote_dirs: string[];
  conflicts: { path: string; remote_copy: string }[];
  errors: { path: string; error: string }[];
  bytes_uploaded: number;
  bytes_downloaded: number;
  changed: boolean;
}

export interface WorkspaceSyncResponse {
  status: string;
  workspace_id: string;
  result: WorkspaceSyncResult;
}

export interface WorkspaceUploadResponse {
  status: 'SUCCESS' | 'PARTIAL';
  workspace_id: string;
  relative_path: string;
  uploaded: { relative_path: string; size: number; sha256: string; created: boolean }[];
  skipped: { relative_path: string; skipped: true; reason: string }[];
  created_dirs: string[];
  errors: { relative_path: string; error: string }[];
  bytes_written: number;
}

export type WorkspaceListResponse =
  | Workspace[]
  | {
      status?: string;
      workspaces?: Workspace[];
    };

export type FamilyRole = 'father' | 'mother' | 'child' | 'teen' | 'adult_child' | 'other';

export interface UserProfileRaw {
  mail_user?: string;
  /** The account's canonical email (OIDC email claim resolves from this). */
  email?: string | null;
  /** The mailbox's full address on the household Mailcow. */
  mailcow_address?: string | null;
  /** The member's own mobile number (E.164). A parent's is what their locked child may still call. */
  phone_number?: string | null;
  id: string | number;
  username: string;
  display_name?: string;
  full_name?: string;
  role?: 'admin' | 'user';
  is_admin?: boolean;
  is_system_default?: boolean;
  /** False when the account has no password at all: it cannot sign in. */
  has_password?: boolean;
  /** Whether the account still signs in with the seeded admin password. */
  has_default_password?: boolean;
  /** A test account (kept out of household lists; admins see it with a badge). */
  is_test_account?: boolean;
  /** The account shared devices act as when they recognise nobody (admins see it with a badge). */
  is_household?: boolean;
  family_role?: FamilyRole;
  mother_username?: string | null;
  /** Derived: child/teen. Their activity sharing cannot be switched off. */
  is_minor?: boolean;
  sharing_locked?: boolean;
  /** Account boundary: "family" (household member) or "external" (outside person). */
  account_scope?: 'family' | 'external' | string;
  /** App identifiers an external account may access (e.g. ["games"]). */
  allowed_apps?: string[] | null;
  /** Roles this user holds, and the permissions they add up to (all for an admin). */
  role_ids?: number[];
  permissions?: string[];
  /** Credential fields that hold a saved value (names only, never values). */
  saved_credentials?: string[];
  nextcloud_url?: string | null;
  nextcloud_user?: string | null;
  ha_url?: string | null;
  github_url?: string | null;
  github_user?: string | null;
  gitlab_url?: string | null;
  gitlab_user?: string | null;
  git_url?: string | null;
  git_user?: string | null;
  /** Branch patterns Jarvis must never push to directly (GitHub > Protected Branches). */
  forbidden_branches?: string[] | null;
  audiobookshelf_url?: string | null;
  audiobookshelf_user?: string | null;
  audiobookshelf_api_key?: string | null;
  mass_url?: string | null;
  mass_token?: string | null;
  skylight_url?: string | null;
  skylight_email?: string | null;
  skylight_enabled?: boolean;
  voice_fingerprint?: string | null;
  voice_id?: string | null;
  avatar_url?: string | null;
  /** The family chat conversation to open on launch. */
  chat_default_token?: string | null;
  /** "preset:<id>", "upload:<version>", or null for initials. */
  avatar?: string | null;
  /** Skylight for this user: household account set up and switched on for them. */
  skylight_status?: 'connected' | 'off' | 'not_set_up' | null;
  /** Whose abuse.ch Auth-Key this person's app checks use (GET /api/users/me): their own, the
   *  household default (the default user's), or none. Never the key. */
  abuse_ch_status?: 'own' | 'household' | 'not_set_up' | null;
  /** The book catalogues (Google Books, Open Library) as they apply to this person
   *  (GET /api/users/me). Never the key. */
  book_metadata_status?: BookCatalogues | null;
  /** A partial update of the catalogue settings (PATCH): merged over what is saved; null follows the household. */
  book_metadata?: BookCatalogueSettings | null;
  /** Reading level vocabulary preset for children/teens, set by parents. Values: "child", "teen", "adult". */
  reading_level?: 'child' | 'teen' | 'adult' | null;
  [key: string]: unknown;
}

export type BookCatalogueId = 'google_books' | 'open_library';

/** What a person can set for the book catalogues (services/common/book_metadata.py). */
export interface BookCatalogueSettings {
  google_books_enabled?: boolean | null;
  open_library_enabled?: boolean | null;
  open_library_email?: string | null;
  order?: BookCatalogueId[] | null;
}

/** Where a setting came from: the person, the household (the default user), or the built-in default. */
export type BookSettingFrom = 'own' | 'household' | 'default';

export interface BookCatalogueSource {
  name: string;
  enabled: boolean;
  enabled_from: BookSettingFrom;
  /** Asked on a lookup: on, with what it needs. */
  ready: boolean;
  /** Why it is not asked, in words to show as is ("" when ready). */
  reason: string;
  /** Google Books: whether a key applies, and whose. */
  key_set?: boolean;
  key_source?: 'own' | 'household' | 'absent';
  /** Open Library: the contact email its User-Agent names. */
  contact_email?: string;
  contact_email_from?: BookSettingFrom;
  /** The library page's status (GET /api/library/catalogues): this catalogue's last answer. */
  last?: { ok: boolean; error: string | null; at: string };
}

export interface BookCatalogues {
  order: BookCatalogueId[];
  order_from?: BookSettingFrom;
  sources: Partial<Record<BookCatalogueId, BookCatalogueSource>>;
  /** Set when the settings could not be read: no catalogue is asked. */
  error?: string;
}

/** One Test button press: the exact outcome. */
export interface BookCatalogueTest {
  ok: boolean;
  source: BookCatalogueId;
  status: number | null;
  message: string;
}

/** Which catalogues a lookup asked, used (matched the book), skipped and why, and which answered with an error. */
export interface BookCatalogueReport {
  asked: string[];
  used: string[];
  skipped: { source: string; reason: string }[];
  errors: { source: string; error: string }[];
  message?: string;
}

/**
 * Services a user may borrow from the system default user when they have no
 * credentials of their own. Grants are per service, admin-only and revocable
 * (see docs/PER_USER_CREDENTIALS.md).
 */
export type ShareableService = 'home_assistant' | 'music_assistant' | 'audiobookshelf' | 'nextcloud';

export interface CredentialShares {
  username: string;
  services: ShareableService[];
  granted_by?: string | null;
  granted_at?: string | null;
  note?: string | null;
  shared_owner?: string | null;
}

/** A song being written by the audio server's music queue. */
export interface SongJob {
  id: string;
  status: 'queued' | 'running' | 'done' | 'error' | 'cancelled';
  /** Place in line while queued (1 = next). */
  position?: number | null;
  progress?: { done: number; total: number; section: string };
  sections?: string[];
  error?: string;
  /** Present once done: a playable data URL. */
  audio_url?: string;
  meta?: { duration_s?: number; device?: string; fell_back_to_cpu?: boolean; elapsed_s?: number };
}

/** The signed-in user's voice enrollment (identity /api/users/me/voice). */
export interface VoiceStatus {
  enrolled: boolean;
  samples: number;
  min_samples: number;
  max_samples: number;
  /** Lowest take-to-profile similarity; null with fewer than two takes. */
  consistency: number | null;
  model: string;
  updated_at: string | null;
  /** Sentences taught at the user's voice satellite, held until they approve them. */
  pending?: VoicePending[];
}

/** Satellite takes held for the user's approval (identity VoicePendingEnrolment). */
export interface VoicePending {
  id: string;
  satellite: string | null;
  samples: number;
  created_at: string;
}

export interface VoiceCandidate {
  username: string;
  name: string;
  score: number;
}

/** Score spread of one side of a calibration (scores only, never a signature). */
export interface ScoreSpread {
  n: number;
  min: number;
  p10: number;
  median: number;
  max: number;
}

/** The household's calibrated voice threshold (identity voice.calibrate). */
export interface VoiceCalibration {
  status: 'default' | 'single' | 'separated' | 'overlap';
  threshold: number;
  margin: number;
  people: number;
  same_speaker: ScoreSpread | null;
  other_speaker: ScoreSpread | null;
  per_person: Array<{ username: string; samples: number; same_min: number; group: string }>;
  calibrated_at?: string;
}

/** A command heard at someone's own satellite, waiting for an admin to approve it as their voice. */
export interface VoiceSampleCandidate {
  id: number;
  username: string;
  name: string;
  score: number | null;
  runner_up: number | null;
  speech_seconds: number | null;
  satellite: string | null;
  created_at: string;
}

export interface VoiceAdminPerson {
  username: string;
  name: string;
  family_role: string | null;
  samples: number;
  auto_samples: number;
  satellite_samples: number;
  enrolled: boolean;
  consistency: number | null;
}

export interface VoiceAdminOverview {
  calibration: VoiceCalibration;
  min_samples: number;
  people: VoiceAdminPerson[];
  candidates: VoiceSampleCandidate[];
  /** Voices nobody enrolled that keep talking to one satellite: counts only, never a recording. */
  new_voices?: NewVoiceSeen[];
}

/** An anonymous voice heard at a satellite this week (identity new_voices): never a profile. */
export interface NewVoiceSeen {
  id: string;
  device: string;
  label: string | null;
  visits_week: number;
  last_heard: string;
}

/** HomeHub's whisper mode (GET/PUT /api/dashboard/voice/settings). */
export interface WhisperModeSettings {
  enabled: boolean;
  /** The satellite's volume (0 to 1) for a whispered command's reply. */
  volume: number;
  /** How much quieter than the satellite's usual speech counts as whispering. */
  level_drop_db: number;
}

export interface HubVoiceSettings {
  whisper: WhisperModeSettings;
  defaults: { whisper: WhisperModeSettings };
  level_drop_range_db: [number, number];
}

/** A voice satellite, speaker or TV HomeHub knows, and whom it is assigned to. */
export interface HubDevice {
  device_key: string;
  hardware_id: string;
  hub_device_id: string | null;
  kind: 'voice_satellite' | 'speaker' | 'tv';
  label: string;
  entity_ids: string[];
  owner_username: string | null;
  owner_name: string | null;
  /** Everyone assigned to the device; empty means shared. */
  assigned_usernames?: string[];
  assigned_people?: { username: string; name: string }[];
  assignment: 'person' | 'shared' | 'multi';
  room: string | null;
  hub_area: string | null;
  manufacturer: string | null;
  model: string | null;
  last_seen_at: string | null;
  archived_at: string | null;
}

/** A "who is speaking?" answer, scored against everyone enrolled. */
export interface VoiceCheck {
  matched: boolean;
  matched_username: string | null;
  matched_name: string | null;
  score: number | null;
  threshold: number;
  margin: number | null;
  candidates: VoiceCandidate[];
  is_me: boolean;
}

/** The voices a person may choose (GET /api/tts/voices), and Jarvis's own. */
export interface TtsVoices {
  voices: string[];
  featured: { id: string; name: string }[];
  default: string;
}

export interface UserProfile extends UserProfileRaw {
  full_name?: string;
  /** The voice Jarvis speaks to this person with; null is Jarvis's own (Settings > Voice). */
  preferred_tts_voice?: string | null;
  /** The assistant persona/character mode (e.g., "balaams-donkey", "noahs-ark"). */
  persona?: string | null;
  /** Reading level vocabulary preset for children/teens, set by parents. Values: "child", "teen", "adult". */
  reading_level?: 'child' | 'teen' | 'adult' | null;
  role: 'admin' | 'user';
  is_admin: boolean;
  voice_id?: string | null;
}

/** Minimal response from PUT /api/users/{username}/persona */
export interface PersonaResponse {
  username: string;
  persona: string | null;
  managed_by_parent: boolean;
  can_change: boolean;
}

/** Minimal response from PUT /api/users/{username}/reading-level */
export interface ReadingLevelResponse {
  username: string;
  reading_level: 'child' | 'teen' | 'adult' | null;
}

/** Minimal response from GET /api/users/{username}/persona */
export interface PersonaGetResponse {
  username: string;
  persona: string | null;
  managed_by_parent: boolean;
  can_change: boolean;
}

/** Minimal response from GET /api/users/{username}/reading-level */
export interface ReadingLevelGetResponse {
  username: string;
  reading_level: 'child' | 'teen' | 'adult' | null;
}

export interface APIKey {
  id: string | number;
  label: string;
  prefix: string;
  created_at?: string;
  key?: string;
  owner_username?: string;
  owner_id?: number;
}

export interface DiscoveredUser {
  username: string;
  source: string;
  display_name?: string;
  email?: string;
  ha_person_id?: string;
  nc_username?: string;
  abs_username?: string;
  mail_address?: string;
  mailcow_address?: string;
  mail_active?: boolean;
}

/** A named set of permissions given to users (services/identity/roles.py). */
export interface Role {
  id: number;
  name: string;
  description: string;
  permissions: string[];
  /** Seeded by Jarvis: can be edited, not deleted. */
  builtin: boolean;
  /** Seed key for a built-in role, e.g. `mother` or `teen`; null otherwise. */
  builtin_key?: string | null;
  /** Built-in role automatically held by every account (for example Weather). */
  auto_member?: boolean;
  members: string[];
}

export interface RoleCatalog {
  /** Every permission a role can hold, with what it allows. */
  permissions: { key: string; description: string }[];
  /** The permissions the Household role may hold; the rest are refused for it. */
  household_permissions?: string[];
  roles: Role[];
}

/** One user's use of a Home Assistant entity; a device can have several. */
export interface DeviceAssignment {
  id: number;
  device_id: string;
  user_id: number;
  username: string;
  revoked?: boolean;
}

/**
 * An account an activity-sharing grant may name.
 *
 * Deliberately narrower than {@link UserProfile}: this is what a non-admin
 * needs to build the share picker, and it carries no integration URLs,
 * credential fields, voice fingerprint or API key.
 */
export interface ShareRecipient {
  username: string;
  display_name: string;
}

/** A safe household-roster entry for the family-role editor. */
/** One day of phone usage as the phone reported it (times are epoch ms). */
export interface UsageDay {
  day: string;
  millis: number;
  first_use: number | null;
  last_use: number | null;
  sessions: number;
  source?: string;
  apps?: Array<{ package: string; millis: number; last_use?: number | null }>;
}

/** What someone does most inside Jarvis (Phase 10), derived from their own feed. */
export interface JarvisUse {
  days: number;
  window_start: string;
  has_data: boolean;
  total: number;
  top: Array<{ label: string; count: number }>;
}

export type WebFilterCategory = 'social' | 'gaming' | 'streaming' | 'chat' | 'gambling' | 'vpn';

export interface WebFilterRules {
  enabled?: boolean;
  /** Adult and malware sites blocked by the family-safe resolver. */
  adult?: boolean;
  safe_search?: boolean;
  lockdown?: boolean;
  categories?: WebFilterCategory[];
  block?: string[];
  allow?: string[];
  /** Sites a parent allowed for a while ("ask a parent"): domain to when it runs out. */
  allow_until?: Record<string, string>;
}

export type OsUpdatePolicyType = 'default' | 'automatic' | 'windowed' | 'postpone';

export interface OsUpdatePolicy {
  policy?: OsUpdatePolicyType;
  window_start_min?: number;
  window_end_min?: number;
}

export interface WifiNetworkConfig {
  ssid: string;
  password?: string;
  hidden?: boolean;
  security?: 'open' | 'wpa2' | 'wpa3' | 'wep';
}

export interface CaCertConfig {
  alias: string;
  cert_pem: string;
  enabled?: boolean;
}

/** The kinds of permission a parent can approve first, app by app. */
export type PermissionGroup = 'location' | 'camera' | 'microphone' | 'contacts' | 'sms' | 'phone' | 'photos' | 'calendar' | 'nearby';

/** A parent's screen-time rules for a member (all optional). */
export type Weekday = 'mon' | 'tue' | 'wed' | 'thu' | 'fri' | 'sat' | 'sun';

export interface ScreenRules {
  daily_limit_min?: number;
  weekend_limit_min?: number;
  /** The weekly schedule: a day's own limit, over the daily and weekend ones. */
  day_limits?: Partial<Record<Weekday, number>>;
  bedtime_start?: string;
  bedtime_end?: string;
  school_start?: string;
  school_end?: string;
  school_days?: string[];
  always_allowed?: string[];
  /** App control: packages switched off, and per-app daily minutes. */
  blocked_apps?: string[];
  /** Packages a parent queued for remote uninstall on the phone. */
  uninstall_apps?: string[];
  /** Packages a parent queued or pre-approved for installation on the phone. */
  install_apps?: string[];
  /** COSU dedicated kiosk mode: only Jarvis, always_allowed and kiosk_apps may run. */
  kiosk_mode?: boolean;
  kiosk_apps?: string[];
  app_limits?: Record<string, number>;
  /** Apps a parent allowed for a while ("ask a parent"): package to when it runs out. */
  app_allow_until?: Record<string, string>;
  /** The phone's web filter: on/off, family-safe resolver, safe search, own lists. */
  web_filter?: WebFilterRules;
  /** New apps wait for a parent's OK (on unless switched off). */
  install_approval?: boolean;
  /** Kinds of permission an app may get only once a parent approves it. */
  permission_gating?: PermissionGroup[];
  /** Content monitoring: how serious a concern must be to notify a parent at once (the child's default). */
  monitoring?: NotifyLevel;
  /** Each parent's own choice of the same, by username. */
  notify_levels?: Record<string, NotifyLevel>;
  /** Photo and video safety scanning (Bark / Qustodio style). */
  photo_scan?: boolean;
  /** Place arrival / departure geofence alerts per zone. */
  geofence_alerts?: Record<string, { arrive?: boolean; depart?: boolean }>;
  /** Notice categories a minor may switch off themselves (a parent allow-list). */
  notification_toggle_allowed?: string[];
  /** Notice categories a parent has disabled (switched off) for a minor. */
  notification_disabled?: string[];
  /** System update policy configuration (MDM). */
  os_update_policy?: OsUpdatePolicy;
  /** Household Wi-Fi network configurations provisioned to devices. */
  wifi_networks?: WifiNetworkConfig[];
  /** Trusted CA root certificates provisioned to devices. */
  ca_certs?: CaCertConfig[];
  /** Strict always-on VPN lockdown (no internet without VPN). */
  vpn_lockdown?: boolean;
  paused?: boolean;
  paused_until?: string;
  /** Earned time: minutes for steps, exercise and parent-approved chores, capped a day. */
  earn?: EarnRules;
  /** Locked until today's chores are ticked off. */
  chores_first?: boolean;
  /** What Jarvis keeps open while the phone is locked (chat is always in). */
  locked_sections?: string[];
  /** Video call checks and the Video calls block; keys left out mean the defaults. */
  video_calls?: VideoCallRules;
}

/** A parent's video-call choices for one child (services/common/video_calls.py). */
export interface VideoCallRules {
  /** Screenshots of video calls go to the safety scanner (follows photo_scan when left out). */
  scan?: boolean;
  /** Seconds between screenshots of one call (15 to 600, default 45). */
  interval_s?: number;
  /** The most screenshots of one call (1 to 120, default 20). */
  max_frames?: number;
  /** Frames, each confirmed by a second check, needed before a parent is told (2 to 10, default 2). */
  corroborate_frames?: number;
  /** Blocks every video-call app and site in the lists. */
  block?: boolean;
  /** The parent's own app list (packages); left out means the shipped defaults. */
  apps?: string[];
  /** The parent's own site list (domains); left out means the shipped defaults. */
  sites?: string[];
}

/** The video-call settings as the server resolved them (defaults filled in). */
export interface VideoCallState {
  scan: boolean;
  interval_s: number;
  max_frames: number;
  corroborate_frames: number;
  block: boolean;
  apps: string[];
  sites: string[];
  custom_apps: boolean;
  custom_sites: boolean;
  /** App names by package, for the shipped apps. */
  labels: Record<string, string>;
}

/** One part of Jarvis a parent can leave open while the phone is locked. */
export interface LockedSectionChoice {
  id: string;
  label: string;
  /** Always open (chat): shown, never switchable. */
  core: boolean;
  /** Open when a parent has not chosen. */
  default: boolean;
}

/** "Every steps_every steps earns steps_min minutes", and so on; any may be absent. */
export interface EarnRules {
  steps_every?: number;
  steps_min?: number;
  exercise_every?: number;
  exercise_min?: number;
  chore_min?: number;
  max_min?: number;
}

/** What one source earned today: its count (null when it could not be read). */
export interface EarnedPart {
  count: number | null;
  every: number;
  minutes: number;
  earned_min: number;
}

/** A ticked-off chore waiting for a parent to say it was done right. */
export interface ChoreCheck {
  id: number;
  username: string;
  day: string;
  chore_id: string;
  title: string;
  status: 'pending' | 'approved' | 'declined';
  decided_by?: string | null;
  created_at: string;
  decided_at?: string | null;
}

/** The live answer: time left and whether the phone should be locked now. */
export interface ScreenTimeStatus {
  username: string;
  day: string;
  rules: ScreenRules;
  can_manage: boolean;
  /** Whether the viewer sees the technical side (the father and admins; not the mother). */
  technical?: boolean;
  /** Whether the viewer may see calls, texts and message notifications (the parents only). */
  comms?: boolean;
  /** A minor's phone: Jarvis must stay installed and guarded (withheld from the mother). */
  protected?: boolean;
  /** The kinds of their phones and tablets ("phone", "tablet"), to word the page by. */
  device_kinds?: string[];
  /** What Jarvis keeps open while the phone is locked, as the server decided (chat first). */
  locked_sections?: string[];
  /** Every part a parent can choose from, for the Guardian editor. */
  locked_section_choices?: LockedSectionChoice[];
  /** Video call checks and the Video calls block, resolved. */
  video_calls?: VideoCallState;
  limit_min: number | null;
  used_min: number;
  bonus_min: number;
  remaining_min: number | null;
  bedtime_active: boolean;
  school_active: boolean;
  paused: boolean;
  locked: boolean;
  reason: 'paused' | 'bedtime' | 'school' | 'chores' | 'limit' | null;
  until: string | null;
  resets_at: string;
  /** Minutes earned today (steps, exercise, approved chores), after the day's cap. */
  earned_min?: number;
  earned?: { total_min: number; uncapped_min: number; max_min: number | null; parts: Partial<Record<'steps' | 'exercise' | 'chores', EarnedPart>> };
  /** Earned minutes left over from earlier this week (they reset on Monday). */
  banked_min?: number;
  chores_first?: boolean;
  /** Today's chores not yet ticked off (null when the chart could not be read). */
  chores_left?: number | null;
  /** Ticked-off chores waiting on a parent's OK. */
  chores_waiting?: Array<{ id: number; title: string; day: string }>;
  /** Apps closed now: switched off, or past their own minutes. */
  blocked_apps?: string[];
  app_minutes_left?: Record<string, number>;
  /** The next lock on its own, for the phone's one-minute warning. */
  next_lock_at?: string | null;
  next_lock_reason?: 'bedtime' | 'school' | 'chores' | 'limit' | null;
  install_approval?: boolean;
  uninstall_apps?: string[];
  install_apps?: string[];
  kiosk_mode?: boolean;
  kiosk_apps?: string[];
  permission_gating?: PermissionGroup[];
  os_update_policy?: OsUpdatePolicy;
  wifi_networks?: WifiNetworkConfig[];
  ca_certs?: CaCertConfig[];
  vpn_lockdown?: boolean;
  /** The allow list the web filter honours now (own list plus sites allowed for a while). */
  web_allow?: string[];
  /** The block list the web filter honours now (own list plus blocked categories). */
  web_block?: string[];
  /** The member's own 7-day screen-time summary (daily average, daily totals, top apps). */
  week?: {
    days_reported: number;
    total_min: number;
    daily_avg_min: number;
    days: Array<{ day: string; minutes: number }>;
    top_apps: Array<{ package: string; minutes: number }>;
  };
  /**
   * The member's own schedule windows as an offline snapshot, for the phone's
   * guard to enforce with no server (services/common/guard_schedule.py). Only
   * present when the phone asked with its own device_key; never on a page view.
   */
  offline_schedule?: GuardScheduleSnapshot;
}

/** One lock window in the snapshot's time zone; a start after the end runs overnight. */
export interface GuardScheduleWindow {
  start: string;
  end: string;
}

/**
 * The offline schedule snapshot a Guardian device caches and evaluates from
 * its own clock when the server is unreachable (docs/MDM.md). Usage limits
 * need the server (or local usage tracking); the windows are what a device
 * can enforce offline.
 */
export interface GuardScheduleSnapshot {
  version: string;
  /** Content hash of the windows/limits/zone: identical rules hash the same. */
  snapshot_id: string;
  /** When this copy was made (household time, ISO). */
  synced_at: string;
  /** The server's UTC instant for this sync: the trusted time reference. */
  server_time: string;
  /** The household IANA time zone the windows are written in. */
  timezone: string;
  bedtime?: GuardScheduleWindow | null;
  school?: (GuardScheduleWindow & { days: string[] }) | null;
  limits: {
    daily_limit_min: number | null;
    weekend_limit_min: number | null;
    day_limits: Record<string, number>;
  };
}

/** Linking the caller's own Spotify: set up on this server, and their link. */
export interface SpotifyStatus {
  configured: boolean;
  /** Settings an admin still has to fill in when not configured. */
  missing: string[];
  linked: boolean;
  account_name?: string;
  linked_at?: string;
  last_sync_at?: string | null;
  last_error?: string | null;
}

/** What a child's phone reported about Jarvis's protection (the father's and admins' only). */
export interface MemberGuardState {
  adminActive?: boolean;
  deviceOwner?: boolean;
  guardEnabled?: boolean;
  /** The lock's call filter role is granted: while locked, calls go only to the parents and 911. */
  callFilter?: boolean;
  /** Whether this phone offers the call filter role at all. */
  callFilterAvailable?: boolean;
  webFilterAllowed?: boolean;
  webFilterActive?: boolean;
  /** Android's strict Private DNS hostname ("" when none): it gets around the web filter. */
  privateDnsHost?: string;
  /** Installed apps that get around the web filter (closed while it is on). */
  bypassApps?: string[];
  usageAccess?: boolean;
  /** Notification access (media sessions, chat and social notifications). */
  notificationAccess?: boolean;
  /** Jarvis may post its own notices here (family chat, alerts); off means they never show. */
  jarvisNotifications?: boolean;
  /** Android lets Jarvis install its own updates ("Install unknown apps"). */
  installUpdates?: boolean;
  callLogAccess?: boolean;
  smsAccess?: boolean;
  activityAccess?: boolean;
  healthConnect?: string;
  /** Whether video call screenshots can be taken here: "ready", or why not. */
  videoCallCapture?: string;
  /** How the last video call screenshot went ("ok", "blank_screen", "screenshot_failed_N", ...). */
  videoCallLast?: string;
  videoCallLastAt?: string;
  reportedAt?: string;
}

/** One of a child's devices, with its technical side (family member page, Devices). */
export interface MemberDevice {
  device_key: string;
  kind: string;
  label: string;
  registered_by?: string;
  entity_id?: string | null;
  model: string | null;
  manufacturer: string | null;
  os_version: string | null;
  os_build: string | null;
  app_version: string | null;
  app_build: string | null;
  /** The device's latest location upload (ISO); background uploads, not app opens. */
  last_location_at?: string | null;
  esphome_version?: string | null;
  hardware?: string | null;
  platform?: 'android' | 'esphome' | string;
  last_ip_address: string | null;
  last_seen_at: string | null;
  first_seen_at: string | null;
  capabilities: { guard?: MemberGuardState } & Record<string, unknown>;
  battery: { at: string; pct: number | null; usb: boolean | null } | null;
}

export interface MemberDevices {
  username: string;
  devices: MemberDevice[];
  tamper: Array<{ event: string; at: string; extra: { event?: string; detail?: string }; device_key: string | null }>;
  /** Each parent: whether they set an offline unlock code. */
  offline_code: Record<string, boolean>;
}

/** One family device in the MDM inventory (HANDOVER.md Phase 12). */
export interface MdmDevice extends MemberDevice {
  /** The owner's username, or null for a device nobody has claimed yet. */
  owner_username: string | null;
  owner_display_name: string;
  /** Device-scoped notices queued for this phone, waiting for its next check-in. */
  pending_notices?: number;
}

/** A family member's row in the inventory: readable, or why it is not. */
export interface MdmMember {
  username: string;
  display_name: string;
  device_count: number | null;
  readable: boolean;
  reason: string | null;
}

/** The family PC installer (Jarvis Guard) the server holds for parents: GET /api/app-updates/windows/info. */
export interface WindowsInstallerInfo {
  available: boolean;
  version: string | null;
  sha256: string | null;
  git_sha: string | null;
  built_at: string | null;
  files: Array<{ name: string; size: number }>;
}

export interface MdmInventory {
  devices: MdmDevice[];
  members: MdmMember[];
  generated_at: string;
}

/** One device record in a duplicate suggestion (identity's DeviceRead, admin view). */
export interface DeviceIdentityRecord {
  device_key: string;
  kind: string;
  label: string;
  owner_username?: string | null;
  model?: string | null;
  manufacturer?: string | null;
  os_version?: string | null;
  os_build?: string | null;
  app_version?: string | null;
  hardware_id?: string | null;
  last_seen_at?: string | null;
  first_seen_at?: string | null;
  archived_at?: string | null;
}

/** A suggested pair that may be the same physical device. Never merged automatically. */
export interface DeviceDuplicatePair {
  keep: DeviceIdentityRecord;
  merge: DeviceIdentityRecord;
  reason: string;
  confidence: 'high' | 'medium';
  history_events: number;
  moves: string[];
}

export interface DeviceDuplicates {
  pairs: DeviceDuplicatePair[];
}

/** One file in a shared School or Library folder. */
export interface MdmSharedFile {
  name: string;
  size: number | null;
  sha256: string | null;
  content_type: string | null;
  uploaded_by: string | null;
  uploaded_at: string | null;
}

export interface MdmFolder {
  folder: 'school' | 'library';
  files: MdmSharedFile[];
  pushed_to: string[];
}

/** One book on the read-only family Library shelf (Calibre). */
export interface MdmLibraryBook {
  name: string;
  path: string;
  format: string;
  size: number | null;
}

/**
 * The Library set. A blank `calibre_library_path` is `configured: false` with a
 * reason; an unreachable shelf is `error`; neither is an empty shelf.
 */
export interface MdmLibraryListing {
  configured: boolean;
  books: MdmLibraryBook[];
  root?: string;
  count?: number;
  /** True when the shelf holds more books than one listing returns. */
  truncated?: boolean;
  reason?: string;
  error?: string;
}

/** One parent action in the MDM audit log (HANDOVER.md Phase 12). */
export interface MdmAuditEvent {
  at: string;
  action: string;
  actor: string;
  target: string | null;
  detail: Record<string, unknown>;
}

/** How serious a concern must be before a parent hears at once ("all": every level). */
export type NotifyLevel = 'all' | 'high' | 'severe' | 'off';

/** One thing content monitoring found on a child's phone. */
export interface GuardianConcern {
  id?: string;
  category: string;
  label: string;
  level: ConcernLevel;
  excerpt: string;
  context?: string;
  item?: string | null;
  feature?: string;
  action?: string;
  at?: string;
  file_name?: string;
  has_image?: boolean;
  image_kept_days?: number;
  review?: ConcernReview | null;
  human_review?: HumanConcernReview | null;
  /** The message the picture or voice note came in (the server's normalized shape). */
  message_context?: MessageContext | null;
  /** The call a video-call screenshot came from. */
  video_call?: {
    app?: string;
    package?: string;
    site?: string;
    call_started_at?: string;
    frame_index?: number;
    call_id?: string;
    label?: string;
  };
  /** Whether a video-call flag was corroborated and sent: "unsure" stays in this list, unsent. */
  alert?: { state: 'unsure' | 'sent' | 'already_sent'; confirmed_frames: number; needed: number };
}

/** A child asking a parent first: a new app, an app's permission, or a blocked site. */
/**
 * What the phone knows about the app behind a request: the profile it sends the
 * moment a new app is held, so a parent decides about the app itself. Every
 * field is optional: a phone that could not read one leaves it out.
 */
export interface GuardAppProfile {
  label?: string;
  version_name?: string | null;
  version_code?: number | null;
  /** The package that installed it (a store), or null when it was sideloaded. */
  installer?: string | null;
  size_bytes?: number | null;
  first_install?: number | null;
  last_update?: number | null;
  /** Dangerous permission groups it asks for. */
  permissions?: string[];
  /** Risky things it declares or asks for (accessibility, texts, overlay...). */
  capabilities?: string[];
  /** Special access switched on for it now. */
  special_access?: string[];
  /** SHA-1 of its signing certificates, newest first. */
  cert_sha1?: string[];
  apk_sha256?: string | null;
  apk_hash_state?: string | null;
}

export interface GuardRequest {
  id: number;
  username: string;
  kind: 'app' | 'app_unblock' | 'permission' | 'site';
  /** A package (app or app_unblock), "package|group" (permission) or a domain (site). */
  target: string;
  label: string;
  note: string;
  /** The app's own profile on an app request; empty for permissions and sites. */
  meta?: GuardAppProfile;
  status: 'pending' | 'approved' | 'denied';
  until: string | null;
  decided_by: string | null;
  created_at: string;
  decided_at: string | null;
  /** App vetting's verdict on an app request (a parent's view only; never on a child's own). */
  vetting?: RequestVetting;
}

/**
 * A locked child's device asking a parent to unlock it (a family PC or the
 * child's phone). A parent approves for some minutes or denies it from their
 * own session; it expires unanswered after ten minutes, and a newer request
 * from the same device supersedes it.
 */
export interface UnlockRequest {
  id: number;
  username: string;
  /** "PC", "phone", "tablet" or "device". */
  device: string;
  /** Why the device is locked: bedtime, limit, paused, school, chores, or "". */
  lock_reason: string;
  note: string;
  minutes_asked: number;
  status: 'pending' | 'approved' | 'denied' | 'expired' | 'superseded';
  minutes_granted: number | null;
  until: string | null;
  decided_by: string | null;
  created_at: string;
  expires_at: string;
  decided_at: string | null;
}

/** Where an app's public Play lookup stands. */
export type AppLookup = 'checking' | 'pending' | 'found' | 'not_on_play' | 'error' | 'off' | 'unavailable';
export type AppReviewState = 'checking' | 'ready' | 'failed' | 'no_model' | 'not_needed';
/** The content ratings Google Play uses in the US (IARC), least to most restricted. */
export type AppRating = 'Everyone' | 'Everyone 10+' | 'Teen' | 'Mature 17+' | 'Adults only 18+';

export interface AppConcern {
  category: string;
  label: string;
  severity: ConcernLevel;
  why?: string;
  evidence?: string[];
}

/** Why an app is flagged: over the age limit, a parent's flag, a review concern, or (not on Play) its permissions. */
export interface AppFlag {
  reason: 'over_age' | 'parent_flag' | 'concern' | 'permissions' | 'sideloaded'
    | 'stalkerware' | 'malware' | 'sideloaded_risky';
  /** "security" for stalkerware, malware and sideloaded_risky. */
  category: string;
  level: ConcernLevel;
  text: string;
  /** over_age only: which rating decided it (the stricter of Play and Common Sense Media). */
  source?: AppAgeSource | null;
}

/** Which rating decided the age check: Play's IARC rating or Common Sense Media's age. */
export type AppAgeSource = 'play' | 'common_sense';

/** One finding of the local security scan (docs/APP_VETTING.md). */
export interface AppSecurityFinding {
  check: 'sideloaded' | 'risky_access' | 'stalkerware' | 'malware';
  /** sideloaded: unknown_installer | other_store | other_installer; risky_access: the capability
   *  (accessibility, device_admin, notification_listener, vpn, sms_read, sms_send, call_log,
   *  background_location, overlay, install_apps) or camera_microphone_location; stalkerware: package |
   *  certificate (what matched); malware: malwarebazaar. */
  key: string;
  severity: ConcernLevel;
  /** One plain sentence for a parent. */
  text: string;
  /** risky_access: switched on now (special access), not only declared. */
  active?: boolean;
  /** stalkerware: the name on the indicator list. */
  name?: string;
  /** sideloaded: the installer package when known. */
  installer?: string;
  /** malware: MalwareBazaar's signature (malware family), when it names one. */
  signature?: string | null;
}

/** The MalwareBazaar check of an app's file hash. */
export interface AppMalwareCheck {
  /** malware: a known sample; not_known: looked up, not a known sample; checking: queued;
   *  not_set_up: no abuse.ch Auth-Key (reason says where to add it); error: the lookup failed or the key was
   *  refused (reason); skipped: the device could not hash it (too large, unreadable); no_hash: the device's
   *  Jarvis app is older than the check. */
  state: 'malware' | 'not_known' | 'checking' | 'not_set_up' | 'error' | 'skipped' | 'no_hash';
  reason: string | null;
  checked_at?: string | null;
  sha256?: string;
  signature?: string | null;
  file_type?: string | null;
  first_seen?: string | null;
  tags?: string[];
  /** The sample's public MalwareBazaar page. */
  link?: string;
}

/** Common Sense Media's consensus of parent or kid reviews. */
export interface CommonSenseConsensus {
  age: number;
  reviews: number;
  summary: string | null;
}

/** The Common Sense Media lookup for an app; review fields are present when status is "found". */
export interface AppCommonSense {
  /** found; not_found (no review under the app's name); error (a page could not be read: reason);
   *  checking; off (the hub's Common Sense Media integration is not set up). */
  status: 'found' | 'not_found' | 'error' | 'checking' | 'off';
  reason: string | null;
  url?: string;
  name?: string | null;
  kind?: 'app' | 'game';
  /** "age 13+" as a number (13). */
  age?: number;
  age_label?: string;
  /** Common Sense's own quality stars (1 to 5). */
  quality_stars?: number | null;
  parents_need_to_know?: string;
  parents_say?: CommonSenseConsensus | null;
  kids_say?: CommonSenseConsensus | null;
  published?: string | null;
}

/** A review a concern quoted, word for word (never the reviewer). */
export interface AppReviewExcerpt {
  /** The concern category it supports (see AppConcern). */
  category: string;
  stars: number;
  /** YYYY-MM-DD */
  at: string | null;
  text: string;
  /** relevant: Play's first page; newest; lowest: the one- and two-star reviews. */
  source: 'relevant' | 'newest' | 'lowest';
}

/** How many reviews of each kind the local review read. */
export interface AppReviewsRead {
  relevant: number;
  newest: number;
  lowest: number;
  /** reading: the newest and lowest-rated pages are still being fetched; not_read: a listing kept from
   *  before these were read (the next refresh reads them). */
  state: 'reading' | 'done' | 'not_read';
  /** Pages Play answered but could not be read, by batch (newest, one_star, two_star). */
  errors: Record<string, string>;
}

export interface RequestVetting {
  lookup: AppLookup;
  lookup_reason?: string | null;
  review_state?: AppReviewState;
  review_reason?: string | null;
  title?: string | null;
  developer?: string | null;
  rating?: string | null;
  limit?: string | null;
  over_age?: boolean | null;
  ads?: boolean | null;
  in_app_purchases?: boolean | null;
  interactive?: string[];
  summary?: string | null;
  level?: ConcernLevel | null;
  age_source?: AppAgeSource | null;
  common_sense?: AppCommonSense | null;
  review_excerpts?: AppReviewExcerpt[];
  stars?: number | null;
  installs?: string | null;
  concerns?: Array<Pick<AppConcern, 'label' | 'severity' | 'why'>>;
  /** The security scan on the app's own profile, most serious first. */
  security?: AppSecurityFinding[];
  security_level?: ConcernLevel | null;
  /** The verdict in one or two sentences. */
  line: string;
}

/** One installed app with its verdict, for the Apps card. */
export interface AppVerdict {
  package: string;
  label: string;
  lookup: AppLookup;
  lookup_reason?: string | null;
  review_state: AppReviewState;
  review_reason?: string | null;
  title?: string | null;
  developer?: string | null;
  rating: string | null;
  rating_descriptors: string[];
  interactive: string[];
  limit: string | null;
  over_age: boolean | null;
  ads: boolean | null;
  in_app_purchases: boolean | null;
  data_safety: { shares_data?: boolean | null; shared_types?: string | null; collects_data?: boolean | null; collected_types?: string | null };
  stars: number | null;
  installs: string | null;
  summary: string | null;
  concerns: AppConcern[];
  flags: AppFlag[];
  level: ConcernLevel | null;
  override: 'allow' | 'flag' | null;
  fingerprint: string;
  dismissed: boolean;
  store: string | null;
  installer: string | null;
  first_install: number | null;
  last_update: number | null;
  last_used: number | null;
  permissions: string[];
  size_bytes: number | null;
  devices: string[];
  /** The flags this parent should see first (their notify level applied). */
  attention: AppFlag[];
  /** Which rating decided over_age: the stricter of Play's and Common Sense Media's, or null. */
  age_source: AppAgeSource | null;
  /** The Common Sense Media lookup, or null before it was ever queued. */
  common_sense: AppCommonSense | null;
  /** Common Sense's age against the child (null when either is unknown). */
  common_sense_over_age: boolean | null;
  /** The oldest Common Sense age allowed: the child's age, or what the parent's rating limit covers. */
  common_sense_limit: number | null;
  /** Play's rating against the rating limit, on its own. */
  play_over_age: boolean | null;
  /** The reviews the local review's concerns quoted, word for word. */
  review_excerpts: AppReviewExcerpt[];
  /** How many reviews the local review read ({} before the listing was found). */
  reviews_read: AppReviewsRead | Record<string, never>;
  /** The local security scan, most serious first (empty for a clean app). */
  security: AppSecurityFinding[];
  /** The most serious security finding's severity, or null. */
  security_level: ConcernLevel | null;
  /** The MalwareBazaar check, or null when the app was not reported by a device. */
  malware_check: AppMalwareCheck | null;
  /** Special access switched on now (accessibility, device_admin, notification_listener). */
  special_access: string[];
  /** Risky access the app declares or asks for (see AppSecurityFinding.key). */
  capabilities: string[];
}

export interface UnusedApp {
  package: string;
  label: string;
  last_used: number | null;
  first_install: number | null;
  size_bytes: number | null;
  days_unused: number;
  never_used: boolean;
  devices: string[];
}

export interface AppPolicy {
  username: string;
  display_name: string;
  birth_date: string | null;
  age: number | null;
  default_max_rating: AppRating | null;
  max_rating: AppRating | null;
  effective_max_rating: AppRating | null;
  ratings: AppRating[];
  apps: Record<string, 'allow' | 'flag'>;
  unused_days: number;
  dismissed: Record<string, string>;
  kept: Record<string, string>;
  blocked_apps: string[];
  uninstall_apps: string[];
  can_uninstall: boolean;
  notify_level: NotifyLevel;
}

export interface GuardianApps {
  username: string;
  policy: AppPolicy;
  devices: Array<{ device: string; reported_at: string | null; apps: number; usage_access: boolean }>;
  apps: AppVerdict[];
  attention: number;
  unused: UnusedApp[];
  lookups: {
    enabled?: boolean;
    paused_until?: string | null;
    paused_reason?: string | null;
    common_sense?: { enabled: boolean; paused_until: string | null; paused_reason: string | null };
    /** state: ready, not_set_up (reason says to add an abuse.ch Auth-Key), key_rejected, or checking.
     *  key_source: whose key this person's lookups use (their own, or the household default). */
    malware?: { state: 'ready' | 'not_set_up' | 'key_rejected' | 'checking'; reason: string | null;
      key_source?: 'own' | 'household' | 'absent' | null;
      paused_until: string | null; paused_reason: string | null };
  };
  /** Where the bundled stalkerware list came from (CC BY 4.0; shown as attribution). */
  stalkerware_list: { source: string; commit: string; commit_date: string; license: string; attribution: string };
}

/** One lock on a child's device, paired from the device's start and end reports. */
export interface GuardianLockSession {
  id: string;
  /** Null when only the end was kept (the start fell outside the window). */
  start: string | null;
  end: string | null;
  reason: string;
  source: string;
  duration_s: number | null;
  duration_minutes: number | null;
  /** How it ended: expired, parent_unlock, time_granted, pause_lifted, offline_code, bluetooth, rules_changed, unknown. */
  how: string | null;
  device_key?: string | null;
  unlocked_by: string | null;
  unlocked_kind: string | null;
  open: boolean;
}

/** One app the guard kept from opening, and for how long. */
export interface GuardianAppBlock {
  id: string;
  package: string;
  why: string;
  start: string | null;
  end: string | null;
  duration_minutes: number | null;
  open: boolean;
}

/** A parent opening a child's device: the request, a grant, a pause lifted, or an offline code. */
export interface GuardianUnlockRecord {
  at: string;
  parent: string;
  kind: string;
  minutes?: number | null;
  lock_reason?: string;
  app?: string;
  device_key?: string | null;
}

/** One day of the last N: locks by reason and the parent unlocks in it. */
export interface GuardianLocksDay {
  day: string;
  locks: number;
  locked_minutes: number;
  parent_unlocks: number;
  by_reason: Record<string, number>;
  by_unlock_kind: Record<string, number>;
  app_blocks: number;
}

export interface GuardianLocksSummary {
  locks: number;
  locked_minutes: number;
  parent_unlocks: number;
  /** Average minutes from a lock starting to a parent unlocking it, or null when none did. */
  average_unlock_minutes: number | null;
  by_reason: Record<string, number>;
  reason_minutes: Record<string, number>;
  by_unlock_kind: Record<string, number>;
  by_parent: Record<string, number>;
  top_reason: string | null;
  blocked_apps: Array<{ package: string; blocks: number; why: string }>;
  top_blocked_app: string | null;
}

export interface GuardianLocks {
  username: string;
  days: number;
  from: string;
  to: string;
  sessions: GuardianLockSession[];
  app_blocks: GuardianAppBlock[];
  unlocks: GuardianUnlockRecord[];
  /** One row per day, oldest first; ``days`` above is how many. */
  daily: GuardianLocksDay[];
  summary: GuardianLocksSummary;
}

/** One measured grant of extra time, with what was asked and whether it was used. */
export interface GuardianExtraGrant {
  parent: string;
  kind: string;
  minutes?: number;
  requested_minutes?: number;
  requested_at?: string;
  at: string;
  until?: string;
  lock_reason?: string;
  app?: string;
  used_minutes?: number;
}

/** One child's screen-time day, rolled up on the server. */
export interface GuardianMetricDay {
  day: string;
  limit_min: number | null;
  used_min: number;
  over_min: number;
  under_min: number;
  extra_min: number;
  extra_used_min: number;
  extra_count: number;
  requests_made: number;
  requests_granted: number;
  requests_declined: number;
  requests_expired: number;
  requests_pending: number;
  avg_decision_s: number | null;
  locks: number;
  locked_minutes: number;
  app_blocks: number;
  locks_by_reason: Record<string, number>;
  reason_minutes: Record<string, number>;
  unlocks_by_kind: Record<string, number>;
  unlocks_by_parent: Record<string, number>;
  app_limit_hits: Record<string, number>;
  top_apps: Array<{ package: string; minutes: number }>;
  first_use: string | null;
  last_use: string | null;
  bedtime_attempts: number;
  usage_reported: boolean;
  device_seen: boolean;
  data_issue: boolean;
  extra_grants: GuardianExtraGrant[];
}

export interface GuardianMetricsSummary {
  days: number;
  avg_used_min: number;
  avg_extra_min: number;
  extra_min: number;
  extra_used_min: number;
  requests_made: number;
  requests_granted: number;
  requests_declined: number;
  requests_expired: number;
  requests_pending: number;
  approval_rate: number | null;
  avg_decision_s: number | null;
  locks: number;
  locked_minutes: number;
  locks_by_reason: Record<string, number>;
  reason_minutes: Record<string, number>;
  unlocks_by_kind: Record<string, number>;
  unlocks_by_parent: Record<string, number>;
  app_limit_hits: Record<string, number>;
  data_issues: string[];
}

/** A suggestion with the numbers behind it; ``action`` opens an editor, it never applies. */
export interface GuardianInsight {
  id: string;
  tone: 'amber' | 'rose' | 'slate' | string;
  title: string;
  detail: string;
  numbers: Record<string, unknown>;
  action?: { type: 'limit'; minutes: number };
}

export interface GuardianInsights {
  username: string;
  days: number;
  daily: GuardianMetricDay[];
  summary: GuardianMetricsSummary;
  insights: GuardianInsight[];
  rules: {
    daily_limit_min?: number;
    weekend_limit_min?: number;
    bedtime_start?: string;
    bedtime_end?: string;
  };
}

/** One row of the admin family overview. */
export interface AdminGuardianMetric {
  username: string;
  name: string;
  avg_used_min: number;
  limit_min: number | null;
  avg_extra_min: number;
  locks_per_day: number;
  unlocks_per_week: number;
  approval_rate: number | null;
  data_issue: boolean;
  data_issue_days: string[];
}

export type AppAction = 'block' | 'unblock' | 'remove' | 'cancel_remove';

/** The kinds of suggestion Jarvis makes; a parent can switch each off for a child. */
export type RecommendationLane = 'music' | 'video' | 'podcast' | 'book' | 'game' | 'activity';

/** Which suggestion lanes are on for a member (true = blessed, false = blocked). */
export interface RecommendationLanes {
  username: string;
  lanes: Record<RecommendationLane, boolean>;
  can_manage?: boolean;
}

export interface ScreenTimeRequest {
  id: number;
  username: string;
  day: string;
  minutes: number;
  note: string;
  status: 'pending' | 'granted' | 'declined';
  granted_minutes: number;
  created_at: string;
}

export interface FamilyRecord {
  username: string;
  display_name: string;
  family_role: FamilyRole;
  mother_username: string | null;
  is_minor: boolean;
  sharing_locked: boolean;
  is_admin: boolean;
  avatar: string | null;
  persona: string | null;
  reading_level: 'child' | 'teen' | 'adult' | null;
}

/**
 * An entity locked against normal users. While a row exists, the entity's
 * DeviceAssignment is ignored: only admins, the system default user, and the
 * names in `permitted_usernames` may see or control it. Releasing the lock
 * deletes the row, so an entity is never "protected but inactive".
 */
export interface EntityProtection {
  entity_id: string;
  permitted_usernames: string[];
  granted_by: string;
  granted_at: string;
  note?: string | null;
  /** Home Assistant area id the entity lives in; null on locks recorded before this field existed. */
  area_id?: string | null;
}

export interface GlobalSetting {
  key: string;
  value: string;
  description?: string;
}

/** A device linked to a user: phones register themselves on login; watches,
 * assistants and lights are added through pairing (code) or adoption. */
/** One battery report from a device. pct is absent while it is on USB. */
export interface BatteryReading {
  at: string;
  pct?: number | null;
  usb?: boolean | null;
  cell_v?: number | null;
}

export interface CompanionDevice {
  device_key: string;
  kind: string; // phone | tablet | watch | assistant | light
  label: string;
  owner_username?: string | null;
  registered_by: string; // self | admin | paired | adopted
  model?: string | null;
  manufacturer?: string | null;
  os_version?: string | null;
  app_version?: string | null;
  app_build?: string | null;
  esphome_version?: string | null;
  hardware?: string | null;
  /** What the device told the server it can do; may be empty. */
  capabilities?: Record<string, unknown>;
  last_ip_address?: string | null;
  last_seen_at?: string | null;
  first_seen_at?: string | null;
  battery?: BatteryReading | null;
}

/**
 * One usage event a device reported, with whatever small scalars it carried.
 *
 * Every event comes from the no-opt-in allowlist, so this is activity (an app
 * open, a battery reading, a step count) and never anything the device heard
 * or saw.
 */
export interface DeviceEventRead {
  event: string;
  at: string;
  extra: Record<string, unknown>;
}

/** What one device has reported lately, for its detail view. */
export interface DeviceActivity {
  device: CompanionDevice;
  /** How many of each event arrived inside the window. */
  counts: Record<string, number>;
  /** The most recent events, newest first. */
  events: DeviceEventRead[];
  first_seen_at?: string | null;
  last_seen_at?: string | null;
}

/**
 * Per-device step history: {source: {day: steps}}.
 *
 * A fused daily total cannot say which device produced it. A source with
 * nothing recorded is **absent** rather than zero, because no report and a
 * reported zero are different facts.
 */
export interface StepSources {
  user_id: string;
  days: number;
  sources: Record<string, Record<string, number>>;
  hourly: Record<string, Record<string, number>>;
  last_synced?: number | null;
}

export interface PairDeviceRequest {
  step: 'discover' | 'start' | 'finish';
  host?: string;
  port?: number;
  code?: string;
  kind?: string;
}

export interface DiscoveredDevice {
  name: string;
  friendly_name: string;
  host: string;
  port: number;
  mac?: string | null;
}

export interface EsphomeDevice {
  name: string;
  host: string;
  port?: number;
  noise_psk?: string;
  friendly_name?: string;
  owner?: string;
  kind?: string;
  model?: string;
  esphome_version?: string;
  /** Optional HA entity (e.g. light.den_light) this device mirrors for unified routing */
  ha_entity_id?: string;
}

export interface SearchResult {
  answer?: string;
  /** One per hit; `snippet` is the hit's own text, `collection` where it lives. */
  files?: Array<{ name: string; path: string; snippet?: string; collection?: string }>;
}

export interface GatewayConfig {
  assistant_model: string;
  coding_model: string;
  librarian_model: string;
}

export interface ExecutionResponse {
  status: 'SUCCESS' | 'FAILURE' | 'PARTIAL';
  message: string;
  service: string;
  detail?: Record<string, unknown> | null;
  events?: unknown[];
  settings?: {
    default?: string;
    disabled?: string[];
    priority?: Record<string, number>;
    ical_urls?: string[];
  } | null;
}

export interface ArcadeGameCard {
  slug: string;
  title: string;
  category?: string;
  kind?: 'code' | 'playable' | string;
  emoji?: string;
  art?: { from?: string; to?: string } | null;
  plays?: number;
  top_score?: number | null;
  score_count?: number;
  benchmark_score?: number | null;
  rating?: { count: number; average: number };
  featured?: boolean;
}

/** One game a player has scored on, with their best and where it ranks. */
export interface ArcadePlayerGame {
  slug: string;
  title: string;
  my_best: number;
  my_rank: number | null;
  my_plays: number;
  top_score?: number | null;
  top_initials?: string | null;
}

export interface ArcadeScoreboardPlayer {
  username: string;
  display_name: string;
  /** "preset:<id>", "upload:<version>" or null, from the family directory. */
  avatar?: string | null;
  initials: string;
  player_url: string;
  you: boolean;
  best_score: number;
  total_games: number;
  games_scored: number;
  submits: number;
  podiums: number;
  crowns: number;
  /** The games this member has scored on, their best in each (family board). */
  per_game?: ArcadePlayerGame[];
}

export interface ArcadeScoreboardResponse {
  success: boolean;
  arcade_available: boolean;
  players: ArcadeScoreboardPlayer[];
  error?: string;
}

export type ArcadeSort = 'benchmark' | 'family' | 'plays' | 'title';

/** A person the arcade keeps family-game scores under (family or a named guest). */
export interface ArcadeFamilyPerson {
  id: number;
  name: string;
  kind: 'guest' | 'family';
  last_played: number | null;
  games: number;
  wins: number;
  by_game: Record<string, { games: number; wins: number; best: number | null }>;
}

/** One player's line in a finished family match. */
export interface ArcadeFamilyMatchPlayer {
  name: string;
  /** Checkers has no points. */
  score: number | null;
  won: boolean;
  computer: boolean;
  place: number;
  person: number | null;
}

/** One finished family match: the game, when it ended, and how each player did. */
export interface ArcadeFamilyMatch {
  game: string;
  ended_at: number;
  players: ArcadeFamilyMatchPlayer[];
}

export interface ArcadeFamilyScoresResponse {
  success: boolean;
  arcade_available: boolean;
  /** May rename and join people. */
  is_admin: boolean;
  results: ArcadeFamilyMatch[];
  people: ArcadeFamilyPerson[];
  error?: string;
}

/** Which arcade board: the benchmark shelf or the Family Games collection. */
export type ArcadeCollection = 'arcade' | 'family';

export type FamilyGameState = 'testing' | 'published' | 'unpublished';

export interface FamilyGameCard extends Omit<ArcadeGameCard, 'top_score'> {
  collection: 'family';
  family_state: FamilyGameState;
  source: 'built-in' | 'benchmark';
  tagline?: string;
  description?: string;
  emoji?: string;
  art?: { from?: string; to?: string } | null;
  genre?: string;
  ages?: string;
  players?: string;
  party?: boolean;
  tv_path?: string | null;
  how_to?: string[];
  model?: string;
  top_score?: { initials: string; score: number } | null;
  /** Gateway verdict: on the family shelf, and if not, why not. */
  on_shelf: boolean;
  shelf_reason: string;
}

export interface FamilyGamesResponse {
  success: boolean;
  arcade_available: boolean;
  error?: string;
  play_base: string;
  is_admin: boolean;
  admin_token_configured?: boolean;
  games: FamilyGameCard[];
  review: FamilyGameCard[];
  unpublished: FamilyGameCard[];
}

/**
 * One planned family game session: when the family plays, who is invited, and
 * how the answering went. The server stores it (Redis) and makes it a calendar
 * event; the invite and reminder notices ride the same notices the family
 * already gets (category "games").
 */
export interface FamilyGameNight {
  id: string;
  organiser: string;
  game_slug: string | null;
  title: string;
  /** The start as the household's zone wrote it: ISO with its offset (or naive). */
  start_time: string;
  duration_minutes: number;
  repeat_weekly_on: string | null;
  invitees: string[];
  /** username -> "join" | "decline"; the organiser may answer for nobody but themselves. */
  rsvp: Record<string, string>;
  status: string;
  description?: string | null;
  room_code?: string | null;
  calendar_event_id?: string | null;
  calendar_integration?: string | null;
  /** "quiz": a trivia night played in teams (see `teams`). */
  mode?: string | null;
  /** Quiz-night teams: name -> roster and points, as the server keeps them. */
  teams?: Record<string, { members?: string[]; points?: number }> | null;
  /** The night's Talk leaderboard card (team standings or RSVP status). */
  card?: { kind: string; title: string; detail?: string; stats?: { label: string; value: string }[] } | null;
  /** The next occurrence's ISO start, for the list. */
  next_occurrence?: string | null;
}

/** The household's upcoming game nights (POST /api/family/game-nights/list). */
export interface FamilyGameNightsResponse {
  status: string;
  message: string;
  /** Which execution service answered (game_nights, ...): the gateway proxies through execution. */
  service?: string;
  detail?: { nights?: FamilyGameNight[] } | null;
}

/** One household meeting: an agenda the family gathers around. */
export interface FamilyHouseholdMeeting {
  id: string;
  organiser: string;
  title: string;
  agenda?: string | null;
  /** The start as the household's zone wrote it: ISO with its offset (or naive). */
  start_time: string;
  duration_minutes: number;
  repeat_weekly_on: string | null;
  invitees: string[];
  /** username -> "join" | "decline"; the organiser may answer for nobody but themselves. */
  rsvp: Record<string, string>;
  status: string;
  conversation_token?: string | null;
  notes?: string | null;
  decision?: string | null;
  calendar_event_id?: string | null;
  calendar_integration?: string | null;
  /** The next occurrence's ISO start, for the list. */
  next_occurrence?: string | null;
}

/** The household's upcoming household meetings (POST /api/family/household-meetings/list). */
export interface FamilyHouseholdMeetingsResponse {
  status: string;
  message: string;
  /** Which execution service answered (household_meetings, ...): the gateway proxies through execution. */
  service?: string;
  detail?: { meetings?: FamilyHouseholdMeeting[] } | null;
}

export interface ArcadeGamesResponse {
  success: boolean;
  arcade_available: boolean;
  error?: string;
  play_base: string;
  featured_source: 'admin' | 'rating' | 'benchmark' | 'none';
  featured: ArcadeGameCard[];
  games: ArcadeGameCard[];
  count: number;
}

export interface ArcadeHighscorePlayer {
  player_id?: string | null;
  initials: string;
  best_score: number;
  total_games: number;
  games_scored: number;
  submits: number;
  crowns: number;
  podiums: number;
  you?: boolean;
}

export interface ArcadeHighscoreEntry {
  initials: string;
  score: number;
  at?: string;
  player_id?: string | null;
}

export interface ArcadeHighscoreGame {
  slug: string;
  title: string;
  scores: ArcadeHighscoreEntry[];
}

export interface ArcadeHighscoresResponse {
  success: boolean;
  arcade_available: boolean;
  players: ArcadeHighscorePlayer[];
  games: ArcadeHighscoreGame[];
  error?: string;
}

export interface TimerRecord {
  id: string;
  type: string;
  title: string;
  expires_at: string;
  active: boolean;
  paused_at?: string | null;
  recurrence?: string | null;
  target_device?: string | null;
  target_devices?: string[];
  duration_sec?: number;
  scope?: 'user' | 'household' | 'family';
  created_by?: string;
  user_id?: string;
  /** Whose device this alarm is for when someone else set it (a parent's alarm on a child's phone). */
  target_user?: string | null;
  emoji?: string | null;
  sound?: string | null;
  tts_enabled?: boolean;
  esphome_script?: string | null;
  flash_screen?: boolean;
  /** The rich alarm experience, played in order and looped until stopped/snoozed. */
  alarm_content?: AlarmContentItem[];
  /** Display labels for `alarm_content` (Execution renders them). */
  alarm_labels?: string[];
  /** Snooze length the alarm will use, in minutes (default resolved per person). */
  snooze_minutes?: number;
}

export type AlarmContentKind = 'weather' | 'calendar' | 'funny' | 'chime' | 'music' | 'tts';

export interface AlarmContentItem {
  kind: AlarmContentKind;
  /** chime: which alarm sound to play. */
  sound?: string;
  /** music: a Music Assistant query, playlist or artist. */
  query?: string;
  playlist?: string;
  artist?: string;
  /** tts: the line to speak. */
  text?: string;
}

export interface TimerTargetDevice {
  id: string;
  name: string;
  kind: 'mobile' | 'phone' | 'tv' | 'esphome' | 'speaker' | 'ha_media_player' | string;
  platform?: string;
  os_version?: string;
  model?: string;
  ip?: string;
  has_speaker: boolean;
  has_screen: boolean;
  device_class?: string;
  supported_features?: number;
  announce_capable?: boolean;
  has_microphone?: boolean;
  intercom_mode?: 'twoway' | 'oneway' | string;
  assist_satellite_entity?: string | null;
  communication_methods?: string[];
  esphome_script?: string | null;
  services?: Array<{ name: string; args?: unknown[] }>;
  state?: string;
  /** Set on a member's device a parent/admin may ring for that member (e.g. "phone:kid"): the member's username. */
  member?: string;
  /** The member's display name, when the target belongs to a family member. */
  member_name?: string;
  /** The member's family role ("child", "teen", ...), when the target belongs to a family member. */
  member_role?: string | null;
  /** True when the member is a child or teen. */
  is_minor?: boolean;
}

export interface TimerDevicesResponse {
  devices: TimerTargetDevice[];
  sounds?: Array<{ id: string; label: string; description: string }>;
  emojis?: Array<{ emoji: string; label: string }>;
}

export interface TalkConversation {
  id?: number;
  token: string;
  display_name: string;
  name?: string | null;
  description?: string | null;
  unread_messages?: number;
  last_activity?: number | null;
  last_message?: string | null;
  /** Talk room type: 1 direct, 2 group, 3 public, 6 note to self. */
  type?: number | null;
  has_call?: boolean;
  can_start_call?: boolean;
  /** The parents' end-to-end encrypted private chat. */
  private?: boolean;
}

export interface TalkMessage {
  id?: number;
  token: string;
  actor_type?: string | null;
  actor_id?: string | null;
  actor_display_name: string;
  timestamp?: number | null;
  message_type?: string | null;
  system_message?: string | null;
  message?: string | null;
  is_replyable?: boolean;
}

/** Someone already in a family call, as reported by the signalling room. */
export interface CallParticipant {
  id: string;
  username: string;
  name: string;
  muted: boolean;
  camera: boolean;
}

/** A room that currently has at least one person in it. */
export interface ActiveCall {
  token: string;
  name: string;
  started_at: number;
  participants: CallParticipant[];
  /** The call is ringing this person (for about a minute after it starts). */
  ringing?: boolean;
  /** Who started the call, when they rang the conversation. */
  caller?: string;
  /** This person lets the caller drop in: a device with drop-in on answers by itself. */
  drop_in?: boolean;
  /** A video call: answering turns the camera on (a drop-in only where video drop-in is on). */
  video?: boolean;
  /** The parents' private chat: the call is verified with the chat's key, which must be unlocked. */
  private?: boolean;
}

export interface DropInPerson {
  username: string;
  name: string;
  /** A child or teen: a parent chooses their drop-in settings. */
  minor: boolean;
}

export interface DropInDevice {
  device_key: string;
  label: string;
  kind: string;
  /** This device answers allowed drop-ins by itself. */
  drop_in: boolean;
  /** On a video drop-in this device turns its camera on by itself (off: microphone only until tapped). */
  drop_in_video?: boolean;
}

export interface DropInSetting extends DropInPerson {
  /** Who may drop in on this person. */
  allow_from: string[];
  /** False until the person (or a parent) has ever chosen. */
  configured: boolean;
  can_edit: boolean;
  devices: DropInDevice[];
}

export interface DropInSettings {
  me: string;
  people: DropInPerson[];
  settings: DropInSetting[];
}

export interface SmokeTestResult {
  status: string;
  passed: boolean;
  results: string;
}

export interface StorageEntry {
  path: string;
  name: string;
  is_dir: boolean;
  size?: number | null;
  mtime?: string | null;
  content_type?: string | null;
  indexed?: boolean;
}

export interface RagStats {
  total_chunks: number;
  total_documents: number;
  last_indexed?: string;
  providers?: string[];
  breakdown?: Record<string, { chunks: number; documents: number }>;
  status?: string;
  message?: string;
}

/**
 * One storage crawl as reported by `GET /api/storage/status`.
 *
 * A crawl runs as a background task behind a 202, so this record is the only
 * honest way to show progress: `phase` walks listing -> extracting -> syncing,
 * `done`/`total` count the current phase, and `error` records why a crawl
 * stopped if it failed rather than leaving a spinner running forever.
 */
export interface StorageCrawl {
  active: boolean;
  kind?: string;
  path?: string;
  phase?: string;
  done?: number;
  total?: number;
  started_at?: number;
  updated_at?: number;
  files?: number;
  chunks?: number;
  synced?: number;
  error?: string;
}

/** Storage indexer health plus the active crawl, if any. */
export interface StorageStatus {
  status: string;
  indexer: string;
  checkpointed_files: number;
  message?: string;
  crawl?: StorageCrawl;
  rag_index?: Record<string, unknown>;
}

export type ArtifactKind = 'tts_audio' | 'image' | 'video' | 'document' | 'other';

/** A managed file that survives the workspace that produced it. */
export interface Artifact {
  id: string;
  owner_user: string;
  workspace_id?: string | null;
  kind: ArtifactKind;
  name: string;
  mime_type?: string | null;
  size: number;
  storage_backend: string;
  sha256?: string | null;
  generator?: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  deleted_at?: string | null;
  is_attached: boolean;
  download_url?: string | null;
}

export interface ArtifactListResponse {
  artifacts: Artifact[];
  total: number;
  limit: number;
  offset: number;
}

export interface ArtifactFit {
  fits: boolean;
  needed: number;
  used: number;
  quota: number;
  free: number;
  headroom: number;
  warn: boolean;
  message: string;
}

export interface StorageUsage {
  user: string;
  used: number;
  quota: number;
  free: number;
  count: number;
  by_kind: Record<string, number>;
  warn: boolean;
}

export interface SystemStorageUsage {
  users: StorageUsage[];
  total: number;
  free: number;
  quota: number;
  used: number;
}

/**
 * Which of the three workspace-composer jobs to run.
 *
 * `auto` lets the gateway decide from the shape of the query and reports back
 * which it chose, so the caller can show the user what actually ran.
 */
export type WorkspaceAskMode = 'auto' | 'librarian' | 'single_task' | 'raven' | 'curator';

/** The three settled jobs, as opposed to `auto` which has not been resolved yet. */
export type ResolvedWorkspaceAskMode = Exclude<WorkspaceAskMode, 'auto'>;

/**
 * Result of one workspace composer turn.
 *
 * The two synchronous modes answer inline and carry `model`; `raven` dispatches
 * a mission instead and carries `mission_id`. `reason` explains why the
 * resolved mode was chosen, which is the only way the user can tell an
 * automatic decision from a deliberate one.
 */

export interface RavenMission {
  id: number;
  mission_type: string;
  priority: number;
  target_container?: string | null;
  error_summary?: string | null;
  proposed_mission: string;
  coding_model?: string | null;
  /** Explicit per-mission provider; null/undefined means the household default. */
  provider?: string | null;
  status: string;
  progress: number;
  scheduled_for?: string | null;
  created_at: string;
  queued_at?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
  duration?: number | null;
  output_log?: string | null;
  result?: string | null;
  user_id?: number | null;
  workspace_id?: string | null;
  last_llm_reply?: string | null;
}

export type AdminFixPlanStatus =
  | 'draft'
  | 'discussing'
  | 'awaiting_confirmation'
  | 'approved'
  | 'queued'
  | 'running'
  | 'done'
  | 'cancelled'
  | 'failed';

export interface AdminFixPlanMessage {
  id: string;
  author: string;
  kind: 'comment' | 'question' | 'answer' | 'note' | string;
  content: string;
  created_at: number;
}

export interface AdminFixPlan {
  id: string;
  status: AdminFixPlanStatus;
  title: string;
  brief: string;
  plan: {
    problem_goals?: string;
    proposed_approach?: string[] | string;
    likely_files_services?: string[] | string;
    risks?: string[] | string;
    test_plan?: string[] | string;
    rollback_plan?: string[] | string;
    open_questions?: string[] | string;
    [key: string]: unknown;
  };
  discussion: AdminFixPlanMessage[];
  versions?: Array<Record<string, unknown>>;
  source?: { type?: string; mission_id?: number; target_container?: string | null; error_summary?: string | null; proposed_mission?: string | null; [key: string]: unknown };
  created_by?: string;
  created_at: number;
  updated_at: number;
  confirmed_by?: string | null;
  confirmed_at?: number | null;
  cancelled_by?: string | null;
  cancelled_at?: number | null;
  execution?: { state?: string; mission_id?: number; error?: string; [key: string]: unknown };
  audit?: Array<Record<string, unknown>>;
}

export interface RavenConfig {
  raven_suspended: boolean;
  raven_scan_interval: number;
  raven_error_threshold: number;
  active_coding_model: string | null;
  system_default_tts_voice: string;
  system_default_tts_engine: string;
  raven_max_total_seconds?: number;
  /** alpaca's audio server that speaks every voice; empty speaks on this server. */
  speech_server_url?: string;
}

export interface MediaGroup {
  name: string;
  member_entity_ids?: string[];
}

export interface LightPattern {
  name: string;
  steps?: unknown[];
}

/** Mirrors TelemetryEnrollment in services/execution/schemas_telemetry.py. */
export interface TelemetryEnrollment {
  entity_id: string;
  power_tracking: boolean;
  availability_tracking: boolean;
  usage_tracking: boolean;
  offline_alert_threshold_minutes: number;
  group_id?: string | null;
  power_attribute?: string | null;
  enrolled_at?: string;
}

export interface IntercomSessionData {
  session_id: string;
  caller_user_id: string;
  target_user_id?: string;
  target_room?: string;
  session_type: string;
  status: string;
}

export interface IntercomConfigData {
  default_tts_engine?: string;
  defaultVoice?: string;
  default_volume?: number;
  enable_espresense_routing?: boolean;
}

export interface ServiceStatus {
  name: string;
  status: string;
  image: string;
  image_id?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  exit_code?: number;
  uptime_seconds?: number | null;
  uptime?: string | null;
  health?: string | null;
  health_status?: string | null;
  pid?: number | null;
  restart_count?: number;
  image_pull_time?: string | null;
  memory_usage?: number | null;
}

export interface ImagePullResult {
  service: string;
  image: string;
  current_image_id: string;
  latest_image_id?: string;
  updated?: boolean;
  status?: string;
  message: string;
  pull_status?: PullStatus;
}

export interface PullStatus {
  service: string;
  status: 'idle' | 'pulling' | 'completed' | 'failed';
  progress: string;
  image?: string;
  current_image_id?: string;
  new_image_id?: string;
  updated?: boolean;
  started_at?: number;
  completed_at?: number | null;
  last_update?: number;
  error?: string | null;
}

export interface PullAndRestartResult {
  service: string;
  status: string;
  message: string;
  updated: boolean;
  pending?: boolean;
  current_image_id: string;
  new_image_id: string;
  volumes_fixed?: string[];
}

export interface ImageUpdateCheck {
  service: string;
  container_name?: string;
  image: string;
  /** Local image RepoDigest (sha256:...); may be null if image was built locally */
  current_digest: string | null;
  /** Remote manifest digest fetched from registry; null if auth failed or unreachable */
  remote_digest: string | null;
  has_update: boolean;
  /** Set when the comparison could not be completed (e.g. no_image_tag, digest_unavailable) */
  check_error?: string | null;
  status: string;
}

export interface CheckUpdatesResponse {
  checked: number;
  updates_available: number;
  services: ImageUpdateCheck[];
  /** Set when the registry could not be reached, so no update can be ruled out. */
  check_error?: string | null;
}

export interface SystemHealthStatus {
  total_services: number;
  running: number;
  stopped: number;
  unhealthy: number;
  control_plane: {
    status: string;
    git_sha: string;
    start_time: number;
    uptime: string;
  };
  services: ServiceStatus[];
}

/**
 * ChatRequest maps directly to gateway/schemas.py:ChatRequest
 */
export interface ChatRequest {
  query: string;
  voice_id?: string | null;
  device_id?: string | null;
  rag_user?: string | null;
  model?: string | null;
  stream?: boolean;
  api_key?: string | null;
  client?: 'chat' | 'voice' | 'home_assistant';
  source?: string | null;
}

/**
 * ChatResponse maps directly to gateway/schemas.py:ChatResponse
 */
export interface ChatResponse {
  status: 'SUCCESS' | 'FAILURE';
  message: string;
  intent?: string | null;
  confidence?: number | null;
  llm_bypassed: boolean;
  execution_result?: Record<string, unknown> | null;
}

/**
 * AnnouncementRequest maps directly to gateway/schemas.py:AnnouncementRequest
 */
export interface AnnouncementRequest {
  entity_id: string;
  message: string;
  volume?: number;
  tts_engine?: 'kokoro' | 'piper';
  storybook?: boolean;
  save_path?: string | null;
}

/**
 * PatchChunk maps to gateway/schemas.py:PatchChunk
 */
export interface PatchChunk {
  target_content: string;
  replacement_content: string;
}

/**
 * WorkspaceFilePatchRequest maps to gateway/schemas.py:WorkspaceFilePatchRequest
 */
export interface WorkspaceFilePatchRequest {
  file_path: string;
  patch: PatchChunk[];
  commit_after?: boolean;
  commit_message?: string | null;
}

export interface TelemetryDataPoint {
  recorded_at: number;
  power_w?: number;
  is_available?: boolean;
  state?: string;
  source?: string;
}

export interface TelemetrySummary {
  entity_id: string;
  summary: {
    current_power_w: number | null;
    peak_power_w: number | null;
    peak_at: number | null;
    peak_duration_seconds: number | null;
    avg_power_w: number | null;
    availability_pct: number;
    total_activations: number;
    last_outage_at: number | null;
    data_points: TelemetryDataPoint[];
  } | null;
}

export interface TelemetryDataResponse {
  entity_id: string;
  data: TelemetryDataPoint[];
}

export interface TelemetryInsights {
  entity_id: string;
  insights: Array<{
    type: string;
    message: string;
    severity: 'info' | 'warning' | 'critical';
    timestamp: number;
  }>;
}

export interface ModelInfo {
  name: string;
  size: number;
  digest: string;
  modified_at: string;
  details: {
    format: string;
    family: string;
    families: string[];
    parameter_size: string;
    quantization_level: string;
  };
}

export interface ModelsResponse {
  models: ModelInfo[];
}

export interface ModelSwitchRequest {
  model_name: string;
}

export interface ModelSwitchResponse {
  status: string;
  message: string;
}

export interface GenerateRequest {
  model: string;
  prompt: string;
  stream?: boolean;
  options?: Record<string, unknown>;
}

export interface GenerateResponse {
  response: string;
  done: boolean;
  context?: number[];
  total_duration?: number;
  load_duration?: number;
  prompt_eval_count?: number;
  eval_count?: number;
  eval_duration?: number;
}

export interface EmbeddingsRequest {
  model: string;
  input: string | string[];
}

export interface EmbeddingsResponse {
  embeddings: number[][];
}

export interface TagsResponse {
  models: Array<{
    name: string;
    size: number;
    digest: string;
    modified_at: string;
  }>;
}

export interface ShowRequest {
  name: string;
  verbose?: boolean;
}

export interface WorkspaceFileEntry {
  path: string;
  name: string;
  is_dir: boolean;
  size?: number | null;
  /** Seconds since 1970, as the server counts them. */
  mtime?: number | null;
  content?: string;
}

/**
 * Whether an AI tool can actually run, as opposed to merely being installed.
 * `available: null` is a real third state: the backend cannot be judged without
 * attempting a real request (a two-image swap, say), so the honest answer is
 * "unconfirmed" and the UI must not present it as either yes or no.
 */
export interface AiCapability {
  key: string;
  label: string;
  available: boolean | null;
  detail: string;
}

export interface WorkspaceFilesListResponse {
  files: WorkspaceFileEntry[];
}

export interface WorkspaceFileListResponse {
  status: string;
  relative_path: string;
  resolved_path?: string;
  entries: WorkspaceFileEntry[];
  truncated: boolean;
}

export interface GitStatusResponse {
  status: string;
  is_git_repo?: boolean;
  branch?: string;
  upstream?: string | null;
  porcelain: string[];
  dirty: boolean;
}

export interface GitBranchesResponse {
  status: string;
  is_git_repo?: boolean;
  current?: string;
  local: string[];
  remote: string[];
}

export interface GitCheckoutResponse {
  status: string;
  branch?: string;
  current_branch?: string;
}

export interface GitDiffResponse {
  status: string;
  diff: string;
}

export interface GitCommitResponse {
  status: string;
  message?: string;
}

export interface GitPushResponse {
  status: string;
  message?: string;
}

export interface GitLogEntry {
  commit: string;
  message: string;
  author?: string;
}

export interface GitLogResponse {
  status: string;
  is_git_repo?: boolean;
  entries: GitLogEntry[];
}

export interface WorkspaceFileReadResponse {
  content: string;
  relative_path: string;
  /** The full on-disk length, even when only the first max_bytes came back. */
  size?: number;
  /** Hash of the complete file; absent when the response was truncated. */
  sha256?: string | null;
  truncated: boolean;
}

export interface WorkspaceFileWriteResponse {
  status: string;
  message?: string;
  created?: boolean;
  sha256?: string;
  previous_sha256?: string | null;
}

export interface WorkspaceFileWriteRequest {
  path: string;
  content: string;
}

export interface VolumeInfo {
  name: string;
  driver: string;
  mountpoint: string;
  labels: Record<string, string>;
  scope: string;
}

export interface VolumesResponse {
  volumes: VolumeInfo[];
}

export interface ServiceLogsResponse {
  logs: string;
  service: string;
}

export interface RagIndexedPathsResponse {
  paths: string[];
}

export interface RagSyncFilesRequest {
  paths: string[];
  recursive?: boolean;
}

export interface WorkspaceLintRequest {
  workspace_id: string;
  path?: string;
  fix?: boolean;
}

export interface WorkspaceLintResponse {
  status: string;
  output: string;
}

export interface VolumesExecuteRequest {
  action: string;
  volume_name?: string;
  options?: Record<string, unknown>;
}

export interface DiscoveryProfileResponse {
  entity_id: string;
  profile: Record<string, unknown>;
}

export interface NetworkScanRequest {
  subnet?: string;
}

export interface NetworkScanResponse {
  hosts: Array<{
    ip: string;
    hostname?: string;
    mac?: string;
    vendor?: string;
    open_ports: number[];
  }>;
}

/**
 * A trip endpoint as stored by the geo service
 * (`{"name", "latitude", "longitude"}`, services/geo/main.py).
 * `lat`/`lon`/`zone` are the legacy spelling, still tolerated on read.
 */
export interface TripLocation {
  name?: string;
  address?: string;
  latitude?: number;
  longitude?: number;
  lat?: number;
  lon?: number;
  zone?: string;
}

export interface ResolvedTripLocation {
  name: string;
  lat: number | null;
  lon: number | null;
  source: 'ha_zone' | 'osm' | 'coords' | 'stored' | null;
}

export interface TripLocationsResponse {
  trip_id: string;
  start: ResolvedTripLocation;
  end: ResolvedTripLocation;
}

export interface TripLocationSuggestion {
  name: string;
  kind: string;
  distance_m?: number;
  address?: string;
}

export interface LocationSuggestionsResponse {
  status: string;
  latitude: number;
  longitude: number;
  current: { name: string; address?: string | null; source: string };
  candidates: TripLocationSuggestion[];
}

/** One match from the maps' search box (GET /api/geo/search). */
export interface PlaceSearchResult {
  name: string;
  /** "680 S Mill Ave, Tempe, AZ"; empty when the name says it all. */
  address: string;
  lat: number;
  lon: number;
  /** area, address, street, shop, place, park, transit or nature. */
  kind: string;
  /** [west, south, east, north] for an area worth zooming to; null for a point. */
  bbox: [number, number, number, number] | null;
}

/** The lane info OSRM gives for a step's manoeuvre. */
export interface LaneStep {
  indications: string[];
  valid: boolean;
}

/** One turn of a route (GET /api/geo/route). */
export interface RouteStep {
  /** "Turn left onto Mill Avenue". */
  text: string;
  distance_m: number;
  duration_s: number;
  type: string;
  modifier: string;
  /** [lon, lat] where the turn is. */
  location: [number, number] | null;
  /** The lane info for the step's manoeuvre, or null when OSRM gave none. */
  lanes?: LaneStep[] | null;
}

export interface DirectionsRoute {
  duration_s: number;
  distance_m: number;
  /** The main roads, "Red Mountain Freeway, North 7th Street". */
  summary: string;
  /** The line as [lon, lat] points. */
  geometry: [number, number][];
  steps: RouteStep[];
  /** Real decisions on the route (turns, forks, ...). */
  turns?: number;
  /** Metres on motorways/trunk roads (a heuristic over refs and names). */
  highway_m?: number;
  /** "fastest", "fewest_turns", "no_highway", "shortest", or null. */
  label?: 'fastest' | 'fewest_turns' | 'no_highway' | 'shortest' | null;
}

export type NearbyKind = 'food' | 'park' | 'fuel' | 'shop';

export interface FuelPrices {
  source: string;
  regular: number;
  diesel?: number;
}

/** A place returned by the nearby search (GET /api/geo/places/nearby). */
export interface NearbyPlace {
  id: string;
  name: string;
  kind: NearbyKind;
  type: string;
  lat: number;
  lon: number;
  distance_m: number;
  brand?: string;
  cuisine?: string;
  opening_hours?: string;
  address?: string;
}

export interface NearbyPlacesResponse {
  available: boolean;
  places: NearbyPlace[];
  fuel_prices?: FuelPrices;
}

/** One place of a meetup (GET /api/geo/meetup). */
export interface MeetupPlace {
  name: string;
  lat: number;
  lon: number;
  max_s: number;
  per_person: Record<string, number>;
  kind?: NearbyKind;
  type?: string;
  brand?: string;
  address?: string;
}

export interface MeetupResponse {
  mode: 'driving' | 'walking';
  people: string[];
  skipped: { user_id: string; reason: string }[];
  places: MeetupPlace[];
  fuel_prices?: FuelPrices;
  nearby_available?: boolean;
}

export interface DirectionsResponse {
  mode: 'driving' | 'walking';
  /** Best first, then up to two alternatives; empty with a `problem`. */
  routes: DirectionsRoute[];
  problem?: 'outside_map' | 'no_route' | 'unavailable';
}

export interface PlaceSearchResponse {
  results: PlaceSearchResult[];
  /** False when the household's search server is down or not set up. */
  available: boolean;
}

export interface Trip {
  id: string;
  user_id: string;
  user_name: string;
  vehicle_id?: string;
  vehicle_name?: string;
  /** Where the vehicle came from: the person's default, a linked Bluetooth device, or chosen by hand. */
  vehicle_source?: 'default' | 'bluetooth' | 'manual';
  /** The vehicle Bluetooth detected, kept when the owner chose another by hand (so it can be put back). */
  bt_vehicle_id?: string;
  /** Family members this trip was taken with (phones close together, or the same linked car). */
  together?: import('../lib/proximity').TripCompanion[];
  fuel_type?: string;
  mpg: number;
  cost_per_gallon: number;
  start_time: number;
  end_time: number;
  duration_seconds: number;
  distance_miles: number;
  top_speed_mph: number | null;  // null when it could not be measured (e.g. a recomputed trip)
  avg_speed_mph?: number;
  start_location?: TripLocation;
  end_location?: TripLocation;
  fuel_used_gal: number;
  trip_cost_usd: number;
  activity_type: string;
  notes?: string | null;
  status: 'completed' | 'in_progress';
  created_at?: number;
  updated_at?: number;
  updated_by?: string | null;
  is_shared?: boolean;
  shared_with?: Array<{ user_id: string; user_name: string }>;
  shared_group_id?: string;
}

export interface TripUpdatePayload {
  /** Put back the vehicle Bluetooth detected, undoing a choice made by hand. */
  vehicle_auto?: boolean;
  vehicle_id?: string;
  vehicle_name?: string;
  fuel_type?: string;
  mpg?: number;
  cost_per_gallon?: number;
  activity_type?: string;
  notes?: string;
  start_name?: string;
  end_name?: string;
  start_address?: string;
  end_address?: string;
}

export interface TripsResponse {
  trips: Trip[];
  total_trips: number;
}

export interface RoutePoint {
  t: number;
  lat: number;
  lon: number;
  acc?: number | null;
  spd?: number | null;
  brg?: number | null;
  bat?: number | null;
}

export interface TripRouteResponse {
  trip_id?: string;
  workout_id?: string;
  points: RoutePoint[];
}

export interface Workout {
  id: string;
  user_id: string;
  activity_type: string;
  start_time: number;
  end_time?: number;
  duration_seconds?: number;
  distance_miles?: number;
  avg_speed_mph?: number | null;
  top_speed_mph?: number | null;
  steps?: number | null;
  steps_source?: 'pedometer' | 'gps_estimate' | null;
  notes?: string | null;
  /**
   * Geo writes `in_progress` for a running session and `completed` once it is
   * filed into history -- there is no `active` value, which is what made the
   * old client-side scan for one impossible to match.
   */
  /** True when geo inferred this from the breadcrumb trail rather than a manual start/stop. */
  auto_detected?: boolean;
  status: 'in_progress' | 'completed';
}

export interface WorkoutsResponse {
  workouts: Workout[];
  total?: number;
}

export interface StepsResponse {
  user_id: string;
  /** Present on the wire (geo echoes the requested window). */
  days?: number;
  daily_steps: Record<string, number>;
  today: number;
  /**
   * Omitted by geo's no-redis early return, so treat it as optional even though
   * the happy path always sends it.
   */
  goal?: number;
  /**
   * Per-device contribution to *today*, e.g. `{ phone: 368 }`. Present so the
   * UI can explain a total that no single device counted.
   */
  sources?: Record<string, number>;
  /**
   * Epoch seconds of the phone's last successful upload, or null if it has
   * never synced. Added because without it a frozen number is
   * indistinguishable from a live one.
   */
  last_synced?: number | null;
}

/**
 * Ranges the step-history endpoint understands. Mirrors the server's
 * `step_history.RANGE_DAYS`; the server 422s on anything else.
 */
export type StepRange = 'D' | 'W' | 'M' | '3M' | 'Y';

export interface StepRangeBucket {
  label: string;
  /** ISO date, inclusive. */
  start: string;
  end: string;
  steps: number;
  /**
   * Days in this window with no reading at all. Kept apart from `steps` so a
   * gap is never drawn as a genuine zero.
   */
  days_missing: number;
  days_recorded: number;
  complete: boolean;
}

export interface StepRangeResponse {
  user_id: string;
  range: StepRange;
  label: string;
  buckets: StepRangeBucket[];
  total: number;
  daily_average: number;
  days_recorded: number;
  goal: number | null;
  /**
   * The user's own median daily steps, or null when there is not enough
   * history for it to mean anything. Never a population average.
   */
  baseline: number | null;
  /** How many days a baseline needs before it is worth comparing against. */
  baseline_min_days: number;
  /** True when the window is too short for `baseline` to be meaningful. */
  thin: boolean;
  has_gaps: boolean;
  /** Null when no day in the window was actually measured. */
  best: { label: string; steps: number } | null;
  /**
   * Hour-by-hour breakdown, sent only for `range: 'D'` and only once the
   * phone has actually reported hours. Deliberately optional rather than an
   * empty array: an unrecorded day must not look like 24 hours of zero.
   */
  hourly?: StepHourBucket[];
  /** The busiest recorded hour of today, or absent along with `hourly`. */
  peak?: StepHourBucket;
}

export interface StepHourBucket {
  /** 0-23, the phone's own local hour. */
  hour: number;
  /** Server-formatted `HH:00` label. */
  label: string;
  steps: number;
}

// --- Health hub -----------------------------------------------------------
// The health service owns these; steps/workouts stay in the geo types above.

export type HealthConfidence = 'low' | 'medium' | 'high';

/** A score that carries its evidence, not just a number. */
export interface HealthScore {
  score: number | null;
  label: string;
  detail: string;
  confidence: HealthConfidence;
  /** Signals that were absent, in plain language. */
  missing: string[];
  components: Record<string, number>;
}

export interface HealthProfile {
  user_id: string;
  exists: boolean;
  display_name: string;
  birth_year: number | null;
  height_cm: number | null;
  sex: 'female' | 'male' | 'unspecified' | null;
  activity_level: 'sedentary' | 'light' | 'moderate' | 'active' | 'very_active';
  goal: 'lose' | 'maintain' | 'gain' | 'balance';
  units: 'imperial' | 'metric';
  kid_mode: boolean;
  /** Kid mode is forced on for every minor (family role or a birth year under 18). */
  kid_mode_locked?: boolean;
  sleep_need_minutes: number | null;
  water_goal_ml: number | null;
  weekly_active_minutes: number | null;
  /** Which hub cards are on (services/health/preferences.py); fasting starts off, adults only. */
  metrics: Record<HealthMetricSwitch, boolean>;
  /** The switches this person may change, in settings order. */
  metric_catalog: Array<{ key: HealthMetricSwitch; label: string; default: boolean }>;
  /** The dashboard card order, sizes and hidden flags (services/health/preferences.py). */
  dashboard: HealthDashboardItem[];
  /** Every card the dashboard knows, in the order a fresh one uses. */
  dashboard_catalog: Array<{ key: HealthDashboardCardKey; label: string; default: boolean }>;
  updated_at?: string;
}

export type HealthMetricSwitch =
  | 'readiness'
  | 'checkin'
  | 'sleep'
  | 'nutrition'
  | 'water'
  | 'steps'
  | 'active_minutes'
  | 'streaks'
  | 'weekly_digest'
  | 'family_challenge'
  | 'cheers'
  | 'lessons'
  | 'coach'
  | 'jarvis_use'
  | 'fasting';

/** Card width in the dashboard grid: small one cell, medium two, large the row. */
export type HealthCardSize = 'small' | 'medium' | 'large';

export type HealthDashboardCardKey =
  | 'readiness'
  | 'rings'
  | 'steps'
  | 'active_minutes'
  | 'sleep'
  | 'nutrition'
  | 'water'
  | 'fasting'
  | 'cycle'
  | 'screen_time'
  | 'family_challenge'
  | 'shared_with_you'
  | 'digital_wellbeing'
  | 'cheers'
  | 'coach'
  | 'lessons'
  | 'weekly_digest'
  | 'jarvis_use'
  | 'streaks';

export interface HealthDashboardItem {
  key: HealthDashboardCardKey;
  /** Optional on the wire for older servers; the client fills it from its catalog. */
  label?: string;
  hidden: boolean;
  size: HealthCardSize;
}

export interface SleepSession {
  id: number;
  user_id: string;
  /** Local date the person woke up (YYYY-MM-DD). */
  night: string;
  bedtime: string | null;
  wake_time: string | null;
  duration_minutes: number;
  efficiency: number | null;
  quality: number | null;
  stages: Record<string, unknown>;
  source: string;
  external_id: string | null;
  note: string;
}

export interface HealthCheckin {
  id: number;
  user_id: string;
  day: string;
  energy: number | null;
  mood: number | null;
  soreness: number | null;
  stress: number | null;
  note: string;
  updated_at: string;
}

export interface FoodDensity {
  band: 'green' | 'yellow' | 'orange';
  label: string;
  calories_per_100g: number;
}

export interface FoodEntry {
  id: number;
  user_id: string;
  day: string;
  meal: 'breakfast' | 'lunch' | 'dinner' | 'snack';
  name: string;
  brand: string;
  /** Per serving; multiply by `servings` for the logged amount. */
  calories: number;
  protein_g: number;
  carbs_g: number;
  fat_g: number;
  fiber_g: number | null;
  sugar_g: number | null;
  sodium_mg: number | null;
  servings: number;
  serving_grams: number | null;
  barcode: string | null;
  recipe_path: string | null;
  source: string;
  external_id: string | null;
  /** USDA category resolved server-side from the seed record, if any. */
  category: string | null;
  created_at: string;
  density: FoodDensity | null;
}

export interface NutritionTarget {
  /** `unavailable` names the missing profile fields instead of guessing. */
  kind: 'adult_range' | 'teen_guidance' | 'unavailable';
  min: number | null;
  max: number | null;
  bmr: number | null;
  tdee: number | null;
  goal: string;
  note: string;
  missing: string[];
  deficit_allowed: boolean;
  protein_g: number | null;
  carbs_g: number | null;
  fat_g: number | null;
}

export interface NutritionDay {
  user_id: string;
  day: string;
  entries_count: number;
  /** False means nothing was logged, which is not the same as eating zero. */
  logged: boolean;
  totals: {
    calories: number;
    protein_g: number;
    carbs_g: number;
    fat_g: number;
    fiber_g: number;
  };
  meals: Record<
    string,
    {
      entries: FoodEntry[];
      calories: number;
    }
  >;
  target: NutritionTarget;
}

export interface NutritionDayTotals {
  calories: number;
  protein_g: number;
  carbs_g: number;
  fat_g: number;
  fiber_g: number;
  entries: number;
}

export interface NutritionHistory {
  user_id: string;
  start: string;
  end: string;
  /** Only days with food logged; a quiet day is absent, not zero. */
  days: Array<NutritionDayTotals & { day: string }>;
}

export interface HealthMetricSample {
  id: number;
  user_id: string;
  metric: string;
  value: number;
  unit: string;
  recorded_at: string;
  source: string;
  external_id: string | null;
  metadata: Record<string, unknown>;
}

export interface HealthMetricHistory {
  user_id: string;
  metric: string;
  unit: string;
  days: number;
  samples: HealthMetricSample[];
  latest: HealthMetricSample | null;
  /** The read is capped; `truncated` says there was more than the cap. */
  limit?: number;
  truncated?: boolean;
}

/** A child's week for their parents (Phase 11 step 6), built from what was reported. */
export interface GuardianRecap {
  week: { start: string; end: string };
  has_data: boolean;
  screen: {
    total_min: number;
    daily_avg_min: number;
    days_reported: number;
    prev_total_min: number | null;
    change_pct: number | null;
    busiest_day: string;
    busiest_min: number;
    late_nights: number;
  } | null;
  top_apps: Array<{ package: string; minutes: number }>;
  media: Array<{ title: string; count: number }>;
  web: { top: Array<{ domain: string; visits: number }>; blocked: Array<{ domain: string; count: number }> };
  comms: { calls: number; call_contacts: number; messages: number; message_contacts: number };
  faith: { bible_days: number };
  concerns: GuardianConcernSummary[];
  highlights: string[];
}

export type ConcernLevel = 'medium' | 'high' | 'severe';

/**
 * Who a scanned picture or voice message came from, what app it came through,
 * and the words that came with it (services/common/concern_review.py
 * `message_context`). A flagged photo of a bruise means one thing from a friend
 * and another in a thread of threats, which is why the phone sends this.
 */
export interface MessageContext {
  source?: string | null;
  direction?: 'in' | 'out' | null;
  contact?: string | null;
  number?: string | null;
  group?: string[] | null;
  message_text?: string | null;
  app?: string | null;
  package?: string | null;
  conversation?: string | null;
  sent_at?: number | null;
}

/** How a concern was weighed: by the household's local model in context, or by the phrase list alone (and why). */
export interface ConcernReview {
  by: 'model' | 'phrases' | 'vision';
  verdict?: 'confirmed' | 'doubted' | 'dismissed' | 'unsure';
  reason: string;
  model?: string;
  /** A video-call frame's second, stricter look. */
  second_check?: { confirmed: boolean; reason: string; model?: string };
}

/** A parent's or administrator's own verdict on a concern. */
export interface HumanConcernReview {
  verdict: 'confirmed' | 'dismissed';
  by: string;
  at: string;
  note?: string;
}

export interface GuardianConcernSummary {
  category: string;
  label: string;
  level: ConcernLevel;
  count: number;
  latest: { at: string; excerpt: string; feature: string; review?: ConcernReview | null } | null;
}

export interface GuardianPrompt {
  signal: string;
  title: string;
  ref: string;
  verse: string;
  prayer: string;
  starter: string;
}

export interface GuardianJournalNote {
  id: number;
  author: string;
  child: string;
  text: string;
  shared: boolean;
  created_at: string;
}

export interface ActivityEvent {
  user: string;
  feature: string;
  item: string;
  action: string;
  at: string;
  duration_s?: number | null;
  detail?: Record<string, unknown>;
}

/** A night estimated from device use (ISO times with offset); the person corrects it before saving. */
export interface SleepEstimate {
  night: string;
  bedtime: string;
  wake_time: string;
  duration_minutes: number;
  wakeups: number;
  awake_minutes: number;
  devices: number;
}

export type HealthWeeklyMetric = 'sleep_minutes' | 'sleep_score' | 'calories' | 'water_ml' | 'energy' | 'mood';

/** The member's own switches for the summary a doctor can read. */
export interface ClinicianConsent {
  consented: boolean;
  consented_at: string | null;
  include_cycle: boolean;
  /** Only an adult the cycle panel applies to may add cycle data. */
  cycle_allowed: boolean;
}

export interface ClinicianMeasurement {
  latest: { value: number; unit: string; recorded_at: string; source: string } | null;
  count: number;
  min: number | null;
  max: number | null;
  unit: string;
  trend: Array<{ week_start: string; median: number | null }>;
}

export interface ClinicianExport {
  generated_at: string;
  user_id: string;
  window_days: number;
  first_day: string;
  last_day: string;
  profile: {
    display_name: string;
    birth_year: number | null;
    age_years: number | null;
    sex: string | null;
    height_cm: number | null;
    activity_level: string | null;
    goal: string | null;
    units: 'metric' | 'imperial' | null;
    kid_mode: boolean;
  };
  measurements: Record<string, ClinicianMeasurement>;
  sleep: {
    nights: Array<{
      night: string;
      bedtime: string | null;
      wake_time: string | null;
      duration_minutes: number | null;
      efficiency: number | null;
      quality: number | null;
      source: string;
    }>;
    average_minutes: number | null;
    average_efficiency: number | null;
    need_minutes: number | null;
  };
  checkins: {
    days_logged: number;
    average_energy: number | null;
    average_mood: number | null;
    average_soreness: number | null;
    average_stress: number | null;
  };
  nutrition: {
    days_logged: number;
    average_calories: number | null;
    average_protein_g: number | null;
    average_carbs_g: number | null;
    average_fat_g: number | null;
    average_fiber_g: number | null;
    average_water_ml: number | null;
    water_goal_ml: number | null;
  };
  cycle: {
    average_cycle_length: number | null;
    average_period_length: number | null;
    periods: Array<{ start_day: string; end_day: string | null; flow: string | null }>;
    logs: Array<{ day: string; symptoms: string[]; mood: number | null; energy: number | null }>;
  } | null;
  excluded: string[];
}

/** One merged change that went live with a deploy. */
export interface ChangelogChange {
  sha: string;
  pr: number | null;
  title: string;
  details: string[];
  /** Service names; "*" is a change every service carries. */
  services: string[];
  at: string;
}

export interface ChangelogDeploy {
  id: string;
  at: string;
  sha: string;
  /** Only admins are sent the ones that did not finish. */
  outcome: 'ok' | 'failed' | 'stopped';
  services: string[];
  changes: ChangelogChange[];
  reason: string;
}

/** A birthday, anniversary or season the household can celebrate. */
export interface CelebrationCard {
  id: string;
  name: string;
  kind: string;
  date: string;
  days_until: number;
  source: string;
  person?: string | null;
  announce: { text: string };
  decoration_scenes: Array<{ name?: string; domain: string; service: string }>;
  note?: string;
}

/** Seven days against the seven before; a metric nobody logged is null, never zero. */
export interface HealthWeekly {
  user_id: string;
  start: string;
  end: string;
  /** Calories are absent for a profile in kid mode. */
  metrics: HealthWeeklyMetric[];
  days_logged: number;
  averages: Partial<Record<HealthWeeklyMetric, number | null>>;
  last_week: Partial<Record<HealthWeeklyMetric, number | null>>;
  best_sleep: { day: string; minutes: number | null; score: number | null } | null;
  changes: Array<{
    metric: HealthWeeklyMetric;
    this_week: number;
    last_week: number;
    delta: number;
    direction: 'up' | 'down';
  }>;
  days: Array<{ day: string } & Partial<Record<HealthWeeklyMetric, number | null>>>;
}

export type HealthChallengeKind = 'water_days' | 'sleep_nights' | 'cook_nights' | 'step_days';

/** One member's week: only the days their own logs counted. */
export interface HealthChallengeStanding {
  user_id: string;
  count: number;
  days: string[];
  reached: boolean;
  /** True when the member has no goal of their own and the guideline goal is used. */
  guideline_goal: boolean;
  /** Step challenges only: geo's steps could not be read, so the count is not known (not zero). */
  unavailable?: boolean;
}

export interface HealthChallenge {
  id: number;
  kind: HealthChallengeKind;
  title: string;
  unit: string;
  detail: string;
  week_start: string;
  week_end: string;
  target_days: number;
  created_by: string;
  joined: boolean;
  leaderboard: HealthChallengeStanding[];
}

export interface HealthChallengeWeek {
  week_start: string;
  week_end: string;
  /** Adults (and admins) may start one; minors and unknown roles may only join. */
  can_create: boolean;
  kinds: Array<{ kind: HealthChallengeKind; title: string; unit: string; detail: string; taken: boolean }>;
  challenges: HealthChallenge[];
}

export interface HealthSummary {
  user_id: string;
  day: string;
  profile: HealthProfile;
  /** Guideline defaults in use, e.g. `sleep_need_minutes`. */
  defaults_used: string[];
  sleep: {
    last_night: SleepSession | null;
    score: HealthScore | null;
    need_minutes: number;
    history: SleepSession[];
  };
  readiness: HealthScore | null;
  checkin: HealthCheckin | null;
  nutrition: NutritionDay;
  water: {
    ml: number;
    goal_ml: number;
    percent: number | null;
    logged: boolean;
  };
  metrics: Record<string, HealthMetricSample>;
  resting_hr_baseline: number | null;
  /** Always null: activity belongs to geo and is composed by the UI. */
  activity: null;
  /** Owner-only and absent unless cycle tracking is on. */
  cycle: HealthCycleSummary | null;
  alerts: string[];
}

export interface FoodSearchItem {
  code: string;
  name: string;
  brand: string;
  image: string | null;
  serving_size: string | null;
  serving_grams: number | null;
  /** 'usda_fdc' for generic foods from the local seed, 'openfoodfacts' for branded. */
  source?: 'usda_fdc' | 'openfoodfacts';
  /** Household measures from the seed ("1 cup, chopped" = 91 g). */
  portions?: Array<{ label: string; grams: number }>;
  /** USDA food category, only for seed results. */
  category?: string | null;
  per_100g: {
    calories: number | null;
    protein_g: number | null;
    carbs_g: number | null;
    fat_g: number | null;
    fiber_g: number | null;
    sugar_g: number | null;
    sodium_mg: number | null;
  };
}

export interface HealthShare {
  viewer: string;
  scope: 'sleep' | 'nutrition' | 'cycle' | 'digital' | 'fasting';
}

export interface HealthFamilyPerson {
  user_id: string;
  scopes: string[];
  sleep?: {
    duration_minutes: number | null;
    score: number | null;
    label: string | null;
    logged: boolean;
  };
  nutrition?: {
    logged: boolean;
    /** Null when the viewer is in kid mode: no calorie numbers, not even a parent's. */
    calories: number | null;
  };
  /**
   * Phase and next period only: never flow, symptoms, notes, period dates or
   * the cycle day (today minus it would be the last period's start).
   */
  cycle?: {
    applicable: boolean;
    enabled: boolean;
    phase: string | null;
    phase_label: string | null;
    next_period_start: string | null;
    days_until_next_period: number | null;
    confidence: string | null;
    /** Practical partner ideas that travel with a shared phase. */
    support?: {
      phase: string;
      title: string;
      tips: string[];
    } | null;
  };
  /**
   * An adult's opt-in share of their own digital wellbeing. The health store
   * holds the grant; the gateway fills the day's screen time in from telemetry.
   * A day the phone reported nothing is null, and an unreadable one unavailable.
   */
  digital?: {
    shared: boolean;
    available: boolean;
    screen_time_min: number | null;
    day: string;
  };
  /** A fast the owner chose to share: the one running now and the last finished one. */
  fasting?: {
    active: HealthFast | null;
    last: HealthFast | null;
  };
}

export type CycleFlow = 'spotting' | 'light' | 'medium' | 'heavy';

export interface HealthCycleSummary {
  has_data: boolean;
  phase: 'menstrual' | 'follicular' | 'ovulation' | 'luteal' | 'late' | 'unknown';
  phase_label: string;
  cycle_day: number | null;
  cycle_length_used: number | null;
  cycle_length_source: 'user_average' | 'observed' | null;
  period_length_used: number | null;
  last_period_start: string | null;
  next_period_start: string | null;
  days_until_next_period: number | null;
  estimated_ovulation_day: number | null;
  irregular: boolean;
  variation_days: number | null;
  confidence: 'low' | 'medium' | 'high';
  detail: string;
  disclaimer: string;
}

export interface HealthCyclePeriod {
  id: number;
  start_day: string;
  end_day: string | null;
  flow: CycleFlow;
  note: string;
  source: string;
  external_id: string | null;
  created_at: string;
}

export interface HealthCycleLog {
  id: number;
  day: string;
  symptoms: string[];
  mood: number | null;
  energy: number | null;
  bbt_c: number | null;
  ovulation_test: 'negative' | 'positive' | 'inconclusive' | null;
  note: string;
  updated_at: string;
}

export interface HealthCycleGuidanceItem {
  text: string;
  confidence: 'well_supported' | 'may_help';
  links?: { label: string; href: string }[];
}

export interface HealthCycleGuidanceSection {
  key: string;
  label: string;
  items: HealthCycleGuidanceItem[];
}

export interface HealthCycleGuidance {
  phase: string;
  title: string;
  teen: boolean;
  age_band: string | null;
  disclaimer: string;
  sections: HealthCycleGuidanceSection[];
}

export interface HealthCycleState {
  /** False when not applicable: the UI hides the whole section. */
  applicable: boolean;
  enabled: boolean;
  is_minor: boolean;
  age_band?: string | null;
  age_known?: boolean;
  average_cycle_length: number | null;
  average_period_length: number | null;
  guardian_username: string | null;
  show_fertile_window?: boolean;
  summary: HealthCycleSummary | null;
  guidance?: HealthCycleGuidance | null;
  periods: HealthCyclePeriod[];
  logs: HealthCycleLog[];
  reason?: string;
}


/**
 * One bucket of an event metric's history (workouts, distance, minutes).
 *
 * Deliberately has no `days_missing`/`has_gaps`: a day with no workout is a
 * real zero, unlike a day a pedometer did not report. Absence of data and a
 * zero are different facts for steps and the same fact here, so the type
 * itself does not let them be confused.
 */
export interface MetricRangeBucket {
  label: string;
  start: string;
  end: string;
  value: number;
  /** Days in this bucket where something actually happened. */
  active_days: number;
  quiet: boolean;
}

export interface MetricRangeResponse {
  user_id: string;
  metric: string;
  label: string;
  unit: string;
  format: string;
  range: StepRange;
  range_label: string;
  buckets: MetricRangeBucket[];
  total: number;
  /** Average across days that were active, not across the calendar. */
  per_active_day: number;
  active_days: number;
  /** True when nothing at all happened in the window. */
  empty: boolean;
  best: { label: string; value: number } | null;
}

/** One entry in the personal event timeline (a workout, an earned badge). */
export interface TimelineEvent {
  kind: 'workout' | 'achievement' | 'goal' | 'drive' | 'personal_best';
  at: number;
  title: string;
  detail: string;
  meta: Record<string, unknown>;
  days_ago: number;
  /** The kind's name ("Workout", "Drive") -- a fallback if no time is known. */
  label: string;
  /**
   * Time of day ("8:05 AM") as the server computed it, in the zone it used to
   * bucket the day. Must be shown rather than formatting `at` locally: the
   * device's own zone could file the event on a different day than the group
   * it is listed under. "" when unknown.
   */
  time_label: string;
  icon: string;
}

export interface TimelineDay {
  day: string;
  relative: string;
  events: TimelineEvent[];
}

export interface TimelineResponse {
  user_id: string;
  /** The window that was requested. */
  window_days: number;
  /** How many day groups came back; NOT the same as window_days. */
  day_count: number;
  groups: TimelineDay[];
  total_events: number;
  /** Explicit, so the UI says "nothing recorded yet" rather than showing a blank list. */
  empty: boolean;
}

export interface MetricCatalogResponse {
  available: string[];
  /**
   * Metrics a person would expect to see, with the reason each is absent.
   *
   * Surfacing the reason is the point: calories looks like a missing feature
   * when it is actually a field nothing ever writes.
   */
  unavailable: Record<string, string>;
}

export interface ActivityTrendsResponse {
  user_id: string;
  days: number;
  steps_today: number | null;
  steps_goal: number;
  daily_steps: Record<string, number>;
  steps_avg: number | null;
  steps_average?: number | null;
  steps_best: { date: string; steps: number } | null;
  workout_count: number;
  workouts_by_type: Record<string, number>;
  workout_distance_miles: number;
  trip_count: number;
  trip_distance_miles: number;
  drive_fuel_gallons: number;
  drive_cost_usd: number;
  analysis: string | null;
  analysis_available: boolean;
  generated_at: number;
  cached?: boolean;
}

export type ActivityWindow = 'today' | 'week' | 'month';

/** One person's opt-in shared activity; only the scopes they chose appear. */
export interface SharedActivityUser {
  username: string;
  window: string;
  steps_total?: number;
  steps_average?: number;
  steps_today?: number;
  workout_count?: number;
  workout_distance_miles?: number;
  drive_distance_miles?: number;
  points?: number;
  achievements_earned?: number;
}

export interface ActivityFeedResponse {
  status: string;
  viewer: string;
  window: string;
  users: SharedActivityUser[];
}

export interface ActivitySummaryResponse extends Omit<SharedActivityUser, 'username'> {
  status: string;
  user_id: string;
  days: number;
}

/** A user's last known GPS fix as stored by Identity. */
export interface StarGrant {
  stars: number;
  balance: number;
  reason: string;
  note?: string;
  granted_by: string;
  at: number;
}

export interface StarsResponse {
  user_id: string;
  stars: number;
  grants: StarGrant[];
}

export interface AwardsResponse {
  user_id: string;
  stars: number;
  awards: StarGrant[];
}

/**
 * The Skylight half of an admin grant.
 *
 * Reported separately from the ledger write on purpose: the ledger is the source
 * of truth and a mirror failure must not undo a grant, so the UI says "recorded,
 * mirror failed" rather than pretending either both or neither happened.
 */
export interface StarMirrorOutcome {
  status: 'SUCCESS' | 'FAILURE' | 'SKIPPED';
  message?: string;
}

export interface AdminStarGrantResponse {
  user_id: string;
  ledger: StarGrant;
  skylight: StarMirrorOutcome;
}

export interface AllowanceRule {
  id: string;
  user_id: string;
  stars: number;
  frequency: 'weekly' | 'monthly';
  day_of_week?: number | null;
  day_of_month?: number | null;
  note: string;
  enabled: boolean;
  created_at: number;
  updated_at: number;
  last_applied_period?: string | null;
  last_applied_at?: number | null;
  due_today?: boolean;
}

export interface AllowancesResponse {
  rules: AllowanceRule[];
  today?: string;
}

export interface ActivityGoals {
  daily_steps: number;
  weekly_steps: number;
  workouts_per_week: number;
  weekly_distance_miles: number;
}

export interface EarnedAchievement {
  id: string;
  name: string;
  description: string;
  points: number;
  earned_on: string;
}

export interface NextUpAchievement {
  id: string;
  name: string;
  description: string;
  points: number;
  current: number;
  target: number;
  remaining: number;
  percent: number;
}

export interface AchievementsResponse {
  user_id: string;
  earned: EarnedAchievement[];
  next_up: NextUpAchievement[];
  points: number;
  goals: ActivityGoals;
}
/** GET /api/geo/eta: drive time by road (OSRM) from a person's latest fix. */
export interface EtaResponse {
  user_id: string;
  to: string;
  arrived: boolean;
  duration_s: number;
  distance_m: number;
  /** Epoch seconds. */
  eta: number;
  moving: boolean;
  fix_age_s: number;
}

/** GET /api/geo/people/{user}/heading: the "on the way" target, if any. */
export interface HeadingTarget {
  name: string;
  id: string;
}

export interface HeadingResponse {
  heading_to: HeadingTarget | null;
  eta_s?: number;
  eta_at?: number;
}

export interface UserLiveLocation {
  latitude: number;
  longitude: number;
  accuracy?: number | null;
  speed?: number | null;
  bearing?: number | null;
  battery?: number | null;
  /** The phone is charging (or full on the charger); absent from an older app. */
  charging?: boolean | null;
  timestamp?: number;
  updated_at?: number;
  /** What the phone's activity recognition says: driving, cycling, walking, still, unknown. */
  activity?: string | null;
  /** The person paused location sharing: no position, just that (and until when, epoch s). */
  paused?: boolean;
  paused_until?: number | null;
}

/** A place saved from Wander - a point + radius, shared with the family or private to its owner. */
export interface SavedPlace {
  id: string;
  entity_id: string;
  name: string;
  lat: number;
  lon: number;
  radius: number;
  scope: 'family' | 'user';
  owner: string;
  important: boolean;
  notify: string[];
  /** The map pin's icon (lib/avatarMarker PLACE_KINDS); absent means automatic. */
  icon?: string;
  created_at?: number;
}

/** What the Wander UI sends when adding or editing a saved place. */
export interface SavedPlaceInput {
  name?: string;
  lat?: number;
  lon?: number;
  radius?: number;
  scope?: 'family' | 'user';
  important?: boolean;
  notify?: string[];
  /** "" for automatic (from the name). */
  icon?: string;
}

/** A spot someone keeps spending a long time at, worth offering to save as a place. */
export interface VisitSuggestion {
  lat: number;
  lon: number;
  count: number;
  total_s: number;
  last_since: number;
  last_ts: number;
  /** A best-effort nearby name for the spot. */
  place: string;
}

/** One waiting person watch, as geo keeps it (server-local state, fires once). */
export interface PersonWatch {
  id: string;
  person: string;
  zone: string;
  zone_name: string;
  on: 'arrive' | 'leave' | 'not_there_by';
  /** 24-hour household time; only for a not_there_by watch, null otherwise. */
  by: string | null;
  created_at: number;
}

export type TelemetryReportType = 'health' | 'power';export type TelemetryReportPeriod = 'daily' | 'weekly' | 'monthly' | 'yearly';

export interface TelemetrySchedule {
  id: string;
  user: string;
  type: TelemetryReportType;
  period: TelemetryReportPeriod;
  run_at: string;
  timezone: string;
  enabled: boolean;
  next_run_at: string | null;
  last_run_at: string | null;
  last_status: string | null;
  last_error: string | null;
  attempts: number;
}

export interface TelemetryReport {
  id: string;
  user: string;
  type: TelemetryReportType;
  period: TelemetryReportPeriod;
  status: 'ready' | 'no_data' | string;
  analysis: string | null;
  stats: Record<string, unknown>;
  window_start?: string;
  window_end?: string;
  generated_at: string;
}

export interface TelemetryNotification {
  id: string;
  kind: 'report_ready' | 'report_failed' | string;
  report_type?: TelemetryReportType;
  period?: TelemetryReportPeriod;
  report_id?: string;
  title: string;
  /** Detail line for notices sent by other services (arrivals, reminders). */
  body?: string;
  error?: string;
  created_at: string;
  read: boolean;
  /** Where a tap goes: `data.link` (lib/noticeLink.ts), else `data.url`, an in-app path, as on the phone. */
  data?: { url?: string; link?: import('../lib/noticeLink').NoticeLink } & Record<string, unknown>;
  /** The notice's buttons (docs/PUSH.md), at most three. */
  actions?: NoticeAction[];
}

/** A notice button: `view` opens `url`; `callback` and `reply` (text first) post to `/api/push/action`. */
export interface NoticeAction {
  label: string;
  type: 'view' | 'callback' | 'reply';
  url?: string;
  callback?: string;
  params?: Record<string, unknown>;
}


// Bible (services/bible)

/** A Calibre book tagged "Bible", as Admin > Bible shows it (bible tagged.py). */
export interface TaggedBible {
  id: number;
  title: string;
  authors: string[];
  file: string | null;
  format: string | null;
  /** The translation, worked out from the title, or null when it cannot be told. */
  code: string | null;
  edition: string | null;
  edition_name: string | null;
  state: 'installed' | 'ready' | 'failed' | 'needs attention';
  reason: string;
  installed_at: string | null;
}

/** A Calibre book tagged "Concordance" or "Strong's", as Admin > Bible shows it. */
export interface TaggedConcordance {
  id: number;
  title: string;
  authors: string[];
  file: string | null;
  state: 'installed' | 'installing' | 'ready' | 'failed' | 'needs attention';
  reason: string;
}

export interface BibleLexiconStatus {
  installed: boolean;
  entries: number;
  occurrences: number;
  source: string;
}

export interface BibleConcordances {
  installed: BibleLexiconStatus;
  books: TaggedConcordance[];
  job: { state: 'idle' | 'running' | 'failed'; book_id: number | null; title: string; message: string };
  tags: string[];
}

/** Where a Strong's word is used: every verse from an interlinear, or those the concordance's text gave. */
export interface BibleLexiconOccurrences {
  source: 'interlinear' | 'concordance' | 'none';
  total: number;
  complete: boolean;
  verses: { reference: string; osis: string; chapter: number; verse: number; word: string; context: string }[];
}

/** One Strong's entry, BLB-style (bible concordance.py). */
export interface BibleLexiconEntry {
  strongs: string;
  language: 'hebrew' | 'aramaic' | 'greek' | string;
  /** The original word, from the interlinear when one is installed. */
  lemma: string;
  transliteration: string;
  part_of_speech: string;
  gk: string;
  definition: string;
  gloss: string;
  usage: { word: string; count: number }[];
  usage_total: number;
  source: string;
  blb_url: string | null;
  occurrences: BibleLexiconOccurrences;
}

export interface BibleLexiconWord {
  word: string;
  original: string;
  transliteration: string;
  strongs: string;
  definition: string;
  in_lexicon: boolean;
  context?: string;
}

/** One piece of a KJV verse: a word (with its Strong's number when known) or the space and punctuation between. */
export interface BibleVerseToken {
  text: string;
  strongs?: string;
  /** True when the number is the one this word nearly always carries, not one printed for this verse. */
  inferred?: boolean;
  transliteration?: string;
  definition?: string;
}

export interface BibleLexiconVerse {
  reference: string;
  source: 'interlinear' | 'concordance';
  words: BibleLexiconWord[];
  /** The verse word for word in the KJV, as Blue Letter Bible sets it; null when the KJV is not installed. */
  text_version?: string | null;
  tokens?: BibleVerseToken[];
}

export interface BibleLexiconHit {
  strongs: string;
  transliteration: string;
  definition: string;
  usage_total: number;
}

export interface BibleVersionInfo {
  code: string;
  name: string;
  language: string;
  license_class: 'public_domain' | 'licensed' | string;
  /** Who owns the text, for the copyrighted translations. */
  rights_holder: string;
  /** False when we know the translation but its text is not on this server. */
  installed: boolean;
  verse_count: number | null;
  imported_at: string | null;
  /** How many study Bibles explain this translation on this server. */
  editions: number;
  /**
   * True for the translation the reader gets when nothing is chosen. The
   * manifest marks exactly one, so the default is never whichever
   * translation happens to sort first.
   */
  primary: boolean;
  /**
   * The online provider that can install this translation ("api.bible"), or
   * empty when its text has to be supplied as a file.
   */
  provider: string;
  /**
   * Why an uninstalled translation is absent, or the do-not-redistribute
   * warning for an installed copyrighted one. Empty when there is nothing
   * to say.
   */
  note: string;
}

export interface BibleBookInfo {
  osis: string;
  name: string;
  order: number;
  chapters: number;
}

export interface BibleVerse {
  version: string;
  osis: string;
  book_name: string;
  chapter: number;
  verse: number;
  reference: string;
  text: string;
}

export interface BiblePassageSpan {
  book: string;
  book_name: string;
  chapter_start: number;
  chapter_end: number;
  verse_start: number;
  verse_end: number | null;
  whole_book: boolean;
  display: string;
}

export interface BiblePassage {
  version: string;
  requested: string;
  reference: string;
  spans: BiblePassageSpan[];
  verses: BibleVerse[];
  count: number;
}

export interface BibleSearchHit {
  osis: string;
  book_name: string;
  chapter: number;
  verse: number;
  reference: string;
  text: string;
  /** The translation the text is from (with "all translations", the first that matched). */
  version?: string;
  /** [start, end) character spans of the matched words in `text`. */
  highlights?: number[][];
  /** Every translation searched that has a match at this verse. */
  versions?: string[];
}

export type BibleSearchMatch = 'all' | 'any' | 'exact' | 'meaning';
export type BibleSearchSort = 'rank' | 'canon';

/** How the server read the search text, for the summary line. */
export interface BibleSearchParsed {
  all: string[];
  without: string[];
  scopes: string[];
  versions: string[] | 'all';
  strongs: string[];
  has: string[];
}

export interface BibleSearchResult {
  version: string;
  query: string;
  results: BibleSearchHit[];
  count: number;
  /** Matching verses in all, before paging. */
  total?: number;
  offset?: number;
  versions?: string[];
  sort?: BibleSearchSort;
  /** `like` while the full-text index is still being built; `meaning` for a meaning search. */
  index?: 'fts' | 'like' | 'meaning';
  mode?: 'meaning';
  /** The translation whose verses were embedded, and how much of it is ready (0..1). */
  meaning_version?: string;
  meaning_coverage?: number;
  by_book?: Array<{ osis: string; name: string; count: number }>;
  parsed?: BibleSearchParsed;
}

/** Jarvis's answer to a question of the whole Bible, from the verses search found. */
export interface BibleSearchAnswer {
  question: string;
  version: string;
  depth: BibleStudyDepth;
  /** How the verses were found: by meaning, or by words when meaning search was unavailable. */
  retrieval: 'meaning' | 'words';
  answer: string;
  verses: BibleSearchHit[];
  /** References in the answer that exist, and whether the model was given each one. */
  references: Array<{ reference: string; in_results: boolean }>;
  /** Set when an online model answered because Jarvis's local AI was offline; always shown. */
  online_note?: string | null;
}

/**
 * Jarvis's stored context note for one verse. It is shared study material, not
 * a reader's own writing, so the same note is served to every surface showing
 * that verse in the same translation.
 */
export interface BibleVerseContext {
  key: string;
  version: string;
  edition: string;
  osis: string;
  chapter: number;
  verse: number;
  reference: string;
  text: string;
  body: string;
  model: string;
  verses_used: number;
  notes_used: number;
  generated_at: string | null;
}

export interface BibleVerseOfDay {
  day: string;
  day_of_year: number;
  version: string;
  scope: 'all' | 'ot' | 'nt';
  osis: string;
  book: string;
  book_name: string;
  chapter: number;
  verse: number;
  reference: string;
  text: string;
  /** Present once Jarvis has written (or read) a context note for the verse. */
  context?: BibleVerseContext | null;
}

/**
 * A devotional day. `kind` is `link` for sources we deep-link to (Blue Letter
 * Bible) and `text` for ones we serve ourselves; `skipped` names every source
 * that could not answer and the setting to fix, so an empty devotional is never
 * silent.
 */
export interface BibleDevotionalEntry {
  source: string;
  work: string;
  title: string;
  day_of_year: number;
  kind: 'text' | 'link';
  reference: string;
  text: string;
  url: string;
}

export interface BibleDevotionalSourceInfo {
  code: string;
  title: string;
  priority: number;
  works: string[];
  configured: boolean;
  reason: string;
}

export interface BibleDevotionalResponse {
  day?: string;
  day_of_year?: number;
  source: string;
  entry: BibleDevotionalEntry | null;
  skipped: Array<{ source: string; reason: string }>;
  reason?: string;
  stored?: boolean;
}

export interface BibleMark {
  id: number;
  version_code: string;
  osis: string;
  book_name: string;
  chapter: number;
  verse_start: number;
  verse_end: number | null;
  kind: 'highlight' | 'bookmark' | 'note';
  color: string;
  note_path: string;
  note_preview: string;
  created_at: string | null;
  updated_at: string | null;
}

export interface BiblePosition {
  book: string;
  chapter: number;
  verse: number;
  /** "John 3", present where the server names the saved chapter. */
  reference?: string;
  /** How far into the verse the reader's top edge stopped (0 to 1); present in state responses. */
  fraction?: number;
}

export interface BiblePreferences {
  default_version: string;
  /** Which study Bible explains the text. Empty until one is chosen. */
  default_edition: string;
  /**
   * The reader's own favourite translation, kept apart from the default so
   * "resume where I left off" and "open my favourite" stay two decisions.
   * Empty until one is chosen.
   */
  favorite_version: string;
  /**
   * Which translation is shown beside the one being read. Empty means no
   * comparison; it is never guessed, because quietly showing a second version
   * the reader did not ask for would make it unclear which words they are
   * reading. A translation identical to the default is refused by the server.
   */
  compare_version: string;
  /**
   * Whether study panels may include commentary written for a different
   * translation. Off by default; the reader opts in per session or remembers it.
   */
  cross_version_notes: boolean;
  /**
   * Whether the chapter's commentary sits beside the text while reading, rather
   * than waiting behind a tap. Off by default so the reader starts as text.
   */
  show_notes: boolean;
  font_scale: number;
  line_height: number;
  theme: 'serif' | 'sans';
  /** The opaque page the text is set on. */
  page?: 'dark' | 'sepia' | 'light';
  /** Daily reading reminder, "HH:MM" server-local time; empty is off. */
  reminder_time?: string;
  read_aloud_voice: string;
  split_view: 'compare' | 'parallel';
  /** How a chapter is set: running on in paragraphs, or one verse to a line. */
  layout?: 'flow' | 'verses';
  /** Imported devotional (e.g. "book:2") whose reading leads Today; empty picks the built-in sources. */
  devotional_work?: string;
}

export interface BibleStateResponse {
  username: string;
  position: BiblePosition | null;
  preferences: BiblePreferences;
}

export interface BibleStreaks {
  username: string;
  read_streak_current: number;
  read_streak_longest: number;
  open_streak_current: number;
  open_streak_longest: number;
  days_read: number;
}

export interface BibleStats extends BibleStreaks {
  metrics: Record<string, number>;
  days_opened: number;
  marks: number;
  highlights: number;
  bookmarks: number;
  position: BiblePosition | null;
  last_read_at: string | null;
  /** Every reading event per day (opening the app, searching, reading), keyed YYYY-MM-DD. */
  window: Record<string, number>;
  /** Distinct chapters finished per day over the same window; days with none are left out. */
  chapters_window: Record<string, number>;
  /** The reading plan the reader last opened, or null. */
  last_plan_id: string | null;
}

export interface BibleEarnedAchievement {
  id: string;
  name: string;
  description: string;
  points: number;
  earned_on: string;
}

export interface BibleNextAchievement {
  id: string;
  name: string;
  description: string;
  points: number;
  current: number;
  target: number;
  remaining: number;
  percent: number;
  unit: string;
}

export interface BibleAchievementsResponse {
  username: string;
  points: number;
  newly_earned: BibleEarnedAchievement[];
  earned: BibleEarnedAchievement[];
  next_up: BibleNextAchievement[];
  stars: { granted: number; status: string };
  /** Rules whose backing feature lands in a later phase; they read zero today. */
  pending_rules: string[];
  announced: { posted: number; status: string };
}

export type BibleGameMode = 'daily' | 'verse_race' | 'which_book' | 'fill_blank' | 'next_verse' | 'guess_the_verse' | 'word_find' | 'true_false' | 'books';

export interface BibleGameInfo {
  mode: BibleGameMode;
  name: string;
  blurb: string;
  count: number;
  daily: boolean;
  seconds: number | null;
}

export interface BibleGameQuestion {
  id: number;
  kind: 'which_book' | 'fill_blank' | 'next_verse' | 'book_after' | 'chapter_count' | 'guess_the_verse' | 'word_find' | 'true_false';
  prompt: string;
  options: string[];
  /** The verse, for verse questions; a fill-the-gap verse carries the blank. */
  text?: string;
  /** Shown only when it does not give the answer away. */
  reference?: string;
}

export interface BibleGame {
  mode: BibleGameMode;
  name: string;
  seed: string;
  version: string;
  seconds: number | null;
  questions: BibleGameQuestion[];
  played_today: { correct: number; total: number; duration_ms: number } | null;
}

export interface BibleGameResult {
  mode: BibleGameMode;
  correct: number;
  total: number;
  duration_ms: number;
  /** Whether this was the day's first daily-quiz try (leaderboard + stars). */
  counted: boolean;
  results: BibleGameReviewItem[];
  stars: { granted: number; status: string };
  newly_earned: BibleEarnedAchievement[];
}

export interface BibleGameReviewItem {
  id: number;
  prompt: string;
  correct: boolean;
  chosen: string | null;
  answer: string;
  reference: string;
  text: string;
}

export interface BibleLeaderboard {
  day: string;
  entries: { attempt_id: number; username: string; correct: number; total: number; duration_ms: number; you: boolean }[];
}

/** One finished game, question by question. */
export interface BibleGameReview {
  attempt_id: number;
  username: string;
  mode: BibleGameMode;
  name: string;
  day: string;
  correct: number;
  total: number;
  duration_ms: number;
  results: BibleGameReviewItem[];
}

export type BibleMemoryStage = 'read' | 'cloze' | 'first_letters' | 'recall';

export interface BibleMemoryVerse {
  id: number;
  ref: string;
  set_id: string;
  version: string;
  /** 0 read, 1 fill the gaps, 2 first letters, 3-4 recall, 5 mastered. */
  level: number;
  stage: BibleMemoryStage;
  mastered: boolean;
  due_on: string;
  due: boolean;
  reviews: number;
  lapses: number;
  last_score: number;
  /** Present on due verses: the text and the help its stage gives. */
  text?: string;
  cloze?: { word: string; hidden: boolean }[];
  first_letters?: string;
}

export interface BibleMemorySet {
  id: string;
  name: string;
  blurb: string;
  count: number;
  added: number;
}

export interface BibleMemoryOverview {
  verses: BibleMemoryVerse[];
  due_count: number;
  mastered: number;
  sets: BibleMemorySet[];
  added?: string[];
  skipped?: string[];
}

export interface BibleRecallResult {
  score: number;
  passed: boolean;
  words: { word: string; ok: boolean }[];
  text: string;
  verse: BibleMemoryVerse;
  level_before: number;
  newly_earned: BibleEarnedAchievement[];
}

export interface BiblePlanReading {
  ref: string;
  osis: string;
  chapter_start: number;
  chapter_end: number;
}

export interface BiblePlanInfo {
  id: string;
  name: string;
  blurb: string;
  days: number;
  category: string;
  chapters: number;
}

export interface BiblePlanEnrollment {
  plan_id: string;
  name: string;
  started_on: string;
  finished_on: string | null;
  days: number;
  completed: number;
  completed_days: number[];
  percent: number;
  calendar_day: number;
  current_day: number | null;
  next_day: number | null;
  /** Days before today still unread. */
  behind: number;
  finished: boolean;
  today: { day: number; readings: BiblePlanReading[] } | null;
  newly_earned?: BibleEarnedAchievement[];
}

export interface BiblePlanDetail {
  id: string;
  name: string;
  blurb: string;
  days: { day: number; readings: BiblePlanReading[]; done: boolean }[];
  enrollment: BiblePlanEnrollment | null;
}

export interface BiblePlanGroupSummary {
  id: number;
  plan_id: string;
  plan_name: string;
  name: string;
  started_on: string;
  created_by: string;
  /** My status in the group: invited, joined, or declined. */
  status: 'invited' | 'joined' | 'declined';
  joined_at: string | null;
  is_creator: boolean;
}

export interface BiblePlanGroupMemberRow {
  username: string;
  status: 'invited' | 'joined' | 'declined';
  completed: number;
  percent: number;
  behind: number;
  finished: boolean;
  current_day: number | null;
  read_today: boolean;
  started_on: string;
}

export interface BiblePlanGroupBoard {
  id: number;
  plan_id: string;
  plan_name: string;
  name: string;
  started_on: string;
  created_by: string;
  is_creator: boolean;
  my_status: 'invited' | 'joined' | 'declined';
  today: string;
  members: BiblePlanGroupMemberRow[];
  counts: {
    total: number;
    joined: number;
    invited: number;
    declined: number;
    finished: number;
    read_today: number;
  };
}

export interface BiblePlanGroupCreatePayload {
  name?: string;
  /** Usernames to invite (the caller is joined automatically and is excluded). */
  members: string[];
  /** Shared start date; pass today's date when the group starts now. */
  started_on?: string;
}

export interface BibleActivitySummary {
  username: string;
  days_read: number;
  chapters_read: number;
  books_read: number;
  read_streak_current: number;
  read_streak_longest: number;
  achievements: Array<{ id: string; name: string }>;
  points: number;
}

export interface BibleActivityFeed {
  entries: BibleActivitySummary[];
  members: string[];
  count?: number;
  note?: string;
}

export interface BibleGraceDayResponse {
  ok: boolean;
  grace_day_date: string;
  message: string;
}

export interface BibleEncouragementVerse {
  reference: string;
  text: string;
  book: string;
  chapter: number;
  verse: number;
}

export interface BibleBlbLink {
  ref: string;
  url: string;
  tool: string | null;
}

/** One original-language word of an imported interlinear (STEPBible TAGNT/TAHOT). */
export interface BibleInterlinearWord {
  /** Original word (Greek or Hebrew). */
  w: string;
  /** Transliteration. */
  t: string;
  /** English for this word in context. */
  e: string;
  /** Strong's number, e.g. G0025 or H7225G. */
  s: string;
  /** Grammar code. */
  g: string;
  /** Dictionary (lexical) form. */
  l: string;
  /** Short gloss. */
  d: string;
  /** Edition code when the word is not in every edition or manuscript tradition. */
  k?: string;
  /** Blue Letter Bible lexicon page for the Strong's number. */
  x?: string;
}

export interface BibleInterlinear {
  ref: string;
  /** False when nothing is imported for this passage: use Blue Letter Bible's instead. */
  available: boolean;
  attribution: string | null;
  verses: Array<{ reference: string; language: 'greek' | 'hebrew' | string; words: BibleInterlinearWord[] }>;
}

export interface BibleInterlinearCoverage {
  books: Array<{ book: string; language: string; source: string; verses: number }>;
  verse_count: number;
  attribution: string;
}

export interface BibleInterlinearImport {
  status: 'succeeded' | 'failed';
  message: string;
  verses: number;
  words: number;
  imported_books: string[];
  coverage: BibleInterlinearCoverage;
}

/**
 * An answer about the passage being read.
 *
 * The model is given the verses on screen and the study notes stored for them
 * and nothing else, so the answer can be checked against what the reader can
 * see. A question the passage does not answer comes back saying so rather than
 * guessing -- the counts say how much material the answer had to work with.
 */
export type BibleStudyDepth = 'child' | 'teen' | 'adult';

/** One line of a streamed study answer. */
export type BibleStudyStreamEvent =
  | { type: 'start'; reference: string; version: string; edition: string; edition_name: string; depth: BibleStudyDepth; verses_used: number; notes_used: number; related_used?: number; library_used?: number; web_used?: number }
  | { type: 'text'; text: string }
  /** `online_note` is set when an online model answered because the local AI was offline. */
  | { type: 'done'; answer: string; references: string[]; online_note?: string | null }
  | { type: 'error'; detail: string; status?: number };

/**
 * Study apparatus for a passage, kept out of the verse text itself.
 *
 * A study Bible carries commentary, footnotes and introductions next to the
 * scripture; we store them apart and load them only when asked, so the reading
 * surface stays plain. `ordinal` keeps several notes of one kind in the order
 * the publisher put them.
 */
export interface BibleStudyNote {
  osis: string;
  book: string;
  chapter: number;
  verse: number;
  reference: string;
  kind: BibleStudyNoteKind;
  ordinal: number;
  body: string;
  source: string;
  /** Which translation this commentary was written for. */
  version: string;
  version_name: string;
  /** Which study Bible it came from. */
  edition: string;
  edition_name: string;
}

export type BibleStudyNoteKind = 'commentary' | 'article' | 'introduction' | 'footnote' | 'crossref' | 'heading';

/**
 * One study Bible on top of an installed translation. A translation can have
 * several: the Nelson study Bible and the MacArthur study Bible are both NKJV,
 * and their commentary is not interchangeable.
 */
export interface BibleEditionInfo {
  code: string;
  version: string;
  name: string;
  publisher: string;
  language: string;
  license_class: 'public_domain' | 'licensed' | string;
  rights_holder: string;
  /** False when we know the study Bible but its notes are not on this server. */
  installed: boolean;
  note_count: number;
  note_kinds: BibleStudyNoteKind[];
  /** How to install it, or why it is absent. */
  note: string;
}

export interface BibleOtherTranslation {
  version: string;
  version_name: string;
  edition: string;
  edition_name: string;
  note_count: number;
}

export interface BibleEditionsResponse {
  version: string;
  default: string;
  editions: BibleEditionInfo[];
  /** Translations other than this one that carry study notes. */
  other_translations: BibleOtherTranslation[];
}

export interface BibleStudyNotesResponse {
  version: string;
  /** The study Bible that was used, resolved even when the client sent none. */
  edition: string;
  edition_name: string;
  requested: string | null;
  reference: string;
  kinds: BibleStudyNoteKind[];
  /** What this installed translation carries, even if none of it is for this passage. */
  available_kinds: Partial<Record<BibleStudyNoteKind, number>>;
  /** Whether notes from other translations were included. */
  cross_version: boolean;
  /** Translations other than this one that carry notes, so the toggle can say what it would add. */
  other_translations: BibleOtherTranslation[];
  /** Every installed study Bible for this translation, so the reader can switch. */
  editions: BibleEditionInfo[];
  notes: BibleStudyNote[];
  count: number;
  /** Why an empty list is empty, rather than leaving the panel blank. */
  note?: string | null;
}

/** One request fills the dashboard widget and the Android home screen. */
export interface BibleDailyResponse {
  day: string;
  verse_of_day: BibleVerseOfDay | { error: string };
  devotional: BibleDevotionalResponse;
  sources: BibleDevotionalSourceInfo[];
  streaks?: {
    read_streak_current: number;
    read_streak_longest: number;
    open_streak_current: number;
    days_read: number;
    chapters_read: number;
    /** The one missed day this streak forgave has been spent. */
    grace_day_used?: boolean;
  };
  position?: BiblePosition | null;
  /** Plans in progress: today's reading and how far along. */
  plans?: Pick<BiblePlanEnrollment, 'plan_id' | 'name' | 'percent' | 'behind' | 'today' | 'finished'>[];
  /** Memory verses due for review now. */
  memory_due?: number;
}

// Reading aloud

export interface BibleVoicesResponse {
  voices: string[];
  count: number;
}

export interface BibleNarration {
  version: string;
  reference: string;
  /** The voice actually used, "default" when the engine picked one. */
  voice: string;
  verse_count: number;
  /** True when this passage was already narrated today or earlier. */
  cached: boolean;
  mime_type: string;
  length_bytes: number;
  /** Base64 WAV, played through a data: URL so no audio file is exposed. */
  audio_base64: string;
}

export interface BibleNarrationPlanChunk {
  index: number;
  characters: number;
  /** True when this piece is already spoken and will come back immediately. */
  cached: boolean;
  /** First verse spoken in this piece (0 is the passage heading). */
  verse_start: number;
  /** Last verse spoken in this piece. */
  verse_end: number;
}

/**
 * How a passage will be spoken: how many pieces, and which are already spoken.
 *
 * Asked before playback so the first piece can be played while the rest is
 * still being rendered. Nothing is synthesised to answer it.
 */
export interface BibleNarrationPlan {
  version: string;
  reference: string;
  voice: string;
  count: number;
  characters: number;
  cached_count: number;
  /** True when the whole passage is already spoken, so playback is instant. */
  all_cached: boolean;
  chunks: BibleNarrationPlanChunk[];
}

export interface BibleNarrationChunk {
  version: string;
  reference: string;
  voice: string;
  index: number;
  count: number;
  characters: number;
  cached: boolean;
  verse_start: number;
  verse_end: number;
  mime_type: string;
  length_bytes: number;
  /** Base64 audio for this piece only. */
  audio_base64: string;
}

// Bible imports (Admin > Bible)

export type BibleImportKind = 'json' | 'pdf' | 'epub';

export interface BibleImportProviderInfo {
  code: string;
  title: string;
  base_url: string;
  /** The setting that has to hold a value before this provider can be used. */
  requires: string;
  configured: boolean;
  /** Why it cannot be used, naming the setting to fix. Empty when configured. */
  reason: string;
  note: string;
  translations?: BibleRemoteTranslation[];
}

export interface BibleRemoteTranslation {
  id: string;
  name: string;
  language: string;
  license_class: string;
  rights_holder: string;
  note: string;
}

export interface BibleImportRun {
  source: string;
  kind: string;
  code: string;
  name: string;
  provider: string;
  provider_id: string;
  status: 'succeeded' | 'failed' | string;
  message: string;
  verse_count: number | null;
  book_count: number | null;
  note_count: number | null;
  log: string[];
  duration_ms: number | null;
  created_at: string;
}

export interface BibleImportsResponse {
  /** The translation a reader gets with no choice made. */
  default_version: string;
  /** The translation the manifest marks primary, even if it is not installed yet. */
  primary: string;
  versions: BibleVersionInfo[];
  editions: BibleEditionInfo[];
  providers: BibleImportProviderInfo[];
  kinds: BibleImportKind[];
  /** Where uploads and fetched translations are staged; empty when unset. */
  import_dir: string;
  /** Why nothing can be installed yet, when the directory is not configured. */
  import_dir_error: string;
  runs: BibleImportRun[];
  /** The Calibre shelf inside Nextcloud, once an operator has pointed at one. */
  library_root: string;
  /** The setting that holds the shelf; the same name whatever the shelf is called. */
  library_setting: string;
  /** Why the shelf cannot be listed, naming the setting to fix. */
  library_error: string;
}

export interface BibleLibraryEntry {
  /** The full path on the shelf, which is what an import is given. */
  path: string;
  name: string;
  is_dir: boolean;
  size: number;
  /** json, pdf or epub; empty for a folder or a format we cannot read. */
  kind: BibleImportKind | '';
  /** False for a folder and for a file in a format we cannot read. */
  installable: boolean;
  /** Why this cannot be installed yet, in words the operator can read. */
  note: string;
}

export interface BibleLibraryListing {
  /** The folder that was listed, which is empty at the shelf root. */
  path: string;
  root: string;
  /** One level up, or empty at the root so the breadcrumb can hide itself. */
  parent: string;
  entries: BibleLibraryEntry[];
  count: number;
  installable: number;
}

export type BibleBookKind = 'devotional' | 'study';

export interface BibleImportedBook {
  id: number;
  title: string;
  author: string;
  kind: BibleBookKind;
  source: 'nextcloud' | 'calibre' | 'upload' | string;
  source_path: string;
  chapter_count: number;
  /** How often a devotional advances: a reading a day or one a week. */
  cadence?: 'day' | 'week';
  created_at: string | null;
  /** Which import normaliser produced the sections; 0 is the original raw text. */
  format_version?: number;
  /** Whether the original file is still available, so the book can be reformatted. */
  reformattable?: boolean;
}

export interface BibleImportedBooksResponse {
  books: BibleImportedBook[];
  count: number;
  kinds: BibleBookKind[];
  sources?: { nextcloud: string; calibre: string };
}

export interface BibleBookListing {
  source: 'nextcloud' | 'calibre';
  root: string;
  setting: string;
  path: string;
  parent: string;
  entries: BibleLibraryEntry[];
  count: number;
  installable: number;
}

/** Where an old section went when a book was reformatted. */
export interface BibleBookAlias {
  old_ordinal: number;
  old_section_id: string;
  section_id: string;
  ordinal: number;
}

export interface BibleImportedBookDetail {
  book: BibleImportedBook;
  chapters: Array<{
    ordinal: number;
    /** A stable id from the section title; links and reading positions name it. */
    section_id?: string;
    label: string;
    characters: number;
    number?: number | null;
  }>;
  aliases?: BibleBookAlias[];
}

export type StudyBlockType = 'heading' | 'paragraph' | 'list' | 'quote' | 'question' | 'note' | 'table' | 'image';

/** A scripture reference found in a block's text, confirmed by the reference parser. */
export interface StudyBlockRef {
  start: number;
  end: number;
  ref: string;
}

/** One unit of an imported study section, with an id stable across re-imports. */
export interface StudyBlock {
  id: string;
  type: StudyBlockType;
  text: string;
  level?: number;
  items?: string[];
  ordered?: boolean;
  rows?: string[][];
  marker?: string;
  notes?: string[];
  src?: string;
  refs?: StudyBlockRef[];
}

export interface BibleBookChapter {
  book_id: number;
  ordinal: number;
  section_id?: string;
  label: string;
  text: string;
  questions: string[];
  /** Structured blocks; empty for a book imported before the normaliser. */
  blocks?: StudyBlock[];
}

/** Where a block starts and ends in a spoken piece's text. */
export interface StudyNarrationMark {
  block_id: string;
  start: number;
  end: number;
}

export interface StudyNarrationPlan {
  book_id: number;
  ordinal: number;
  section_id: string;
  voice: string;
  count: number;
  characters: number;
  cached_count: number;
  all_cached: boolean;
  chunks: Array<{ index: number; characters: number; cached: boolean; blocks: StudyNarrationMark[] }>;
}

export interface StudyNarrationChunk {
  book_id: number;
  ordinal: number;
  section_id: string;
  voice: string;
  index: number;
  count: number;
  characters: number;
  cached: boolean;
  blocks: StudyNarrationMark[];
  mime_type: string;
  length_bytes: number;
  audio_base64: string;
}

export interface StudyReformatPreview {
  book_id: number;
  token: string;
  fingerprint: string;
  /** Share of the old wording (4-word runs) still present; running heads lower it a little. */
  retained: number;
  before: {
    format_version: number;
    sections: number;
    characters: number;
    labels: string[];
    sample: { label: string; text: string } | null;
  };
  after: {
    format_version: number;
    sections: number;
    characters: number;
    labels: string[];
    sample: { label: string; section_id: string; blocks: StudyBlock[] } | null;
    report: Record<string, unknown>;
  };
  mapping: Array<{
    old_ordinal: number;
    old_section_id: string;
    old_label: string;
    ordinal: number;
    section_id: string;
    label: string;
    matched_by: 'text' | 'position';
  }>;
  assist: { status: string; reason?: string; changed?: number } | null;
}

export interface BibleDevotionalWork {
  id: number;
  title: string;
  author: string;
  kind: BibleBookKind;
  chapter_count: number;
  cadence?: 'day' | 'week';
}

export interface BibleStudySessionTurn {
  id: number;
  question: string;
  answer: string;
  references: string;
  created_at: string | null;
}

export interface BibleStudySession {
  id: number;
  username: string;
  title: string;
  reference: string;
  version: string;
  edition: string;
  created_at: string | null;
  updated_at: string | null;
  turns?: BibleStudySessionTurn[];
}

export interface BibleStudyMemoryResult {
  session_id: number;
  title: string;
  reference: string;
  version: string;
  question: string;
  answer: string;
  references: string[];
  created_at: string | null;
}

export interface BibleStudyMemoryResponse {
  results: BibleStudyMemoryResult[];
  count: number;
}

/** What installing a translation online would cost, asked before spending anything. */
export interface BibleProviderEstimate {
  translation_id: string;
  name: string;
  books: number;
  /** Every chapter this translation has. */
  chapters: number;
  /** Of those, how many are already on disk and will not be requested again. */
  cached: number;
  /** Of those, how many would still be requested from the provider. */
  remaining: number;
  calls: number;
  cache_directory: string;
  /** The configured ceiling on new requests for one run; null when there is none. */
  budget: number | null;
  /** Whether this install fits inside the budget. */
  within_budget: boolean;
  /** False when no cache directory could be used, so every run refetches. */
  cache_enabled: boolean;
  /** Why caching is off, when it is. */
  cache_warning?: string;
}

/** One account change from the audit trail. Never carries a credential value. */
export interface AccountAuditEvent {
  id: number;
  at: string;
  actor: string;
  actor_kind: 'user' | 'internal' | 'anonymous' | string;
  action: string;
  target?: string | null;
  changes: Array<{ field: string; change: string; secret?: boolean; to?: unknown }>;
  source?: string | null;
  client?: string | null;
  user_agent?: string | null;
  note?: string | null;
}

/** One stored piece of a chat message, in OpenCode's message-part shapes. */
export type WorkspaceChatPart =
  | { type: 'text'; text: string; step?: number | string }
  | { type: 'reasoning'; text: string; step?: number | string }
  | { type: 'tool'; id: string; name: string; input: Record<string, unknown>; output?: string; status: 'running' | 'done' | 'error' | 'aborted'; mission_id?: number }
  | { type: 'mission'; mission_id: number; status?: string }
  | { type: 'error'; text: string };

export interface AlpacaModelOption {
  id: string;
  loaded?: boolean;
  context?: number | null;
  size_gb?: number | null;
}

export interface WorkspaceCuratorJob {
  id: string;
  state: string;
  kind?: string | null;
  model?: string | null;
  worktree?: string | null;
  updated_at?: string | null;
  summary?: string | null;
}

export interface WorkspaceServiceCard {
  id: string;
  name: string;
  category: string;
  status: string;
  description: string;
  default_mode: WorkspaceAskMode;
  prompt?: string;
  action?: 'open_tools' | 'pull_notes' | 'open_studio';
  route?: string;
}

export interface WorkspaceIntegrationsSnapshot {
  workspace_id: string;
  alpaca: {
    status: string;
    proxy_url: string;
    loaded_models: string[];
    models: AlpacaModelOption[];
    gpu?: {
      name?: string;
      vram_used_mb?: number;
      vram_total_mb?: number;
    } | null;
  };
  curator: {
    status: string;
    configured: boolean;
    privacy: 'private' | 'dev' | string;
    enabled_for_workspace: boolean;
    auth_broker_ready: boolean;
    worktree?: string | null;
    jobs: WorkspaceCuratorJob[];
    workspace_jobs: WorkspaceCuratorJob[];
  };
  services: WorkspaceServiceCard[];
}

export interface WorkspaceChatMessage {
  id?: number;
  role: 'user' | 'assistant';
  parts: WorkspaceChatPart[];
  meta?: {
    mode?: string;
    requested_mode?: string;
    resolved_mode?: ResolvedWorkspaceAskMode;
    reason?: string;
    model?: string;
    context_chars?: number;
    status?: 'done' | 'error' | 'aborted';
    mission_id?: number;
  };
  created_at?: string;
}

export interface WorkspaceChatSummary {
  id: string;
  workspace_id: string;
  title: string;
  created_at: string;
  updated_at: string;
  message_count?: number;
}

export interface WorkspaceChat extends WorkspaceChatSummary {
  messages: WorkspaceChatMessage[];
  /** The turn being answered right now; it goes on while no page is open. */
  running?: { seconds: number; waiting: WorkspaceTurnWaiting | null } | null;
}

/** Why a turn has not begun: the local AI does one thing at a time. */
export interface WorkspaceTurnWaiting {
  reason: 'picture' | 'song' | 'loading' | 'line' | string | null;
  seconds: number;
}

/** What a streamed chat turn reports, one NDJSON line each. */
export type WorkspaceChatEvent =
  | { type: 'start'; requested_mode: WorkspaceAskMode; resolved_mode: ResolvedWorkspaceAskMode; reason: string }
  | { type: 'model'; model: string; context_chars: number }
  | { type: 'step'; n: number | 'final' }
  | ({ type: 'waiting' } & WorkspaceTurnWaiting)
  | { type: 'thinking'; text: string; step: number | string }
  | { type: 'text'; text: string; step: number | string }
  | { type: 'tool_call'; id: string; name: string; input: Record<string, unknown>; preamble?: string }
  | { type: 'tool_result'; id: string; output: string }
  | { type: 'mission'; mission_id: number }
  | { type: 'done'; message: WorkspaceChatMessage | null }
  | { type: 'error'; text: string; message?: WorkspaceChatMessage | null };

/** One fast as the health service reports it (adults only). */
export interface HealthFast {
  id: number;
  started_at: string;
  ended_at: string | null;
  target_hours: number | null;
  elapsed_minutes: number;
  target_minutes: number | null;
  percent: number | null;
  remaining_minutes: number | null;
  reached: boolean;
  /** Present on fasts started since kinds were added. */
  elapsed_seconds?: number;
  remaining_seconds?: number | null;
  kind?: string | null;
  kind_name?: string | null;
  /** The planned end (an instant); a season of days ends days later. */
  ends_at?: string | null;
  days?: number | null;
  /** Day of a season (1-based). */
  day?: number | null;
  intention?: string | null;
  notify_shared?: boolean;
  prayer_reminders?: boolean;
}

/** One cited source: a Father, a council, or Scripture, with a short paraphrase. */
export interface FastSource {
  cite: string;
  note: string;
}

/** A kind of fast the early church kept (health fasting_traditions.KINDS). */
export interface FastKind {
  key: string;
  name: string;
  era: string;
  summary: string;
  rule: string;
  pattern: { type: 'hours'; hours: number } | { type: 'until'; clock: string } | { type: 'days'; days: number; daily: string };
  sources: FastSource[];
  scripture: string[];
  caution?: string;
}

export interface FastingTraditions {
  kinds: FastKind[];
  why: string[];
  heart: string[];
  psalms: string[];
  fathers: FastSource[];
  prayer_hours: { clock: string; name: string; reason: string; scripture: string }[];
  helps: string[];
  /** The fasting verse for today. */
  today: string;
}

/** One book in the family's Calibre library (gateway /api/library). */
export interface LibraryBook {
  id: number;
  title: string;
  authors: string[];
  tags: string[];
  series: string | null;
  series_index: number | null;
  formats: string[];
  /** Has a format Jarvis can read (EPUB, AZW3, MOBI, FB2). */
  readable: boolean;
  path: string;
}

/** What Jarvis found about a book before it is added (nothing is saved yet). */
export interface BookInspection {
  title: string;
  authors: string[];
  comments: string;
  publisher: string;
  published: string;
  isbn: string;
  language: string;
  series: string;
  subjects: string[];
  /** A catalogue's cover, used when the file has none. */
  cover_url: string;
  /** The file's own cover, ready to show. */
  cover_preview: string;
  tags: { name: string; why: string; existing: boolean }[];
  /** Where each field came from: "the file", "Google Books", "Open Library", "the file name". */
  sources: Record<string, string>;
  /** Which catalogues were asked, skipped and why, or answered with an error. */
  catalogues?: BookCatalogueReport;
}

export interface LibraryAuditGroup {
  why: string;
  keep: LibraryBook;
  others: LibraryBook[];
}

export interface LibraryAuditList {
  count: number;
  books: LibraryBook[];
  why: string;
}

export interface LibraryAudit {
  books: number;
  copies: LibraryAuditGroup[];
  editions: LibraryAuditGroup[];
  no_file: LibraryAuditList;
  unreadable: LibraryAuditList;
  untagged: LibraryAuditList;
  counts: { copies: number; editions: number };
}

/** The family's resources on one topic (gateway /api/resources). */
export interface TopicResources {
  topic: string;
  books: { title: string | null; author: string | null; calibre_id?: number | null; tags?: string | null }[];
  documents: { name: string; path: string; collection: string }[];
  passages: { text: string; title: string | null; author: string | null; chapter: string | null }[];
}

export interface HealthFastingState {
  allowed: boolean;
  active: HealthFast | null;
  recent: HealthFast[];
  presets: number[];
}

/** A Monday-to-Sunday week of active minutes (gateway /api/health/active-minutes). */
export interface HealthActiveMinutes {
  week_start: string;
  week_end: string;
  target_minutes: number | null;
  total_minutes: number | null;
  percent: number | null;
  days: Array<{ day: string; minutes: number | null; sources: string[] }>;
  sources: Array<'device' | 'heart_rate' | 'workouts' | 'steps'>;
  estimate: boolean;
  notes: string[];
  unavailable: string[];
}

/** A nutrition label read from a photo (services/common/nutrition_label.py): a draft only. */
export interface FoodLabelDraft {
  /** The raw OCR transcription, shown beside the draft. */
  text: string;
  draft: {
    calories: number | null;
    protein_g: number | null;
    carbs_g: number | null;
    fat_g: number | null;
    fiber_g: number | null;
    sugar_g: number | null;
    sodium_mg: number | null;
    serving_label: string | null;
    serving_grams: number | null;
  };
  found: string[];
  /** Of calories, protein, carbs and fat, the ones not printed (left empty, never guessed). */
  missing: string[];
  /** The label gives values per 100 g and no serving size. */
  per_100g: boolean;
}

/** One shelf recipe's staple overlap (services/execution/handlers/recipe_import.py). */
/** One recipe on the family cookbook's shelf, with what browsing filters and sorts on. */
export interface CookbookRecipe {
  title: string;
  path: string;
  modified?: string;
  tags: string[];
  /** breakfast | main | soup | salad | side | bread | dessert | snack | drink */
  meal: string;
  /** chicken | beef | pork | turkey | seafood | lamb | vegetarian */
  proteins: string[];
  total_minutes: number | null;
  servings: number | null;
  /** Stated calories per serving. */
  calories: number | null;
  ingredients: number;
  level: number | null;
  owner: string;
  owner_label: string;
  can_change: boolean;
  source: string;
  /** The photo kept beside the note (or its web address before it is pulled). */
  image: string | null;
  staples: string[];
  /** The family's average stars, and how many people rated it. */
  rating: number | null;
  ratings: number;
  my_rating: number | null;
  made: number;
  made_by_me: number;
  last_made: string | null;
}

export interface RecipeStat {
  recipe: string;
  rating: number | null;
  ratings: number;
  mine: number | null;
  made: number;
  made_by_me: number;
  last_made: string | null;
}

/** A change someone suggested to a cookbook recipe, waiting for its owner or an admin. */
export interface CookbookSuggestion {
  id: string;
  /** The suggestion's own note (what approve/reject/withdraw name). */
  path: string;
  /** The recipe it changes. */
  recipe: string;
  recipe_title: string;
  by: string;
  at: string;
  message: string;
  /** The proposed recipe text. */
  content: string;
  /** The recipe as it stands, or null when it has since been deleted. */
  current: string | null;
  owner: string;
  owner_label: string;
  mine: boolean;
  can_review: boolean;
}

/** A weekly meal suggestion from the cookbook with nutrition targets. */
export interface WeekSuggestion {
  title: string;
  /** The recipe note path (e.g. "Recipes/Chicken Chili.md"). */
  path: string;
  calories: number;
  /** Per-serving protein in grams; null when not stated in the recipe. */
  protein_g: number | null;
  /** Per-serving carbs in grams; null when not stated in the recipe. */
  carbs_g: number | null;
  /** Per-serving fat in grams; null when not stated in the recipe. */
  fat_g: number | null;
  /** Human-readable meal type categorisation. */
  meal_type: string;
  /** The recipe's cover image link (attachment or web URL), if it has one. */
  image?: string | null;
}

/**
 * The weekly suggestions call's answer: the dinners, plus why the list is empty
 * (no recipe states nutrition, or every one with nutrition is already planned).
 */
export interface WeekSuggestionsResult {
  suggestions: WeekSuggestion[];
  /** True when every recipe with nutrition data is already on this week's plan. */
  all_planned: boolean;
}

export interface RecipeStapleRank {
  title: string;
  path: string;
  /** How many household staples the recipe's body mentions. */
  score: number;
  /** The staple labels it mentions, in the household list's own order. */
  staples: string[];
}

/** A recipe read from a photo or handwriting (services/common/recipe_ocr.py): a draft only. */
export interface RecipePhotoDraft {
  /** The raw OCR transcription, shown beside the draft. */
  raw_text: string;
  /** The structured reading the model returned; empty fields stay empty. */
  recipe: {
    title: string;
    description: string;
    ingredients: string[];
    instructions: string[];
    prep_minutes: number | null;
    cook_minutes: number | null;
    total_minutes: number | null;
    yield: string;
    image: string | null;
    notes: string;
  };
  /** Words the model was unsure about, for a person to check before saving. */
  uncertain: string[];
  /**
   * Readings offered for each uncertain word (the model's own when it gave
   * any, otherwise an offline near-miss guess), best first. Offered to the
   * cook to accept or ignore - never applied on their own.
   */
  suggestions: Record<string, string[]>;
  /** Of title, ingredients and steps, the parts the photo did not yield. */
  missing: string[];
}

/** One ingredient's place in a USDA-seed recipe estimate (services/health/recipe_estimate.py). */
export interface RecipeEstimateIngredient {
  /** The ingredient line as written in the note. */
  text: string;
  status: 'matched' | 'unknown';
  /** The seed food it matched (matched only). */
  food?: string;
  code?: string;
  /** The household weight the seed gave (matched only). */
  grams?: number;
  nutrients?: {
    calories: number | null;
    protein_g: number | null;
    carbs_g: number | null;
    fat_g: number | null;
    fiber_g: number | null;
    sugar_g: number | null;
    sodium_mg: number | null;
  };
  /** Why it could not be weighed (unknown only). */
  reason?: string;
}

/** An estimate of a recipe's nutrition from the USDA seed; never the recipe's own numbers. */
export interface RecipeEstimate {
  /** Always true: this is an estimate, and the caller labels it as one. */
  estimate: boolean;
  source: string;
  seed: { present: boolean };
  ingredients: RecipeEstimateIngredient[];
  matched: number;
  unknown: number;
  /** Sums over the matched ingredients only; null when nothing matched. */
  totals: {
    calories: number | null;
    protein_g: number | null;
    carbs_g: number | null;
    fat_g: number | null;
    fiber_g: number | null;
    sugar_g: number | null;
    sodium_mg: number | null;
  } | null;
  /** Every matched ingredient reported calories/protein/carbs/fat. */
  complete: boolean;
}

/** A cheer for a family member's day (services/health/cheers.py): a fixed kind, never free text. */
export interface HealthCheer {
  id: number;
  from_user: string;
  to_user: string;
  day: string;
  kind: string;
  emoji: string;
  label: string;
  created_at: string;
}

export interface HealthCheersDay {
  day: string;
  kinds: Array<{ kind: string; emoji: string; label: string }>;
  /** Who the caller may cheer: people sharing health with them, and challenge co-members. */
  can_cheer: string[];
  received: HealthCheer[];
  sent: HealthCheer[];
}

/** One of this week's own gentle goals (services/health/goals.py). */
export interface HealthGoal {
  id: number;
  kind: HealthChallengeKind;
  title: string;
  unit: string;
  detail: string;
  target_days: number;
  count: number;
  days: string[];
  reached: boolean;
  guideline_goal: boolean;
}

export interface HealthGoalsWeek {
  week_start: string;
  week_end: string;
  goals: HealthGoal[];
  max_goals: number;
  kinds: Array<{ kind: HealthChallengeKind; title: string; unit: string; detail: string; taken: boolean }>;
  suggestion: { kind: HealthChallengeKind; target_days: number; title: string; unit: string; reason: string } | null;
}

/** Forgiving streaks (services/health/streaks.py): one rest day a week. */
export interface HealthStreaks {
  day: string;
  rule: string;
  habits: Array<{
    key: 'logging' | 'checkin' | 'water_goal' | 'sleep_logged';
    title: string;
    detail: string;
    current: number;
    best: number;
    rest_days: number;
    today_done: boolean;
    /** What is missing before this streak can start (e.g. a water goal). */
    needs?: string;
  }>;
}

/** One place someone stayed during a day (geo day_history). */
export interface DayStop {
  lat: number;
  lon: number;
  since: number;
  until: number;
  fixes: number;
  /** A saved place's name, else a street address; null when it could not be named. */
  place?: string | null;
  zone?: string;
}

export type DayTimelineEntry =
  | ({ kind: 'stop'; at: number } & DayStop)
  | ({ kind: 'trip'; at: number } & Pick<Trip, 'id' | 'start_time' | 'end_time' | 'distance_miles' | 'duration_seconds' | 'start_location' | 'end_location' | 'activity_type'> & { top_speed_mph?: number });

/** One person's day on the map: their path, where they stayed, and their trips. */
export interface PersonDay {
  user: string;
  day: string;
  points: Array<{ t: number; lat: number; lon: number; spd?: number }>;
  stops: DayStop[];
  timeline: DayTimelineEntry[];
}

/** Driving events counted for a trip or a stretch of days (geo driving.py). */
export interface DrivingEventCounts {
  hard_brake: number;
  rapid_accel: number;
  high_speed: number;
  phone_use: number;
  phone_use_min: number;
}

/** The driver report: drives over the last days and the phone's driving events. */
export interface DriverReport {
  user: string;
  days: number;
  trips: number;
  miles: number;
  drive_minutes: number;
  top_speed_mph: number;
  events: DrivingEventCounts;
  per_trip: Array<{
    id: string;
    start_time: number;
    end_time: number;
    distance_miles?: number;
    top_speed_mph?: number;
    start_location?: TripLocation | null;
    end_location?: TripLocation | null;
    events: DrivingEventCounts;
  }>;
}

/** A household screen that can show a party game's live TV stage. */
export interface ArcadeScreen {
  id: string;
  name: string;
  platform: string;
  state: string;
  /** "web": the live page runs on the TV; "video": a live video of it (e.g. Roku). */
  display: 'web' | 'video' | 'none';
  methods: string[];
  method_labels: string[];
  /** LG only: the TV itself said that our games app is installed. */
  games_app?: boolean;
  source?: string;
}

export interface ArcadeCastResult {
  success: boolean;
  screen?: ArcadeScreen;
  method?: string;
  method_label?: string;
  display?: 'web' | 'video';
  verified?: boolean;
  detail?: string;
  url?: string;
  error?: string;
  attempts?: Array<{ method: string; ok: boolean; detail?: string }>;
}

/** A live party-game room, as an admin sees it. */
export interface PartyRoomSummary {
  code: string;
  host_name: string;
  phase: 'lobby' | 'writing' | 'voting' | 'reveal' | 'finished' | string;
  round: number;
  total_rounds: number;
  player_count: number;
  players: string[];
  stage_connected?: boolean;
}

/* ========================= Garden types ========================= */

export interface GardenPlant {
  id: string;
  category: string;
  /** Live soil moisture from a bound Home Hub sensor (null when unbound). */
  live_moisture_pct?: number | null;
  species_ref: string;
  location_id: string | null;
  nickname: string | null;
  quantity: number;
  area_sqft_used: number | null;
  pot_size_in: number | null;
  pot_material: string | null;
  has_drainage: boolean;
  soil_mix: string | null;
  window_direction: string | null;
  distance_from_window: number | null;
  planted_date: string | null;
  last_repotted_date: string | null;
  planting_method: string | null;
  expected_harvest_start: string | null;
  expected_harvest_end: string | null;
  status: string;
  assigned_to: string | null;
  skylight_sync_enabled: boolean;
  skylight_chore_id?: string | null;
  /** The household member (Identity username) the Skylight chore is for. */
  skylight_assignee?: string | null;
  /** The soonest active care rule's due date, so a card can say when care is next. */
  next_due_at?: string | null;
  notes: string | null;
  calibration_factor: number;
  last_harvested_at: string | null;
  regrowth_cooldown_days: number | null;
  created_at: string;
  updated_at: string;
  species: GardenSpecies | null;
}

export interface GardenSpecies {
  key: string;
  category: string;
  common_name: string;
  scientific_name: string | null;
  family: string | null;
  light_level: string | null;
  watering_method: string | null;
  dryness_cue: string | null;
  water_quality: string | null;
  humidity_band: string | null;
  misting_rule: string | null;
  soil_mix: string | null;
  temp_min_f: number | null;
  temp_max_f: number | null;
  cold_draft_sensitive: number | null;
  toxicity_level: string | null;
  toxicity_notes: string | null;
  common_pests: string | null;
  symptoms: string | null;
  grooming_propagation: string | null;
  fertilizing: string | null;
  repot_interval_months: number | null;
  description: string | null;
  preservation_methods: string | null;
  usda_acidity_class: string | null;
  watering_interval_days: number | null;
  winter_multiplier: number | null;
  frost_tolerance: string | null;
  usda_zone_min: number | null;
  usda_zone_max: number | null;
  days_to_maturity: number | null;
  tall_trellis: number | null;
  culinary_aliases: string | null;
  pinching_bolting_notes: string | null;
  regrowth_cadence: string | null;
  herb_preservation_tips: string | null;
  [key: string]: unknown;
}

export interface GardenLocation {
  id: string;
  name: string;
  kind: string;
  /** `homehub` for an indoor room (Home Hub's areas are the only room list), `garden` for a bed. */
  source?: 'garden' | 'homehub';
  area_id: string | null;
  width_ft: number | null;
  length_ft: number | null;
  area_sqft: number | null;
  sun_exposure: string | null;
  covered: boolean;
  map_x: number | null;
  map_y: number | null;
  rotation_deg: number | null;
  light_notes: string | null;
  draft_notes: string | null;
  assigned_to: string | null;
  skylight_sync_enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface GardenStreaks {
  user_id: string;
  current_streak: number;
  longest_streak: number;
  total_logs: number;
}

export interface GardenAssignBody {
  assigned_to?: string | null;
  skylight_sync_enabled?: boolean | null;
  skylight_chore_id?: string | null;
  skylight_assignee?: string | null;
}

/** One person a plant's Skylight chore may go to, and their chore-chart name. */
export interface GardenSkylightAssignee {
  username: string;
  display_name: string;
  family_role: string | null;
  skylight_name: string | null;
  is_self: boolean;
}

export interface GardenSkylightOptions {
  can_assign_skylight: boolean;
  skylight_configured: boolean;
  eligible_assignees: GardenSkylightAssignee[];
  current_chore_id: string | null;
  current_assignee: string | null;
  skylight_sync_enabled: boolean;
}

/* ---------- Seed Starts / Seedlings (Phase 9) ---------- */

export interface GardenSeedStart {
  id: string;
  seed_packet_id: string | null;
  plant_id: string | null;
  location_id: string | null;
  sowed_date: string;
  method: string;
  seeds_sown: number;
  seeds_from_packet: number;
  medium: string | null;
  heat_mat: boolean;
  grow_light: boolean;
  humidity_dome: boolean;
  expected_germ_start: string | null;
  expected_germ_end: string | null;
  first_sprout_date: string | null;
  sprouted_count: number;
  potted_up_date: string | null;
  harden_off_start: string | null;
  transplanted_date: string | null;
  stage: string;
  notes: string | null;
  created_at: string;
  updated_at: string;
  // Computed fields
  germination_rate_pct: number | null;
  actual_germ_days: number | null;
  expected_germ_days_min: number | null;
  expected_germ_days_max: number | null;
  // Display fields (point 10)
  batch_title: string | null;
  cultivar_name: string | null;
  plant_name: string | null;
  packet_category: string | null;
  packet_species_ref?: string | null;
  location_name: string | null;
}

export interface GardenSeedStartList {
  seed_starts: GardenSeedStart[];
  count: number;
}

export interface GardenSeedAdvisorSummary {
  household_zone: string | null;
  last_spring_frost_mmdd: string | null;
  first_fall_frost_mmdd: string | null;
  sow_now: GardenSowNowSuggestion[];
  sow_next: GardenSowNextSuggestion[];
  new_cultivar_recommendations: GardenNewCultivarRecommendation[];
  active_starts_by_stage: Record<string, number>;
  total_active_starts: number;
  zone_configured: boolean;
  frost_dates_configured: boolean;
}

export interface GardenSowNowSuggestion {
  seed_packet_id: string;
  cultivar_name: string;
  species_ref: string;
  common_name: string | null;
  category: string | null;
  recommended_method: string;
  sow_window_start_mmdd: string | null;
  sow_window_end_mmdd: string | null;
  zone_fit: string;
  zone_fit_label: string;
  zone_fit_reasons: string[];
  days_to_maturity: number | null;
  packet_seeds_remaining: number;
  viability_estimate_pct: number | null;
  viability_status: string | null;
  urgency: string;
}

export interface GardenSowNextSuggestion {
  seed_packet_id: string;
  cultivar_name: string;
  species_ref: string;
  common_name: string | null;
  category: string | null;
  recommended_method: string;
  sow_window_start_mmdd: string | null;
  sow_window_end_mmdd: string | null;
  days_until_window: number;
  zone_fit: string;
  zone_fit_label: string;
  zone_fit_reasons: string[];
  days_to_maturity: number | null;
  packet_seeds_remaining: number;
  urgency: string;
}

export interface GardenNewCultivarRecommendation {
  species_ref: string;
  common_name: string | null;
  scientific_name: string | null;
  category: string | null;
  zone_fit: string;
  zone_fit_label: string;
  reasons: string[];
  score: number;
  days_to_maturity: number | null;
  usda_zone_min: number | null;
  usda_zone_max: number | null;
  flavor_profile: string[] | null;
  culinary_uses: string[] | null;
}

export interface GardenNoticeTest {
  ok: boolean;
  digest: {
    member: string;
    due_count: number;
    overdue_count: number;
    rooms: Record<string, { count: number; tasks: GardenTodayTask[] }>;
  } | null;
}

export interface GardenProfile {
  user_id: string;
  /** The override when set, else Identity's household roster; null when Identity is unavailable. */
  family_size: number | null;
  family_size_override?: number | null;
  family_size_source?: 'override' | 'identity' | 'unavailable';
  family_size_detail?: string;
  altitude_ft?: number | null;
  hardiness_zone: string | null;
  zone_source: string;
  last_spring_frost_mmdd: string | null;
  first_fall_frost_mmdd: string | null;
  units: string;
  preservation_prefs: string | null;
  daily_digest_time: string | null;
  yard_canvas_json: string | null;
  equipment_owned?: string[];
  created_at: string;
  updated_at: string;
}

export interface GardenTodayTask {
  plant_id: string;
  nickname: string | null;
  common_name: string;
  scientific_name: string | null;
  category: string;
  location_name: string | null;
  location_id: string | null;
  assigned_to: string | null;
  action: string;
  next_due_at: string | null;
  overdue: boolean;
  care_cue: string;
  watering_method: string | null;
  dryness_cue: string | null;
  water_quality: string | null;
  toxicity_level: string | null;
  toxicity_notes: string | null;
  has_drainage: boolean;
  placement_warning: { warning: string; severity: string } | null;
  calibration_factor: number;
}

export interface GardenTodaySummary {
  date: string;
  due_count: number;
  overdue_count: number;
  by_room: Record<string, GardenTodayTask[]>;
  all: GardenTodayTask[];
  weather?: GardenWeatherSummary | null;
  ready_to_harvest?: HarvestReadyItem[];
}

export interface GardenCareLog {
  id: string;
  action: string;
  performed_by: string | null;
  source: string;
  notes: string | null;
  created_at: string;
}

export interface GardenCareRule {
  id: string;
  action: string;
  interval_days: number | null;
  winter_multiplier: number | null;
  calibration_factor: number;
  rain_skip_enabled: boolean;
  next_due_at: string | null;
  snoozed_until: string | null;
  paused: boolean;
}

/* ---------- Weather-Smart Care (Phase 3) ---------- */

export interface GardenFrostAlert {
  plant_ids: string[];
  names: string[];
  min_temp_f: number;
  safe_names: string[];
  advice: string;
}

export interface GardenHeatAdvisory {
  high_f: number;
  heat_factor: number;
  advice: string;
}

export interface GardenWindAdvisory {
  gusts_mph: number;
  names: string[];
  advice: string;
}

export interface GardenWeatherSummary {
  summary: string | null;
  rain_skipped: Array<{ plant_id: string; nickname: string; rain_in: number; next_due_at: string }>;
  frost_alerts: GardenFrostAlert[];
  heat_advisory: GardenHeatAdvisory | null;
  wind_advisory: GardenWindAdvisory | null;
}

export interface GardenSpeciesLookupRequest {
  name: string;
  category?: string | null;
}

export interface GardenSpeciesLookupResponse {
  draft: boolean;
  source: string;
  species: GardenSpecies & { custom?: boolean; source?: string };
  warnings: string[];
}

export interface GardenCustomSpeciesIn {
  key?: string | null;
  category?: string | null;
  common_name: string;
  scientific_name?: string | null;
  family?: string | null;
  description?: string | null;
  watering_interval_days?: number | null;
  winter_multiplier?: number | null;
  watering_method?: string | null;
  dryness_cue?: string | null;
  water_quality?: string | null;
  light_level?: string | null;
  temp_min_f?: number | null;
  temp_max_f?: number | null;
  cold_draft_sensitive?: boolean | null;
  humidity_band?: string | null;
  misting_rule?: string | null;
  soil_mix?: string | null;
  fertilizing?: string | null;
  repot_interval_months?: number | null;
  grooming_propagation?: string | null;
  common_pests?: string | null;
  symptoms?: string | null;
  frost_tolerance?: string | null;
  usda_zone_min?: number | null;
  usda_zone_max?: number | null;
  days_to_maturity?: number | null;
  tall_trellis?: number | null;
  toxicity_level?: string | null;
  toxicity_notes?: string | null;
  preservation_methods?: string | null;
  usda_acidity_class?: string | null;
  source?: string | null;
}

/* ---------- Harvest Log (Phase 4) ---------- */

export interface HarvestLogIn {
  plant_id: string;
  harvested_at?: string | null;
  harvested_by?: string | null;
  quantity?: number;
  unit?: string;
  disposition?: string;
  notes?: string | null;
}

export interface HarvestLogOut {
  id: string;
  plant_id: string;
  harvested_at: string;
  harvested_by: string | null;
  quantity: number;
  unit: string;
  disposition: string;
  notes: string | null;
  created_at: string;
}

export interface HarvestReadyItem {
  plant_id: string;
  nickname: string | null;
  common_name: string;
  category: string;
  species_ref: string;
  culinary_aliases: string[];
  in_cooldown: boolean;
  cooldown_until: string | null;
  pinching_bolting_notes: string | null;
  herb_preservation_tips: string | null;
}

export interface HarvestReadyResponse {
  count: number;
  ready: HarvestReadyItem[];
}

/* ---------- Recipe Matches (Phase 4) ---------- */

export interface RecipeMatch {
  path: string;
  title: string;
  matched_ingredients: string[];
  match_count: number;
  tags: string[];
  servings: number | null;
}

/** One placement from the bed auto-arranger (col -1 means it did not fit). */
export interface GardenPlacement {
  col: number;
  row: number;
  species_ref?: string | null;
}

/** One companion, antagonist, rotation or shading alert for a plan. */
export interface GardenPlanCheck {
  bed_id?: string;
  cell_id?: string;
  kind?: string;
  message?: string;
}

export interface RecipeMatchesResponse {
  ready_ingredients: HarvestReadyItem[];
  matches: RecipeMatch[];
}

export interface RecipeDraftRequest {
  ingredients?: string[];
  focus_crop?: string;
  servings?: number;
}

export interface RecipeDraftResponse {
  status: string;
  draft: boolean;
  servings: number;
  ingredients: string[];
  focus_crop: string;
  markdown: string;
  note: string;
}

/* ---------- Garden Planner (Phase 5) ---------- */

export interface PantryGoalIn {
  item: string;
  crop_refs_json?: string | null;
  target_qty?: number;
  unit?: string;
  method?: string;
  season_year?: number | null;
  notes?: string | null;
}

export interface PantryGoalOut {
  id: string;
  item: string;
  crop_refs_json: string | null;
  target_qty: number;
  unit: string;
  method: string;
  season_year: number;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface GardenPlanIn {
  name: string;
  season: string;
  year?: number | null;
  family_size?: number | null;
  mode?: string | null;
  status?: string | null;
}

export interface GardenPlanOut {
  id: string;
  name: string;
  season: string;
  year: number;
  family_size: number;
  mode: string;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface PlanCellIn {
  plan_id: string;
  location_id: string;
  col?: number;
  row?: number;
  species_ref?: string | null;
  plant_id?: string | null;
  crop_family?: string | null;
  quantity?: number | null;
  notes?: string | null;
}

export interface PlanCellOut {
  id: string;
  plan_id: string;
  location_id: string;
  col: number;
  row: number;
  species_ref: string | null;
  plant_id: string | null;
  crop_family: string | null;
  quantity: number;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface ZoneDetectResponse {
  zone: string;
  zone_source: string;
  last_spring_frost_mmdd: string | null;
  first_fall_frost_mmdd: string | null;
  season_length_days: number | null;
  message?: string | null;
}

export interface PantryGoalCalcResponse {
  item: string;
  method: string;
  unit: string;
  target_qty: number;
  total_raw_lbs_needed: number;
  total_plant_count: number;
  total_sqft: number;
  crops: unknown[];
}

export interface PlannerSizingResponse {
  mode: string;
  family_size: number;
  crops: unknown[];
  total_sqft: number;
  total_plants: number;
}

export interface PlanTimelineResponse {
  plan_id: string;
  plan_name: string;
  season: string;
  year: number;
  spring_frost_mmdd: string | null;
  first_fall_frost_mmdd: string | null;
  timeline: unknown[];
}
/* ---------- end Garden Planner (Phase 5) ---------- */

/* ---------- Harvest forecast, preservation & Put-Up Pantry (Phase 6) ---------- */

export interface HarvestForecastItem {
  plant_id: string;
  nickname: string | null;
  common_name: string;
  category: string;
  species_ref: string;
  planted_date: string | null;
  estimated_ready_date: string;
  harvest_window_end: string;
  days_until_ready: number;
  ready_now: boolean;
  gdd_adjusted: boolean;
  gdd_base_f: number;
  gdd_daily_rate: number;
  gdd_shift_days: number;
  days_to_maturity: number | null;
  harvest_window_days: number | null;
  culinary_aliases: string[];
  preservation_methods: string[];
  usda_acidity_class: 'high_acid' | 'low_acid' | null;
  blanching_minutes: number | null;
  location_id: string | null;
  assigned_to: string | null;
}

export interface HarvestForecastResponse {
  generated_on: string;
  window_days: number;
  weather_used: boolean;
  gdd_adjusted_count: number;
  count: number;
  items: HarvestForecastItem[];
}

export interface PreservationSafety {
  level: 'pressure_canner_required' | 'water_bath_safe' | 'verify' | string;
  title: string;
  message: string;
  source: string;
}

export interface PreservationMethodAdvice {
  method: string;
  recorded_as: string;
  label: string;
  storage: string | null;
  use_by_months: number | null;
  blanching_minutes: number | null;
  requires_acidification: boolean;
  supplies: string[];
  /** True when the household owns equipment that supports this method. */
  fits_equipment?: boolean;
}

export interface PreservationCrop {
  species_ref: string;
  common_name: string;
  category: string;
  culinary_aliases: string[];
  usda_acidity_class: 'high_acid' | 'low_acid' | null;
  safety: PreservationSafety;
  blanching_minutes: number | null;
  herb_preservation_tips: string | null;
  preservation_conversion: string | null;
  plant_ids: string[];
  plant_count: number;
  methods: PreservationMethodAdvice[];
}

export interface PreservationCombo {
  key: string;
  label: string;
  method: string;
  method_label: string;
  note: string | null;
  required: string[];
  optional: string[];
  matched_crops: string[];
  missing_crops: string[];
  optional_matched: string[];
  optional_missing: string[];
  ready: boolean;
  matched_count: number;
  required_count: number;
  safety: PreservationSafety;
  supplies: string[];
}

export interface PreservationEquipment {
  key: string;
  label: string;
  covers_supplies?: string[];
  adds_supplies?: string[];
  supports_methods?: string[];
}

export interface PrepChecklist {
  horizon_days: number;
  crops: string[];
  methods: { method: string; label: string }[];
  combos: string[];
  count: number;
  items: string[];
  categories: { key: string; label: string; items: string[] }[];
  equipment_owned?: string[];
  left_out?: string[];
  added_for_equipment?: string[];
}

export interface PreservationAdviceResponse {
  generated_on: string;
  crop_count: number;
  plant_count: number;
  crops: PreservationCrop[];
  combos: PreservationCombo[];
  prep_checklist: PrepChecklist;
  equipment_catalog?: PreservationEquipment[];
  equipment_owned?: string[];
  safety_sources: string[];
}

export interface PantryBatch {
  id: string;
  goal_id: string | null;
  label: string;
  method: string;
  method_label?: string;
  batch_date: string;
  qty_initial: number;
  qty_remaining: number;
  unit: string;
  storage_location: string | null;
  use_by_date: string | null;
  logged_by: string | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
  days_until_use_by?: number | null;
  past_use_by?: boolean;
  use_first?: boolean;
  oldest_in_label?: boolean;
}

export interface PantryGoalProgress {
  goal_id: string;
  item: string;
  unit: string;
  target_qty: number;
  qty_put_up: number;
  qty_remaining: number;
  percent_complete: number;
  batch_count: number;
  unit_mismatch: boolean;
  mismatched_units: string[];
  season_year: number;
}

export interface PantryViewResponse {
  generated_on: string;
  include_empty: boolean;
  goal_id: string | null;
  count: number;
  use_first_count: number;
  batches: PantryBatch[];
  goal_progress: PantryGoalProgress[];
}

export interface PantryBatchIn {
  label: string;
  goal_id?: string | null;
  method: string;
  batch_date?: string | null;
  qty_initial: number;
  qty_remaining?: number | null;
  unit: string;
  storage_location?: string | null;
  use_by_date?: string | null;
  notes?: string | null;
}

/* ---------- Root-cellar curing tracker ---------- */

export interface CuringProfile {
  key: string;
  label: string;
  target_days: number;
  min_days: number;
  max_days: number;
  conditions: string;
  storage: string;
}

export interface CuringEntry {
  id: string;
  crop: string;
  quantity: number;
  unit: string;
  start_date: string;
  target_days: number;
  ready_date: string;
  location: string | null;
  conditions: string | null;
  status: 'curing' | 'ready' | 'stored' | 'discarded';
  notes: string | null;
  logged_by: string | null;
  created_at: string;
  updated_at: string;
  days_left: number | null;
  is_ready: boolean;
  effective_status?: string;
}

export interface CuringViewResponse {
  generated_on: string;
  include_done: boolean;
  count: number;
  ready_count: number;
  entries: CuringEntry[];
  profiles: CuringProfile[];
}

export interface CuringEntryIn {
  crop: string;
  quantity: number;
  unit: string;
  start_date?: string | null;
  target_days?: number | null;
  ready_date?: string | null;
  location?: string | null;
  conditions?: string | null;
  status?: 'curing' | 'ready' | 'stored' | 'discarded';
  notes?: string | null;
}

/* ---------- Herbal Batches ---------- */

export interface HerbalBatch {
  id: string;
  herb_key: string;
  label: string;
  method: string;
  batch_date: string;
  qty_initial: number;
  qty_remaining: number;
  unit: string;
  storage_location: string | null;
  use_by_date: string | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface HerbalBatchIn {
  herb_key?: string | null;
  label: string;
  method: string;
  batch_date?: string | null;
  qty_initial: number;
  qty_remaining?: number | null;
  unit: string;
  storage_location?: string | null;
  use_by_date?: string | null;
  notes?: string | null;
}

export interface HerbalBatchPatch {
  herb_key?: string | null;
  label?: string | null;
  method?: string | null;
  batch_date?: string | null;
  qty_initial?: number | null;
  qty_remaining?: number | null;
  unit?: string | null;
  storage_location?: string | null;
  use_by_date?: string | null;
  notes?: string | null;
}

export interface HerbalBatchUseIn {
  qty_used: number;
}

/* ---------- Herbal Guide (Herbal Tracker) ---------- */

export interface HerbalCatalog {
  herbs: Record<string, HerbalCatalogHerb>;
  preparation_methods: Record<string, HerbalPreparationMethod>;
  seed_suggestions: HerbalSeedSuggestion[];
}

export interface HerbalCatalogHerb {
  key: string;
  common_name: string;
  scientific_name: string;
  plant_part: string;
  harvest_window: {
    part: string;
    peak_start_mmdd: string;
    peak_end_mmdd: string;
    description: string;
  };
  preparations: HerbalPreparation[];
}

export interface HerbalPreparation {
  method: string;
  label: string;
  steps: string[];
  traditional_uses: string;
  safety: {
    level: string;
    notes: string;
    contraindications: string;
    source: string;
  };
  shelf_life_days: number;
  storage: string;
}

export interface HerbalPreparationMethod {
  label: string;
  best_for: string;
  notes: string;
  safety_note: string;
}

export interface HerbalSeedSuggestion {
  key: string;
  common_name: string;
  why: string;
  difficulty: string;
  sowing_notes: string;
  container_friendly: boolean;
  perennial: boolean;
}

export interface HarvestWindowStatus {
  herb_key: string;
  common_name: string;
  status: 'now' | 'approaching' | 'passed' | 'future' | 'never';
  part: string | null;
  peak_start: string | null;
  peak_end: string | null;
  description: string | null;
  days_to_peak: number | null;
}

export interface RemedySuggestion {
  herb_key: string;
  common_name: string;
  preparation: string;
  label: string;
  steps: string[];
  traditional_uses: string;
  safety: Partial<HerbalPreparation['safety']>;
  shelf_life_days: number | null;
  storage: string;
  harvest_window: HarvestWindowStatus;
  source: 'growing' | 'stored' | 'matched';
}

/* ---------- Photo journal, Plant ID & Plant Doctor (Phase 7) ---------- */

export interface GardenPlantPhoto {
  id: string;
  plant_id: string;
  nextcloud_path: string | null;
  thumb_path: string | null;
  taken_at: string;
  taken_by: string | null;
  kind: 'progress' | 'id' | 'diagnosis' | string;
  ai_summary_json: string | null;
  notes: string | null;
  created_at: string;
}

export interface GardenPhotoList {
  plant_id: string;
  count: number;
  photos: GardenPlantPhoto[];
}

/** What the vision model saw, plus the catalog rows it matched. */
export interface GardenIdentification {
  common_name: string;
  scientific_name: string;
  category: string | null;
  confidence: 'high' | 'medium' | 'low' | string;
  is_seed_packet: boolean;
  notes: string | null;
  description: string | null;
}

export interface GardenIdentifyResult {
  status: string;
  identified: GardenIdentification;
  matches: GardenSpecies[];
  in_catalog: boolean;
  can_draft_profile: boolean;
  uncertain: string[];
}

export interface GardenDiagnosisCause {
  cause: string;
  confidence: string;
  why: string | null;
}

export interface GardenDiagnosis {
  likely_causes: GardenDiagnosisCause[];
  confidence: string;
  urgency: 'low' | 'medium' | 'high' | string;
  recovery_steps: string[];
  care_adjustments: string[];
  summary: string;
  uncertain?: string[];
  context?: string;
}

export interface GardenDiagnoseResult {
  diagnosis: GardenDiagnosis;
  photo: GardenPlantPhoto;
  nextcloud_warning: string | null;
}

export interface GardenPhotoUploadResult {
  photo: GardenPlantPhoto;
  nextcloud_warning: string | null;
}

/* ---------- Home Hub hardware: sensors, valves, grow lights, tags (Phase 8) ---------- */

export interface GardenHubEntity {
  entity_id: string;
  friendly_name: string | null;
  device_class: string | null;
  unit: string | null;
  state: string | null;
}

export interface GardenHubTag {
  tag_id: string;
  name: string | null;
  last_scanned: string | null;
}

export interface GardenHardwareDiscovery {
  available: boolean;
  has_any_hardware: boolean;
  moisture_sensors: GardenHubEntity[];
  temperature_sensors: GardenHubEntity[];
  humidity_sensors: GardenHubEntity[];
  lux_sensors: GardenHubEntity[];
  valves: GardenHubEntity[];
  grow_lights: GardenHubEntity[];
  tags: GardenHubTag[];
}

export interface GardenBindingReadings {
  moisture_pct?: number | null;
  temperature?: number | null;
  temperature_unit?: string | null;
  humidity_pct?: number | null;
  lux?: number | null;
  unavailable?: string[];
  bound?: boolean;
}

export type GardenValveMode = 'notify_only' | 'confirm' | 'auto';

export interface GardenHomeHubBinding {
  id: string;
  target_kind: 'plant' | 'location';
  target_id: string;
  target_name: string | null;
  moisture_entity_id: string | null;
  temperature_entity_id: string | null;
  humidity_entity_id: string | null;
  lux_entity_id: string | null;
  grow_light_entity_id: string | null;
  grow_light_on_time: string | null;
  grow_light_off_time: string | null;
  grow_light_enabled: boolean;
  valve_entity_id: string | null;
  valve_mode: GardenValveMode;
  moisture_override_enabled: boolean;
  moisture_threshold_pct: number;
  max_run_minutes: number;
  daily_max_runs: number;
  rain_interlock: boolean;
  active_run_started_at: string | null;
  active_run_ends_at: string | null;
  nfc_tag_id: string | null;
  readings: GardenBindingReadings;
  runs_today: number;
  created_at: string;
  updated_at: string;
}

export interface GardenBindingList {
  count: number;
  bindings: GardenHomeHubBinding[];
}

export interface GardenBindingIn {
  moisture_entity_id?: string | null;
  temperature_entity_id?: string | null;
  humidity_entity_id?: string | null;
  lux_entity_id?: string | null;
  grow_light_entity_id?: string | null;
  grow_light_on_time?: string | null;
  grow_light_off_time?: string | null;
  grow_light_enabled?: boolean;
  valve_entity_id?: string | null;
  valve_mode?: GardenValveMode;
  moisture_override_enabled?: boolean;
  moisture_threshold_pct?: number;
  max_run_minutes?: number;
  daily_max_runs?: number;
  rain_interlock?: boolean;
  nfc_tag_id?: string | null;
}

export interface GardenValveRun {
  binding_id: string;
  valve_entity_id?: string;
  minutes: number;
  opened_at?: string;
  closes_at?: string;
  runs_today: number;
  daily_max_runs: number;
  watered_count?: number;
  next_due_at?: string | null;
  care_log_id?: string;
}

export interface GardenTagScan {
  matched: boolean;
  tag_id: string;
  target_kind: 'plant' | 'location';
  target_id: string;
  target_name: string | null;
  plant: { id: string; nickname: string | null; species_ref: string | null; category: string; location_id: string | null; status: string } | null;
  location: { id: string; name: string; kind: string; plant_count: number } | null;
  readings: GardenBindingReadings;
  moisture: { applies?: boolean; due?: boolean; hold?: boolean; reason?: string | null; moisture_pct?: number | null };
  next_due_at: string | null;
  due_today: boolean;
  actions: string[];
}

/* ---------- end Home Hub hardware (Phase 8) ---------- */

/* ---------- end Photo journal, Plant ID & Plant Doctor (Phase 7) ---------- */

/* ---------- end Harvest forecast, preservation & Put-Up Pantry (Phase 6) ---------- */

/* ---------- Preservation Tools (Phase 9) ---------- */

export interface CanningRuleOfThumbIn {
  kind: string;
  sea_level_time_min: number;
  altitude_ft: number;
}

export interface CanningRuleOfThumbResult {
  method: string;
  food: string;
  jar_size: string | null;
  altitude_ft: number;
  altitude_band: string;
  base_processing_min: number;
  adjusted_processing_min: number;
  headspace_inches: number | null;
  source: string;
  rule_of_thumb: boolean;
  rule_of_thumb_note: string;
  note: string;
}

export interface CanningChecklistIn {
  method: 'water_bath_canning' | 'pressure_canning';
  food: string;
  jar_size: 'pint' | 'quart';
  altitude_ft: number;
  gauge_type?: 'dial' | 'weighted';
}

export interface ChecklistStepResult {
  step_number: number;
  instruction: string;
  timer_minutes: number | null;
  timer_title: string;
  timer_button: string;
  reminder_24h: boolean;
}

export interface CanningChecklistResult {
  method: string;
  food: string;
  jar_size: string;
  altitude_ft: number;
  altitude_band: string;
  processing_min: number;
  headspace_inches: number;
  pressure_psi: number | null;
  gauge_type: string | null;
  note: string;
  acid_amount: string;
  source: string;
  steps: ChecklistStepResult[];
}

/** The household's stored altitude, or a suggestion from the weather location. */
export interface CanningAltitude {
  altitude_ft: number | null;
  suggested_ft: number | null;
}

export interface TinctureRatioIn {
  herb: string;
  herb_form: 'dried' | 'fresh';
  herb_weight_oz: number;
  alcohol_type?: string;
}

export interface TinctureRatioResult {
  herb: string;
  herb_form: string;
  herb_weight_oz: number;
  alcohol_type: string;
  alcohol_volume_fl_oz: number;
  ratio_label: string;
}

export interface OxymelRatioIn {
  herb: string;
  honey_fl_oz: number;
}

export interface OxymelRatioResult {
  herb: string;
  honey_fl_oz: number;
  vinegar_fl_oz: number;
}

export interface GlyceriteRatioIn {
  herb: string;
  herb_form: 'dried' | 'fresh';
  herb_weight_oz: number;
}

export interface GlyceriteRatioResult {
  herb: string;
  herb_form: string;
  herb_weight_oz: number;
  glycerin_fl_oz: number;
  water_fl_oz: number;
  glycerin_pct: number;
}

export interface InfusedOilRatioIn {
  herb: string;
  herb_form: 'dried';
  herb_weight_oz: number;
}

export interface InfusedOilRatioResult {
  herb: string;
  herb_form: string;
  herb_weight_oz: number;
  oil_fl_oz: number;
  note: string;
}

export interface SalveRatioIn {
  oil_fl_oz: number;
}

export interface SalveRatioResult {
  oil_fl_oz: number;
  beeswax_oz: number;
  essential_oils_fl_oz: number;
}

export interface BrineCalculatorIn {
  vegetable: string;
  water_weight_g?: number;
  brine_strength?: 'sauerkraut' | 'dill_pickles';
  vegetable_weight_g?: number;
}

export interface BrineCalculatorResult {
  vegetable: string;
  vegetable_weight_g: number | null;
  water_weight_g: number;
  brine_strength: string;
  salt_g: number;
  salt_oz: number;
  salt_cups: number | null;
  salt_tbsp: number | null;
  vinegar_cups: number | null;
  water_cups: number;
  method: string;
  source: string;
}

export interface DehydrationGuideIn {
  food_type: string;
}

export interface DehydrationGuideResult {
  food_type: string;
  temp_min_f: number | null;
  temp_max_f: number | null;
  time_min_hours: number | null;
  time_max_hours: number | null;
  condition: string;
  preheat_step?: string;
  source: string;
}

export interface PreservationSupplies {
  categories: { category: string; category_key: string }[];
  supplies: { supply: string; category: string; id: string }[];
}

/* ---------- end Preservation Tools (Phase 9) ---------- */


/** Something a sign-in reset cannot re-key by itself: a person has to enrol it again. */
export interface ReEnrolItem {
  kind: 'windows_guard' | 'esphome_satellite' | 'api_key' | 'homehub_companion_app' | 'homehub_long_lived_token';
  label: string;
  owner: string | null;
  count?: number;
  how: string;
}

/** A stored third-party credential the reset cannot rotate: it has to be changed at the provider. */
export interface ThirdPartyCredential {
  field: string;
  label: string;
  accounts: number;
}

/** What ``POST /api/users/security/sign-in-reset`` did. */
export interface SignInResetResult {
  status: string;
  scope: 'everyone' | 'user';
  username: string | null;
  at: string;
  by: string;
  users_reset: number;
  api_keys_revoked: number;
  device_agent_keys_revoked: number;
  homehub: { status: 'revoked' | 'skipped' | 'failed'; revoked: number; message: string };
  re_enrol: ReEnrolItem[];
  third_party: ThirdPartyCredential[];
  caller_signed_out: boolean;
}

/** What a sign-in reset would touch, read before an admin confirms it. */
export interface SignInResetPreview {
  users: number;
  api_keys: number;
  device_agent_keys: number;
  re_enrol: ReEnrolItem[];
  third_party: ThirdPartyCredential[];
  last_reset: SignInResetResult | null;
}

// ── Self-Improvement Memory (SIM) ────────────────────────────────────────────
// The two-tier ledger every harness reads: System SIM is shared, User SIM is
// owned by one person. Lifecycle statuses describe cross-model portability.
export type SimScope = 'system' | 'user';
export type SimHarness = 'raven' | 'workspace' | 'satellite';
export type SimStatus = 'candidate' | 'verified' | 'portable' | 'model_specific' | 'retired';

/** One problem-grouped lesson, as GET /api/trainer/sim/problems returns it. */
export interface SimProblem {
  problem_id: string;
  scope: SimScope;
  user_id: string;
  harness: SimHarness;
  category: string;
  signature: string;
  rationale: string;
  edit_or_rule: string;
  predicted_outcome: string;
  observed_outcome: string;
  outcome_status: string;
  status: SimStatus;
  requires_admin: boolean;
  tags: string[];
  verified_models: string[];
  regressed_models: string[];
  family_stats?: Record<string, { wins?: number; losses?: number }>;
  model: string;
  model_family: string;
  retrieval_count: number;
  updated_at: number;
}

export interface SimProblemsResponse {
  status: string;
  count: number;
  problems: SimProblem[];
}

/** What POST /api/trainer/sim/consolidate changed. */
export interface SimConsolidateResponse {
  status: string;
  checked: number;
  updated: number;
  promoted: string[];
  model_specific: string[];
  retired: string[];
}

/** `family` is the household's shared Nextcloud account, `mine` the signed-in person's own. */
export type MemorySource = 'family' | 'mine';

export interface MemoryPhoto {
  id: number;
  source: MemorySource;
  name: string;
  /** Seconds; the camera's own clock written as UTC, so show it in UTC. */
  taken: number;
  width?: number;
  height?: number;
  /** Left out for a picture. */
  video?: boolean;
  /** Left out when nobody has given a heart or written anything. */
  hearts?: number;
  hearted?: boolean;
  words?: number;
  /** Names assigned to people in this photo. */
  faces?: string[];
}

/** An album the whole family sees and fills. `cover` is the number of one of its family photos. */
export interface MemoryAlbum {
  id: number;
  title: string;
  made_by: string;
  count: number;
  cover: number | null;
  /** The signed-in person made it, or is a parent. */
  may_change: boolean;
}

export interface MemoryAlbumWithPhotos extends Omit<MemoryAlbum, 'count' | 'cover'> {
  photos: Array<MemoryPhoto & { may_remove: boolean }>;
}

/** A handful of pictures worth a minute: this day in earlier years, a holiday through the years, a year. */
export interface MemoryStory {
  id: string;
  title: string;
  subtitle: string;
  pictures: MemoryPhoto[];
}

export interface HiddenMemory {
  kind: 'photo' | 'day';
  /** `family:12` for a picture, `2019-05-04` for a day. */
  what: string;
  everyone: boolean;
}

export interface MemoryStories {
  sources: MemoryPhotosPage['sources'];
  stories: MemoryStory[];
  hidden: HiddenMemory[];
}

/** Hearts and words on one picture, under the names people go by. */
export interface MemoryMarks {
  hearts: string[];
  hearted: boolean;
  words: Array<{ id: number; name: string; text: string; at: number; may_erase: boolean }>;
  faces?: Array<{ id: number; name: string; at: number; added_by: string }>;
}

export interface MemoryFaceProfile {
  name: string;
  photos: number;
  faces: number;
}

export interface MemoryFaceProfiles {
  names: MemoryFaceProfile[];
}

/** A Frameo picture frame at home (or at the grandparents'). */
export interface PictureFrame {
  id: string;
  name: string;
  paired: boolean;
  last_result: string;
  last_error: string;
  last_sent_at: number | null;
}

export interface MemoryPhotosPage {
  sources: Partial<Record<MemorySource, { state: 'ready' | 'loading' | 'unavailable'; count: number; message: string }>>;
  total: number;
  months: Array<{ month: string; count: number }>;
  offset: number;
  next_offset: number | null;
  photos: MemoryPhoto[];
  on_this_day: MemoryPhoto[];
}
