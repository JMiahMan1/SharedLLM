import { getServerOrigin } from '../lib/serverUrl';
import type { NearPerson } from '../lib/proximity';
import type { VehicleBtLink } from '../lib/vehicleBluetooth';
import axios, { type AxiosRequestConfig } from 'axios';
import type { CollectorHealth } from '../lib/collectorHealth';
import type { ProfileStats, SharingState, ShareArea } from '../lib/profileStats';
import type { AdminPersonStats } from '../lib/adminPeople';
import type { MemoryAlbum, MemoryAlbumWithPhotos, MemoryFaceProfiles, MemoryMarks, PictureFrame, MemoryPhoto, MemoryPhotosPage, MemorySource, MemoryStories } from '../types/api';
import type {
  InternetOutage, NetworkDevice, NetworkDeviceFields, NetworkStatus, NetworkUsage, OpenWrtPreviewResult, RouterLogLine,
} from '../lib/network';
import type { CameraInfo, CameraRecordings } from '../lib/cameras';
import type { WindowsInstallerInfo, AppAction, AppPolicy, AppRating, AdminGuardianMetric, GuardianApps, GuardianInsights, GuardianLocks, HubDevice, HubVoiceSettings, NotifyLevel, TtsVoices, VoiceAdminOverview, VoiceCalibration, WhisperModeSettings, WeekSuggestion, WeekSuggestionsResult } from '../types/api';
import type {
  SimConsolidateResponse,
  SimHarness,
  SimProblemsResponse,
  SimScope,
} from '../types/api';
import type {
  GardenPlant, GardenSpecies, GardenLocation, GardenProfile,
  GardenTodaySummary, GardenCareLog, GardenCareRule,
  GardenAssignBody, GardenStreaks, GardenNoticeTest, GardenSkylightOptions,
  GardenCustomSpeciesIn,
  GardenSeedStart, GardenSeedStartList, GardenSeedAdvisorSummary,
  GardenSowNowSuggestion, GardenSowNextSuggestion, GardenNewCultivarRecommendation,
  HarvestWindowStatus, HerbalBatch, HerbalBatchIn, HerbalBatchPatch, HerbalCatalog, HerbalCatalogHerb,
  HerbalPreparationMethod, HerbalSeedSuggestion, RemedySuggestion,
} from '../types/api';
import type {
  MyWeatherPrefs, WeatherAlert, WeatherCorrelations, WeatherEnergyReport, WeatherIntegrations, WeatherReminder, WeatherResponse,
} from '../lib/weather';
import { storageGetSync, storageSet } from '../lib/storage';
import { carriedKey, isKeyRefusal, recordSignOutReason, signOutReasonFor } from '../lib/signOutNotice';
import { isUnreachable, recallPassage, rememberPassage, withOfflineCopy, type OfflinePassage } from '../lib/bibleOffline';
import type { FamilyMember } from '../components/chat/familyDirectory';
import type { MessageMark, PrivateChatInfo, PrivateChatReminders, PrivateChatStatus } from '../components/chat/privateChatModel';
import type { PasswordChangeBody, WrappedRecord } from '../lib/privateChatCrypto';
import { configureBackupKeys, type BackupKeyUpload } from '../lib/privateChatBackupKey';
import type { RestoreBatch, RestoreClient, RestoreCounts } from '../lib/privateChatBackupFile';
import type { FirmwareReport } from '../lib/firmware';
import type { BelovedKind, BelovedOverview, SealedRecord } from '../lib/beloved/records';
import type {
  BelovedStudy,
  BelovedStudyGenerateBody,
  BelovedStudyQueued,
  BelovedStudySources,
  BelovedStudySourcesUpdate,
  BelovedTodayStudy,
  CalibreBooksResponse,
  BelovedMilestone,
  BelovedMilestonesResponse,
  BelovedMilestoneCreate,
  BelovedMilestoneUpdate,
} from '../lib/beloved/studies';
import type {
  BelovedActivityEntry,
  BelovedMediaAction,
  BelovedMediaEvent,
  BelovedPrefs,
  BelovedSeenWhat,
  GalleryItemStats,
} from '../lib/beloved/activity';
import type { FreshPosition } from '../lib/freshPosition';
import type { MusicAssistantStatus } from '../lib/musicAssistant';
import type { HouseholdTimezone, HouseholdTimezoneUpdate } from '../lib/householdTimezone';
import type {
  TrainerBacklog,
  TrainerBenchmarks,
  TrainerCatalog,
  TrainerCycle,
  TrainerCurriculum,
  TrainerHardware,
  TrainerModels,
  TrainerReport,
  TrainerReportSummary,
  TeacherExport,
  TeacherLessonsResult,
  TeacherSummary,
  TeacherTraceRow,
} from '../lib/trainer';
import type {
  StlEdit,
  StlSummary,
  StudioAsset,
  StudioBuilt,
  StudioDiagnosis,
  StudioPreview,
  StudioProfile,
  StudioRunResult,
  StudioVerdict,
} from '../lib/studio';
import type { MixFormat, MixTrack, SongChangeRequest, TalkRequest, SongOrder, SongRequest, WorkspaceSong, WorkspaceSongs } from '../lib/songs';
import type { Score, SheetChanges } from '../lib/sheets';
import { Capacitor } from '@capacitor/core';
import { nativeBinaryAdapter, wantsNativeBinary } from '../lib/nativeBinary';
import { nearbyState, type NearbyParts, type NearbySettingsState } from '../lib/nearbySettings';
import { alarmSettings, type AlarmSettings } from '../lib/alarmSettings';
import {
  wakeVoiceRetrainSatellites,
  wakeVoiceRetrainSession,
  wakeVoiceSettingState,
  wakeVoiceSummary,
  type WakeVoiceClip,
  type WakeVoiceRetrainSatellite,
  type WakeVoiceRetrainSession,
  type WakeVoiceSettingState,
  type WakeVoiceStyle,
  type WakeVoiceSummary,
} from '../lib/wakeVoice';
import type { EffectKind } from '../lib/messageEffects';
import type { DeviceSortMode, WidgetVisibility, WidgetSize, DeviceEntry, CalendarPerson } from '../types/widget';
import type { ActiveCall, DropInSettings, ArcadeCastResult, ArcadeScreen, PartyRoomSummary, PersonWatch, SavedPlace, SavedPlaceInput, VisitSuggestion } from '../types/api';
import type {
  SongJob,
  VoiceCheck,
  VoiceStatus,
  HealthStatus,
  ServiceInfo,
  LogEntry,
  FaultEntry,
  HealthOverview,
  Workspace,
  WorkspaceListResponse,
  UserProfileRaw,
  UserProfile,
  PersonaResponse,
  ReadingLevelResponse,
  SignInResetPreview,
  SignInResetResult,
  AccountAuditEvent,
  CredentialShares,
  ShareableService,
  APIKey,
  DiscoveredUser,
  DeviceAssignment,
  Role,
  RoleCatalog,
  EntityProtection,
  ShareRecipient,
  FamilyRecord,
  UsageDay,
  JarvisUse,
  ScreenRules,
  ScreenTimeStatus,
  ScreenTimeRequest,
  ChoreCheck,
  GuardRequest,
  UnlockRequest,
  SpotifyStatus,
  RecommendationLane,
  RecommendationLanes,
  FamilyRole,
  AiCapability,
  GlobalSetting,
  GatewayConfig,
  EsphomeDevice,
  CompanionDevice,
  BatteryReading,
  EtaResponse,
  HeadingResponse,
  DeviceActivity,
  StepSources,
  PairDeviceRequest,
  ExecutionResponse,
  ArcadeGamesResponse,
  ArcadeScoreboardResponse,
  ArcadeSort,
  ArcadeFamilyScoresResponse,
  ArcadeHighscoresResponse,
  ArcadeCollection,
  FamilyGamesResponse,
  FamilyGameNightsResponse,
  FamilyHouseholdMeetingsResponse,
  FamilyGameState,
  TimerRecord,
  TimerDevicesResponse,
  AlarmContentItem,
  SmokeTestResult,
  StorageEntry,
  RagStats,
  StorageStatus,
  Artifact,
  ArtifactListResponse,
  ArtifactFit,
  StorageUsage,
  SystemStorageUsage,
  AdminFixPlan,
  RavenMission,
  WorkspaceAskMode,
  WorkspaceChat,
  WorkspaceChatEvent,
  WorkspaceChatSummary,
  WorkspaceIntegrationsSnapshot,
  RavenConfig,
  MediaGroup,
  LightPattern,
  TelemetryEnrollment,
  IntercomSessionData,
  IntercomConfigData,
  ImagePullResult,
  PullStatus,
  PullAndRestartResult,
  CheckUpdatesResponse,
  SearchResult,
  SystemHealthStatus,
  TelemetrySummary,
  TelemetryDataResponse,
  TelemetryInsights,
  ModelInfo,
  ModelsResponse,
  ModelSwitchResponse,
  GenerateRequest,
  GenerateResponse,
  EmbeddingsRequest,
  EmbeddingsResponse,
  TagsResponse,
  ShowRequest,
  WorkspaceFileReadResponse,
  WorkspaceFileWriteResponse,
  WorkspaceFileListResponse,
  GitStatusResponse,
  GitBranchesResponse,
  GitCheckoutResponse,
  GitDiffResponse,
  GitCommitResponse,
  GitPushResponse,
  GitLogResponse,
  VolumesResponse,
  ServiceLogsResponse,
  RagIndexedPathsResponse,
  RagSyncFilesRequest,
  WorkspaceLintRequest,
  WorkspaceLintResponse,
  VolumesExecuteRequest,
  DiscoveryProfileResponse,
  NetworkScanRequest,
  NetworkScanResponse,
  Trip,
  PersonDay,
  DriverReport,
  TripUpdatePayload,
  TripsResponse,
  TripRouteResponse,
  TripLocationsResponse,
  LocationSuggestionsResponse,
  PlaceSearchResponse,
  DirectionsResponse,
  MeetupResponse,
  NearbyKind,
  NearbyPlacesResponse,
  Workout,
  WorkoutsResponse,
  StepsResponse,
  StepRange,
  StepRangeResponse,
  MetricRangeResponse,
  MetricCatalogResponse,
  TimelineResponse,
  ActivityTrendsResponse,
  ActivityFeedResponse,
  ActivitySummaryResponse,
  ActivityWindow,
  AchievementsResponse,
  ActivityGoals,
  HealthProfile,
  HealthSummary,
  HealthWeekly,
  ClinicianConsent,
  ClinicianExport,
  CelebrationCard,
  ChangelogDeploy,
  HealthChallenge,
  HealthChallengeKind,
  HealthChallengeWeek,
  SleepEstimate,
  GuardianRecap,
  GuardianConcern,
  MemberDevices,
  MdmFolder,
  MdmInventory,
  MdmSharedFile,
  DeviceDuplicates,
  MdmLibraryListing,
  MdmAuditEvent,
  GuardianPrompt,
  GuardianJournalNote,
  ActivityEvent,
  SleepSession,
  HealthCheckin,
  FoodEntry,
  FoodSearchItem,
  NutritionDay,
  NutritionHistory,
  HealthMetricHistory,
  HealthMetricSample,
  HealthShare,
  HealthFamilyPerson,
  HealthCycleState,
  HealthActiveMinutes,
  HealthFast,
  HealthStreaks,
  HealthGoalsWeek,
  HealthCheer,
  HealthCheersDay,
  FoodLabelDraft,
  RecipePhotoDraft,
  CookbookRecipe,
  CookbookSuggestion,
  RecipeStat,
  RecipeStapleRank,
  RecipeEstimate,
  HealthFastingState,
  FastingTraditions,
  TopicResources,
  TaggedBible,
  BibleConcordances,
  BibleLexiconStatus,
  BibleLexiconEntry,
  BibleLexiconVerse,
  BibleLexiconHit,
  LibraryBook,
  LibraryAudit,
  BookInspection,
  BookCatalogueId,
  BookCatalogueReport,
  BookCatalogues,
  BookCatalogueTest,
  HealthCycleSummary,
  HealthCyclePeriod,
  HealthCycleLog,
  StarsResponse,
  AwardsResponse,
  StarGrant,
  AdminStarGrantResponse,
  AllowancesResponse,
  TelemetryNotification,
  TelemetryReport,
  TelemetryReportPeriod,
  TelemetryReportType,
  TelemetrySchedule,
  UserLiveLocation,
  WorkspaceSyncDirection,
  WorkspaceSyncResponse,
  WorkspaceUploadResponse,
  WorkspaceMode,
  WorkspaceStorageSummaryResponse,
  UserWorkspaceQuotaRow,
  BibleVersionInfo,
  BibleBookInfo,
  BibleSearchResult,
  BibleSearchMatch,
  BibleSearchAnswer,
  BibleSearchSort,
  BibleVerseContext,
  BibleVerseOfDay,
  BibleDevotionalSourceInfo,
  BibleDevotionalResponse,
  BibleMark,
  BiblePosition,
  BiblePreferences,
  BibleStateResponse,
  BibleStreaks,
  BibleStats,
  BibleAchievementsResponse,
  BibleGame,
  BibleGameInfo,
  BibleGameMode,
  BibleGameResult,
  BibleGameReview,
  BibleLeaderboard,
  BibleMemoryOverview,
  BiblePlanDetail,
  BiblePlanGroupBoard,
  BiblePlanGroupCreatePayload,
  BiblePlanGroupSummary,
  BibleStudyDepth,
  BibleStudyStreamEvent,
  BiblePlanEnrollment,
  BiblePlanInfo,
  BibleMemoryVerse,
  BibleRecallResult,
  BibleActivitySummary,
  BibleActivityFeed,
  BibleEditionsResponse,
  BibleBlbLink,
  BibleInterlinear,
  BibleInterlinearCoverage,
  BibleInterlinearImport,
  BibleStudyNoteKind,
  BibleStudyNotesResponse,
  BibleDailyResponse,
  BibleVoicesResponse,
  BibleNarration,
  BibleNarrationChunk,
  BibleNarrationPlan,
  BibleImportKind,
  BibleImportRun,
  BibleImportsResponse,
  BibleImportProviderInfo,
  BibleRemoteTranslation,
  BibleProviderEstimate,
  BibleLibraryListing,
  BibleBookListing,
  BibleBookChapter,
  BibleImportedBook,
  BibleImportedBookDetail,
  BibleImportedBooksResponse,
  StudyNarrationChunk,
  StudyNarrationPlan,
  StudyReformatPreview,
  BibleDevotionalWork,
  BibleStudySession,
  BibleStudyMemoryResponse,
} from '../types/api';

// Re-export domain types so consumers can import them from the api module.
export type {
  SongJob,
  VoiceCheck,
  VoiceStatus,
  APIKey,
  ReEnrolItem,
  ThirdPartyCredential,
  SignInResetPreview,
  SignInResetResult,
  GlobalSetting,
  HealthStatus,
  EsphomeDevice,
  CompanionDevice,
  BatteryReading,
  EtaResponse,
  HeadingResponse,
  DeviceActivity,
  DeviceEventRead,
  StepSources,
  PairDeviceRequest,
  DiscoveredDevice,
  LogEntry,
  FaultEntry,
  ReadinessBoard,
  FailedAnnouncement,
  ParkedTimer,
  BreakerSnapshot,
  HealthOverview,
  RavenMission,
  RavenConfig,
  SearchResult,
  SmokeTestResult,
  UserProfile,
  PersonaResponse,
  ReadingLevelResponse,
  Workspace,
  DeviceAssignment,
  Role,
  RoleCatalog,
  EntityProtection,
  ShareRecipient,
  FamilyRecord,
  FamilyRole,
  AiCapability,
  DiscoveredUser,
  RagStats,
  StorageStatus,
  TelemetryEnrollment,
  ExecutionResponse,
  ArcadeGamesResponse,
  ArcadeScoreboardResponse,
  TimerRecord,
  TimerTargetDevice,
  TimerDevicesResponse,
  AlarmContentItem,
  StorageEntry,
  TalkConversation,
  TalkMessage,
  ImagePullResult,
  PullStatus,
  PullAndRestartResult,
  CheckUpdatesResponse,
  Trip,
  TripLocation,
  TripUpdatePayload,
  TripLocationSuggestion,
  LocationSuggestionsResponse,
  PlaceSearchResponse,
  PlaceSearchResult,
  DirectionsResponse,
  DirectionsRoute,
  RouteStep,
  MeetupResponse,
  MeetupPlace,
  NearbyKind,
  NearbyPlacesResponse,
  TripsResponse,
  TripRouteResponse,
  Workout,
  WorkoutsResponse,
  StepsResponse,
  StepRange,
  StepRangeResponse,
  ActivityTrendsResponse,
  ActivityFeedResponse,
  ActivitySummaryResponse,
  ActivityWindow,
  AchievementsResponse,
  ActivityGoals,
  SavedPlace,
  SavedPlaceInput,
  PersonWatch,
  VisitSuggestion,
  PantryGoalIn,
  PantryGoalOut,
  GardenPlanIn,
  GardenPlanOut,
  PlanCellIn,
  PlanCellOut,
  ZoneDetectResponse,
  PantryGoalCalcResponse,
  PlannerSizingResponse,
  PlanTimelineResponse,
} from '../types/api';

import type {
  PantryGoalIn,
  PantryGoalOut,
  GardenPlanIn,
  GardenPlanOut,
  PlanCellIn,
  PlanCellOut,
  ZoneDetectResponse,
  PantryGoalCalcResponse,
  PlannerSizingResponse,
  PlanTimelineResponse,
  HarvestForecastResponse,
  PreservationAdviceResponse,
  PantryBatch,
  PantryBatchIn,
  PantryViewResponse,
  CuringEntry,
  CuringEntryIn,
  CuringViewResponse,
  GardenIdentifyResult,
  GardenDiagnoseResult,
  GardenPhotoList,
  GardenPhotoUploadResult,
  GardenHardwareDiscovery,
  GardenBindingList,
  GardenHomeHubBinding,
  GardenBindingIn,
  GardenValveRun,
  GardenTagScan,
  GardenPlacement,
  GardenPlanCheck,
  HarvestLogOut,
  HarvestReadyItem,
  RecipeMatch,
  CanningRuleOfThumbIn,
  CanningRuleOfThumbResult,
  CanningAltitude,
  CanningChecklistIn,
  CanningChecklistResult,
  TinctureRatioIn,
  TinctureRatioResult,
  OxymelRatioIn,
  OxymelRatioResult,
  GlyceriteRatioIn,
  GlyceriteRatioResult,
  InfusedOilRatioIn,
  InfusedOilRatioResult,
  SalveRatioIn,
  SalveRatioResult,
  BrineCalculatorIn,
  BrineCalculatorResult,
  DehydrationGuideIn,
  DehydrationGuideResult,
  PreservationSupplies,
} from '../types/api';

declare module 'axios' {
  export interface InternalAxiosRequestConfig {
    __retryCount?: number;
    /** Set once this request has shown the "Reconnecting" toast, so only it announces recovery. */
    __announced?: boolean;
    /**
     * Set for pre-auth / optional calls. A 401 on these must NOT clear the
     * stored session or redirect to /login; otherwise a call that races
     * authentication can log the user out (and loop).
     */
    skipAuthRedirect?: boolean;
    /**
     * Background calls (status polling, heartbeats): a failure is retried by
     * the caller's own schedule, so no "Reconnecting..." or "Cannot reach"
     * toast is shown for it (UX-45).
     */
    silent?: boolean;
  }
  export interface AxiosRequestConfig {
    skipAuthRedirect?: boolean;
    silent?: boolean;
  }
}

function getBaseUrl(): string {
  if (Capacitor.isNativePlatform()) {
    return 'http://localhost';
  }
  if (typeof window === 'undefined') {
    return 'http://localhost';
  }
  return window.location.origin;
}

const normalizeUser = (raw: UserProfileRaw): UserProfile => ({
  ...raw,
  full_name: raw.full_name ?? raw.display_name ?? '',
  role: raw.role ?? (raw.is_admin ? 'admin' : 'user'),
  is_admin: Boolean(raw.is_admin),
  voice_id: raw.voice_id ?? raw.voice_fingerprint ?? null,
  account_scope: raw.account_scope === 'external' ? 'external' : 'family',
  allowed_apps: Array.isArray(raw.allowed_apps) ? raw.allowed_apps : [],
});

/**
 * A short, non-identifying hint for Admin > Network device identification.
 * Safari on an iPad sends a Mac User-Agent, so the gateway cannot tell the two
 * apart without knowing the screen takes touch.
 */
export function deviceHint(): string {
  if (typeof navigator === 'undefined') return '';
  return (navigator.maxTouchPoints || 0) > 1 ? 'touch' : 'no-touch';
}

/**
 * Base URL and auth headers for a request that bypasses `apiClient` -- one that
 * needs its own timeout, or a streamed body `fetch` can read but axios cannot.
 */
export function directRequestConfig(): { baseURL: string; headers: Record<string, string> } {
  let baseURL = getBaseUrl();
  if (Capacitor.isNativePlatform()) {
    const serverUrl = storageGetSync('jarvis_server_url');
    if (serverUrl) baseURL = serverUrl;
  }
  const headers: Record<string, string> = { 'Content-Type': 'application/json', 'X-Device-Hint': deviceHint() };
  const token = storageGetSync('jarvis_api_key');
  if (token) headers.Authorization = `Bearer ${token}`;
  return { baseURL, headers };
}

/**
 * POST a JSON body and hand each line of an NDJSON reply to ``onEvent`` as it
 * arrives. axios buffers whole responses, so streams go through fetch with the
 * same base URL and credentials axios would use.
 */
async function postNdjson<T>(
  path: string,
  body: unknown,
  onEvent: (event: T) => void,
  signal: AbortSignal | undefined,
  failure: string,
): Promise<void> {
  await fetchNdjson(path, { method: 'POST', body: JSON.stringify(body) }, onEvent, signal, failure);
}

/** A failed NDJSON request: the server's own words, and its HTTP status. */
export class NdjsonError extends Error {
  readonly status: number;
  /** Machine-readable code from the gateway (e.g. local_ai_offline). */
  readonly code: string;
  /** Which backend is offline, when this is an availability limitation. */
  readonly offline: string;

  constructor(message: string, status: number, code = '', offline = '') {
    super(message);
    this.name = 'NdjsonError';
    this.status = status;
    this.code = code;
    this.offline = offline;
  }
}

/** True when a turn failed only because the local AI is offline (a calm limitation, not a bug). */
export function isLocalAiOfflineError(error: unknown): boolean {
  if (error instanceof NdjsonError && (error.code === 'local_ai_offline' || error.offline === 'local_ai')) return true;
  const d = (error as { response?: { data?: Record<string, unknown> } } | null)?.response?.data;
  return Boolean(d && (d.error_code === 'local_ai_offline' || d.offline === 'local_ai'));
}

/** The friendly message carried by a local-AI-offline error. */
export function localAiOfflineMessage(error: unknown): string {
  if (error instanceof NdjsonError && error.message) return error.message;
  const d = (error as { response?: { data?: Record<string, unknown> } } | null)?.response?.data;
  if (d) {
    const nested = (d.message && typeof d.message === 'object' && d.message !== null)
      ? (d.message as { content?: unknown }).content
      : undefined;
    const msg = (typeof nested === 'string' && nested.trim() && nested)
      || (typeof d.error === 'string' && d.error)
      || (typeof d.message === 'string' && d.message)
      || (typeof d.detail === 'string' && d.detail);
    if (msg) return msg;
  }
  return 'My thinking brain is offline right now.';
}

/**
 * GET an NDJSON stream (one that stays open, like a device's live logs) and hand each line to ``onEvent`` as it
 * arrives; resolves when the server ends it, rejects with an {@link NdjsonError} when it refuses.
 */
export async function getNdjson<T>(
  path: string,
  onEvent: (event: T) => void,
  signal: AbortSignal | undefined,
  failure: string,
): Promise<void> {
  await fetchNdjson(path, { method: 'GET' }, onEvent, signal, failure);
}

async function fetchNdjson<T>(
  path: string,
  init: { method: string; body?: string },
  onEvent: (event: T) => void,
  signal: AbortSignal | undefined,
  failure: string,
): Promise<void> {
  const { baseURL, headers } = directRequestConfig();
  if (init.method === 'GET') delete headers['Content-Type'];
  const resp = await fetch(`${baseURL || ''}${path}`, { ...init, headers, signal });
  if (!resp.ok) {
    const detail = await resp.json().catch(() => ({} as Record<string, unknown>)) as Record<string, unknown>;
    const nested = (detail?.message && typeof detail.message === 'object' && detail.message !== null)
      ? (detail.message as { content?: unknown }).content
      : undefined;
    const message =
      (typeof detail?.detail === 'string' && detail.detail)
      || (typeof nested === 'string' && nested.trim() && nested)
      || (typeof detail?.error === 'string' && detail.error)
      || (typeof detail?.message === 'string' && detail.message)
      || `${failure} (${resp.status})`;
    const code = typeof detail?.error_code === 'string' ? detail.error_code : '';
    const offline = typeof detail?.offline === 'string' ? detail.offline : '';
    throw new NdjsonError(message, resp.status, code, offline);
  }
  if (!resp.body) {
    // CapacitorHttp (Android) hands back a finished body and no readable
    // stream. Treating that as a failure ("Jarvis could not answer (200)")
    // discarded answers the server had already sent - every fast path, and the
    // whole reply of a short turn.
    const text = (await resp.text()).trim();
    if (!text) return;
    try {
      onEvent(JSON.parse(text) as T);   // one finished object, as a fast path answers
      return;
    } catch {
      // not a single value: NDJSON, one object per line
    }
    for (const line of text.split('\n')) {
      const trimmed = line.trim();
      if (!trimmed) continue;
      try {
        onEvent(JSON.parse(trimmed) as T);
      } catch {
        // a line that is not JSON is a comment or a partial: skip it, as the stream path does
      }
    }
    return;
  }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let newline = buffer.indexOf('\n');
    while (newline >= 0) {
      const line = buffer.slice(0, newline).trim();
      buffer = buffer.slice(newline + 1);
      if (line) onEvent(JSON.parse(line) as T);
      newline = buffer.indexOf('\n');
    }
  }
  if (buffer.trim()) onEvent(JSON.parse(buffer) as T);
}

const mapUserPayload = (data: Partial<UserProfile>) => {
  const payload: Record<string, unknown> = { ...data };
  if ('full_name' in payload) {
    payload.display_name = payload.full_name;
    delete payload.full_name;
  }
  // The voice fingerprint is set by enrollment only; identity ignores it here.
  delete payload.voice_id;
  return payload;
};

/** The client defaults to JSON, which axios would apply to FormData too;
 *  multipart lets the browser add the boundary. Signing takes a few seconds. */
const VOICE_UPLOAD = { headers: { 'Content-Type': 'multipart/form-data' }, timeout: 120_000 };

/** A recording as multipart, named for its real container (Safari records MP4). */
function voiceForm(audio: Blob): FormData {
  const form = new FormData();
  form.append('file', audio, audio.type.includes('mp4') ? 'voice.m4a' : 'voice.webm');
  return form;
}

/** A list endpoint's records, whether it answers with the list itself or
 *  wraps it as `{ [key]: [...] }`. */
function listOf(data: unknown, key: string): Record<string, unknown>[] {
  const list = Array.isArray(data) ? data : (data as Record<string, unknown> | null)?.[key];
  return Array.isArray(list) ? (list as Record<string, unknown>[]) : [];
}

const normalizeWorkspaces = (data: WorkspaceListResponse): Workspace[] => {
  if (Array.isArray(data)) {
    return data;
  }
  if (Array.isArray(data?.workspaces)) {
    return data.workspaces;
  }
  return [];
};

/**
 * "all" is the UI's stand-in for "let the server work out who is asking", so it
 * must never be sent through as a literal username -- that would look up a user
 * named "all". This check was previously repeated at a dozen call sites, which
 * is a dozen chances to forget it on the next one.
 */
export function resolveUserId(userId?: string): string | undefined {
  if (!userId || userId === 'all') return undefined;
  return userId;
}

/** Adds `user_id` to a query/param bag only when we actually have a user. */
function withUserParam(target: URLSearchParams, userId?: string): void {
  const resolved = resolveUserId(userId);
  if (resolved) target.set('user_id', resolved);
}

/** Settings > Weather as the identity service reports it (docs/WEATHER.md). */
function myWeather(data: Partial<MyWeatherPrefs> | undefined): MyWeatherPrefs {
  return {
    location: data?.location ?? null,
    units: data?.units ?? null,
    follow: data?.follow === true,
    live: data?.live === true,
    notifications: data?.notifications,
    outlook_time: data?.outlook_time,
    reminders: data?.reminders ?? [],
  };
}

/** Someone on the Skylight chore chart (a chore is assigned by their label). */
export interface SkylightMember { id: string; label: string; color: string | null }

/** A chore to add (docs/ACHIEVEMENTS.md, "Managing chores"). */
export interface NewChore {
  title: string;
  assignees: string[];
  date?: string;
  time?: string;
  /** once, daily, weekdays, weekends, weekly, "mon, wed" or an RRULE. */
  repeat?: string;
  until?: string;
  stars?: number;
  emoji?: string;
  note?: string;
}

/** Skylight routes answer 200 with `status: FAILURE` and a message when Skylight refuses. */
function skylightOk<T extends { status?: string; message?: string }>(data: T): T {
  if (data?.status !== 'SUCCESS') throw new Error(data?.message || 'Skylight did not accept that');
  return data;
}

/** How far the copying of the old Nextcloud Talk chats is: numbers and reasons only. */
export interface OldChatsCopy {
  running: boolean;
  started_at?: number;
  rooms_found?: number;
  rooms_done?: number;
  messages?: number;
  files?: number;
  skipped?: Record<string, number>;
  error?: string;
}

export const apiClient = axios.create({
  baseURL: getBaseUrl(),
  headers: {
    'Content-Type': 'application/json',
  },
  timeout: 15000,
});

apiClient.interceptors.request.use((config) => {
  if (Capacitor.isNativePlatform()) {
    const serverUrl = storageGetSync('jarvis_server_url');
    if (serverUrl) {
      config.baseURL = serverUrl;
    }
    console.log('[API] baseURL:', config.baseURL, 'url:', config.url, 'method:', config.method);
  }
  const token = storageGetSync('jarvis_api_key');
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  config.headers['X-Device-Hint'] = deviceHint();
  // In the Android app a binary download must come through the native plugin as bytes
  // (see lib/nativeBinary.ts); the WebView's own requests hand it back as corrupted text.
  if (wantsNativeBinary(config)) {
    config.adapter = nativeBinaryAdapter;
  }

  return config;
});

/**
 * Whether a failed request may be replayed.
 *
 * Only idempotent requests are safe to repeat. A proxy that gives up before a
 * slow endpoint answers (the public nginx cuts off at its default 60s) returns
 * 504, and retrying a POST there starts a second copy of the same side effect:
 * two drawing edits, two sent messages. GET/HEAD/OPTIONS can be repeated
 * without that. Kept separate from the interceptor so the rule is testable.
 */
export function isRetryableRequest(
  method: string | undefined,
  status: number | undefined,
  code: string | undefined,
): boolean {
  const verb = (method || 'GET').toUpperCase();
  if (!['GET', 'HEAD', 'OPTIONS'].includes(verb)) return false;
  return Boolean(
    (status && [408, 503, 504].includes(status)) ||
      (code && CONNECTIVITY_CODES.includes(code)),
  );
}

/** axios codes for a request that never got an answer: timed out, refused, no network. */
const CONNECTIVITY_CODES = ['ECONNABORTED', 'ERR_NETWORK', 'ECONNREFUSED', 'ENOTFOUND'];

/** Whether a failure means the server was not reached (or did not answer in time). */
export function isUnreachableFailure(status: number | undefined, code: string | undefined): boolean {
  return Boolean((status && [502, 503, 504].includes(status)) || (code && CONNECTIVITY_CODES.includes(code)));
}

/** Retries for an idempotent request; more while Jarvis is updating, which takes up to a minute. */
export const RETRY_LIMIT = 3;
export const RETRY_LIMIT_WHILE_UPDATING = 8;

export function retryLimit(updating: boolean): number {
  return updating ? RETRY_LIMIT_WHILE_UPDATING : RETRY_LIMIT;
}

/** Wait before retry `attempt` (0-based): 1s, 2s, 4s, then 8s at most, plus up to 1s of jitter. */
export function retryDelayMs(attempt: number, random: () => number = Math.random): number {
  return Math.min(2 ** attempt * 1000, 8000) + random() * 1000;
}

/**
 * Whether retry `attempt` (0-based) shows the "Reconnecting" toast.
 *
 * Never while Jarvis is updating: the update banner already says so, and a
 * deploy made every open page shout "Reconnecting to Gateway" at once. Never on
 * the first retry either: one slow answer that a retry fixes is not a
 * connection problem worth telling a person about.
 */
export function shouldShowReconnecting(attempt: number, updating: boolean): boolean {
  return !updating && attempt >= 1;
}

/** What a request that could not reach the server tells the person. */
export function unreachableMessage(target: string, updating: boolean): string {
  return updating
    ? 'Jarvis is updating, so that did not go through. Try again in a minute.'
    : `Cannot reach ${target}. Check your network or that the service is running.`;
}

/** Whether a deploy is under way, asked only after a request failed to reach the server. */
async function deployUnderwayNow(): Promise<boolean> {
  try {
    const { deployUnderway } = await import('../lib/deployStatus');
    return await deployUnderway();
  } catch {
    return false;
  }
}

export type ImageEditResult = {
  status: string;
  data?: Array<{ url?: string; b64_json?: string }>;
  message?: string;
  model?: string;
  job_id?: string;
};

export type VideoLoraDetail = {
  name: string;
  label?: string;
  about?: string;
  strength?: number | null;
  words?: string;
};

export type VideoJobResult = {
  status: string;
  job_id?: string;
  data?: Array<{ b64_json?: string }>;
  mime?: string;
  model?: string;
  message?: string;
  lora?: string[];
  lora_details?: VideoLoraDetail[];
  warnings?: string[];
};

function isNotFound(error: unknown): boolean {
  return (error as { response?: { status?: number } } | null)?.response?.status === 404;
}

function abortedError(): Error {
  const error = new Error('Image edit cancelled');
  error.name = 'AbortError';
  return error;
}

/**
 * Poll an image-edit job until it finishes.
 *
 * The edit runs on a CPU-offloaded model for minutes, so the request that
 * starts it returns at once and this loop asks for its state. The delay backs
 * off from 2s to 10s to keep a long edit from making hundreds of requests.
 * Extracted with injectable sleep/clock so the polling rules are testable.
 */
export async function waitForImageEdit(
  fetchJob: (jobId: string) => Promise<ImageEditResult>,
  jobId: string,
  options: {
    signal?: AbortSignal;
    timeoutMs?: number;
    initialDelayMs?: number;
    maxDelayMs?: number;
    sleep?: (ms: number) => Promise<void>;
    now?: () => number;
  } = {},
): Promise<ImageEditResult> {
  const timeoutMs = options.timeoutMs ?? 1_500_000;
  const sleep = options.sleep ?? ((ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms)));
  const now = options.now ?? (() => Date.now());
  const maxDelayMs = options.maxDelayMs ?? 10_000;
  const deadline = now() + timeoutMs;
  let delay = options.initialDelayMs ?? 2_000;

  while (now() < deadline) {
    if (options.signal?.aborted) throw abortedError();
    await sleep(delay);
    if (options.signal?.aborted) throw abortedError();
    let job: ImageEditResult;
    try {
      job = await fetchJob(jobId);
    } catch (error) {
      if (isNotFound(error)) {
        return {
          status: 'FAILURE',
          message: 'The image edit was interrupted by a server restart. Please try again.',
        };
      }
      throw error;
    }
    if (job.status === 'SUCCESS' || job.status === 'FAILURE' || job.status === 'ERROR') return job;
    delay = Math.min(Math.round(delay * 1.5), maxDelayMs);
  }
  return { status: 'FAILURE', message: 'The image edit did not finish in time. Please try again.' };
}

function newImageEditRequestId(): string {
  if (typeof globalThis.crypto?.randomUUID === 'function') return globalThis.crypto.randomUUID();
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

function abortedVideoError(): Error {
  const error = new Error('Video job cancelled');
  error.name = 'AbortError';
  return error;
}

/**
 * Poll a video/GIF job until it finishes.
 *
 * Short clips still take minutes on the CPU-offloaded backend, so the request
 * that starts one returns at once and this loop asks for its state. Mirrors
 * waitForImageEdit: injectable sleep/clock, backoff from 2s to 10s.
 */
export async function waitForVideoJob(
  fetchJob: (jobId: string) => Promise<VideoJobResult>,
  jobId: string,
  options: {
    signal?: AbortSignal;
    timeoutMs?: number;
    initialDelayMs?: number;
    maxDelayMs?: number;
    sleep?: (ms: number) => Promise<void>;
    now?: () => number;
  } = {},
): Promise<VideoJobResult> {
  const timeoutMs = options.timeoutMs ?? 3_300_000;
  const sleep = options.sleep ?? ((ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms)));
  const now = options.now ?? (() => Date.now());
  const maxDelayMs = options.maxDelayMs ?? 10_000;
  const deadline = now() + timeoutMs;
  let delay = options.initialDelayMs ?? 2_000;

  while (now() < deadline) {
    if (options.signal?.aborted) throw abortedVideoError();
    await sleep(delay);
    if (options.signal?.aborted) throw abortedVideoError();
    let job: VideoJobResult;
    try {
      job = await fetchJob(jobId);
    } catch (error) {
      if (isNotFound(error)) {
        return {
          status: 'FAILURE',
          message: 'The video job was interrupted by a server restart. Please try again.',
        };
      }
      throw error;
    }
    if (job.status === 'SUCCESS' || job.status === 'FAILURE' || job.status === 'ERROR') return job;
    delay = Math.min(Math.round(delay * 1.5), maxDelayMs);
  }
  return { status: 'FAILURE', message: 'The video job did not finish in time. Please try again.' };
}

function newVideoRequestId(): string {
  if (typeof globalThis.crypto?.randomUUID === 'function') return globalThis.crypto.randomUUID();
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

async function fetchImageEditJob(jobId: string): Promise<ImageEditResult> {
  const resp = await apiClient.get(`/api/images/edit/jobs/${encodeURIComponent(jobId)}`, { timeout: 15_000 });
  return resp.data;
}

async function fetchVideoJob(jobId: string): Promise<VideoJobResult> {
  const resp = await apiClient.get(`/api/videos/jobs/${encodeURIComponent(jobId)}`, { timeout: 15_000 });
  return resp.data;
}

let isLoggingOut = false;

/** Tests only: a 401 tears the session down once per page load; let the next test see it again. */
export function resetSignOutLatchForTests(): void {
  isLoggingOut = false;
}
let lastConnectivityToast = 0;
// "Reconnected successfully!" needs the same throttle as the error toast. On a
// page with several polling queries, each request retries independently, so
// without this the same recovery is announced once per in-flight request.
let lastReconnectToast = 0;

/** How long a recovery announcement stays suppressed after the first one. */
export const RECONNECT_TOAST_WINDOW_MS = 15000;

/**
 * Whether a recovered connection is worth announcing.
 *
 * Extracted so the throttle can be tested directly. Driving it through axios's
 * interceptor machinery would mean mocking a callable default export, a
 * captured rejection handler and fake backoff timers -- a lot of harness to
 * assert one comparison.
 */
export function shouldAnnounceReconnect(
  now: number,
  lastAnnounced: number,
  windowMs: number = RECONNECT_TOAST_WINDOW_MS,
): boolean {
  return now - lastAnnounced > windowMs;
}
let lastFailedTarget = 'Jarvis server';

// Derive a human-friendly description of which service/endpoint failed so the
// reconnect toast can tell the user what is actually unreachable.
/** The service a request path belongs to, as people should read it. */
export function serviceForPath(path: string): string {
  if (path.startsWith('/api/media') || path.startsWith('/execute/media') || path.startsWith('/execute/audiobookshelf')) return 'Media service';
  if (path.startsWith('/api/execute') || path.startsWith('/execute/')) return 'Execution service';
  if (path.startsWith('/api/auth') || path.startsWith('/api/users')) return 'Identity service';
  if (path.includes('ma-jsonrpc') || path.includes('sendspin')) return 'Music Assistant';
  if (path.startsWith('/api/')) return 'Gateway';
  return 'Jarvis server';
}

function describeFailedTarget(config: AxiosRequestConfig | undefined, status?: number, code?: string): string {
  const method = (config?.method || 'GET').toString().toUpperCase();
  const path: string = config?.url?.toString() || '(unknown endpoint)';
  const service = serviceForPath(path);

  const detail = status ? ` (HTTP ${status})` : code ? ` (${code})` : '';
  const target = `${service}${detail} (${method} ${path})`;
  lastFailedTarget = target;
  return target;
}

/**
 * Re-throw an upstream failure carrying the server's own explanation.
 *
 * The response interceptor rejects the raw axios error, whose `message` is
 * only ever "Request failed with status code 400"; it drops the `detail` the
 * service actually sent. That is fine for connectivity noise but not for a
 * refusal an operator has to act on ("Unknown username(s) in the permit list:
 * alise"), so anything a human is expected to read goes through here rather
 * than being flattened into a status code.
 */
export function rethrowWithServerDetail(error: unknown, fallback: string): never {
  const data = (error as { response?: { data?: { detail?: unknown } } } | null)?.response?.data;
  const detail = data?.detail;
  const message = typeof detail === 'string' && detail.trim()
    ? detail
    : (Array.isArray(detail) && detail.length && typeof detail[0]?.msg === 'string' ? detail[0].msg : null)
    ?? fallback;
  throw new Error(message);
}

/** The server's own words for a failed response, or null when it gave none. */
export function serverMessage(data: unknown): string | null {
  const body = data as { detail?: unknown; message?: unknown } | null | undefined;
  const detail = body?.detail;
  if (typeof detail === 'string' && detail.trim()) return detail;
  // FastAPI's validation errors arrive as an array of {loc, msg, type}.
  if (Array.isArray(detail) && typeof detail[0]?.msg === 'string') return detail[0].msg;
  if (typeof body?.message === 'string' && body.message.trim()) return body.message;
  // A failed chat turn carries its sentence in `error` (the reply itself is an object).
  const err = (body as { error?: unknown } | null | undefined)?.error;
  if (typeof err === 'string' && err.trim()) return err;
  return null;
}

apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const isAxiosError = axios.isAxiosError(error);
    const config = error.config;
    // A request for a file gets its refusal as a file too: read the server's words out of it.
    if (error.response?.data instanceof Blob && error.response.data.size < 100_000) {
      try { error.response.data = JSON.parse(await error.response.data.text()); } catch { /* not in words */ }
    }

    // Check if error is retryable
    const status = error.response?.status;
    const code = error.code;
    const silent = config?.silent === true;
    // The gateway says when a backend is known to be offline (the local AI's
    // computer is off): retrying or "reconnecting" cannot help, it already
    // answered in plain words.
    const knownOffline = Boolean((error.response?.data as { offline?: unknown } | undefined)?.offline);
    const isRetryable = !silent && !knownOffline && isAxiosError && isRetryableRequest(config?.method, status, code);
    // A deploy restarts the gateway for 15-25 s and Caddy holds requests
    // meanwhile, so they time out here. Asked only when the server was not
    // reached, and never for a background (silent) call such as the deploy
    // flag itself.
    const updating = !silent && !knownOffline && isAxiosError && isUnreachableFailure(status, code)
      ? await deployUnderwayNow()
      : false;

    if (config && isRetryable) {
      const currentRetry = config.__retryCount || 0;
      const limit = retryLimit(updating);
      if (currentRetry < limit) {
        config.__retryCount = currentRetry + 1;

        const toastId = 'api-reconnecting';
        const { toast: t } = await import('react-hot-toast');
        const target = describeFailedTarget(config, status, code);
        if (shouldShowReconnecting(currentRetry, updating)) {
          config.__announced = true;
          t.loading(`Reconnecting to ${target} (attempt ${currentRetry + 1}/${limit})...`, {
            id: toastId,
            style: {
              background: 'rgba(59, 130, 246, 0.2)',
              color: '#93c5fd',
              border: '1px solid rgba(59, 130, 246, 0.3)',
              fontSize: '12px',
            },
          });
        }

        await new Promise((resolve) => setTimeout(resolve, retryDelayMs(currentRetry)));

        try {
          const res = await apiClient(config);
          if (!config.__announced) return res;
          t.dismiss(toastId);
          // Announce recovery once per outage, not once per request. A page
          // with several polling queries has many in flight, and they all
          // succeed within the same second.
          const now = Date.now();
          if (shouldAnnounceReconnect(now, lastReconnectToast)) {
            lastReconnectToast = now;
            t.success('Reconnected successfully!', {
              id: toastId,
              duration: 2000,
              style: {
                background: 'rgba(16, 185, 129, 0.2)',
                color: '#a7f3d0',
                border: '1px solid rgba(16, 185, 129, 0.3)',
                fontSize: '12px',
              },
            });
          }
          return res;
        } catch (retryErr) {
          // Pass the error down to the next retry or final error handler
          return Promise.reject(retryErr);
        }
      } else {
        // Exceeded retries, dismiss the loading toast
        const { toast: t } = await import('react-hot-toast');
        t.dismiss('api-reconnecting');
      }
    }

    // Connectivity error toast check (throttled, now on ALL platforms)
    const isConnectivityError = isAxiosError && (
      code === 'ECONNABORTED' ||
      code === 'ENOTFOUND' ||
      code === 'ECONNREFUSED' ||
      code === 'ERR_NETWORK'
    );

    if (isConnectivityError && !silent) {
      const now = Date.now();
      if (now - lastConnectivityToast > 15000) {
        lastConnectivityToast = now;
        const { toast: t } = await import('react-hot-toast');
        t.error(unreachableMessage(lastFailedTarget, updating), {
          duration: 8000,
          style: {
            background: 'rgba(239, 68, 68, 0.2)',
            color: '#fca5a5',
            border: '1px solid rgba(239, 68, 68, 0.3)',
            fontSize: '12px',
          },
        });
      }
    }

    // Callers all over the app show `error.message`, and left alone that reads
    // "Request failed with status code 500". The server usually said something
    // useful, so put its words on the error once, here, where every request
    // passes.
    if (isAxiosError && error.response) {
      const message = serverMessage(error.response.data);
      if (message) error.message = message;
    }

    console.error('[API] Response error:', error.message, error.config?.baseURL, error.config?.url);
    if (error.response?.status === 401 && !isLoggingOut) {
      const isLoginRequest = error.config?.url?.includes('/api/auth/login');
      // Pre-auth/optional calls (e.g. the site theme preference, which loads
      // before AuthProvider resolves) are allowed to 401 without tearing down
      // the session; otherwise the app bounces to /login on every start.
      const isOptional = error.config?.skipAuthRedirect === true;
      // Only identity's or the gateway's own refusal of the key this request
      // carried signs the device out (code sign_in_reset or api_key_invalid).
      // A route that passes an upstream service's 401 through says nothing
      // about our key, and must not sign the family out at random.
      if (!isLoginRequest && !isOptional && carriedKey(error) && isKeyRefusal(error)) {
        isLoggingOut = true;
        // Say why on the login page: a reset sign-in reads differently from a
        // key that simply stopped working.
        recordSignOutReason(signOutReasonFor(error));
        const { storageRemove } = await import('../lib/storage');
        // storageRemove also clears the native TokenBridge copy, so the
        // background services stop sending the refused key.
        await storageRemove('jarvis_api_key');
        await storageRemove('jarvis_user');
        window.location.href = '/login';
      }
    }
    return Promise.reject(error);
  },
);

/** One optional integration's switch: off means Jarvis never contacts it. */
export interface IntegrationSwitch {
  enabled: boolean;
}

/** ``GET /api/integrations/status``: each optional home integration and whether it is on. */
export interface IntegrationsStatus {
  homehub: IntegrationSwitch;
  home_assistant: IntegrationSwitch;
}

/** Most trips a single request returns (geo caps it too). */
export const TRIPS_FETCH_LIMIT = 500;

type MemoryPhotoRef = Pick<MemoryPhoto, 'source' | 'id'>;

/** Some browsers do not know a phone's picture formats and leave the type empty. */
function pictureType(file: File): string {
  const end = file.name.split('.').pop()?.toLowerCase() ?? '';
  return file.type || ({ heic: 'image/heic', heif: 'image/heif', avif: 'image/avif', mp4: 'video/mp4', mov: 'video/quicktime', webm: 'video/webm', '3gp': 'video/3gpp' }[end] ?? 'image/jpeg');
}

export const api = {
  async login(username: string, password: string): Promise<{ api_key: string; username: string; is_admin: boolean }> {
    const resp = await apiClient.post('/api/auth/login', { username, password });
    return resp.data;
  },

  /** Voices anyone may choose for themselves, and Jarvis's own (the default). */
  async getTtsVoices(): Promise<TtsVoices> {
    const resp = await apiClient.get('/api/tts/voices');
    return resp.data;
  },

  /** A short sample in ``voice`` (none: Jarvis's own), as a playable data URL. */
  async ttsSample(voice: string | null): Promise<string> {
    const resp = await apiClient.post('/api/tts/sample', { voice: voice || '' }, { timeout: 60_000 });
    return `data:${resp.data.mime_type || 'audio/wav'};base64,${resp.data.audio_base64}`;
  },

  /** Choose the voice Jarvis uses with me; null goes back to Jarvis's own. */
  async setMyVoice(voice: string | null): Promise<UserProfile> {
    const body = voice ? { preferred_tts_voice: voice } : { clear_fields: ['preferred_tts_voice'] };
    const resp = await apiClient.patch('/api/users/me', body);
    return normalizeUser(resp.data);
  },

  async getMe(): Promise<UserProfile> {
    const resp = await apiClient.get('/api/users/me');
    return normalizeUser(resp.data);
  },

  async discoverUsers(): Promise<{ users: DiscoveredUser[]; warnings: string[]; errors: string[] }> {
    const resp = await apiClient.get('/api/auth/discover');
    return resp.data;
  },

  async setUpServiceToken(
    username: string,
    service: 'home_assistant' | 'nextcloud' | 'audiobookshelf',
    password?: string,
    source_username?: string,
  ): Promise<{ success: boolean; username: string; service: string; message: string; detail?: string }> {
    const resp = await apiClient.post(`/api/users/${username}/service-token`, {
      service,
      password,
      source_username,
    });
    return resp.data;
  },

  /**
   * Every account. Test accounts are left out unless ``includeTestAccounts``:
   * only the admin user lists ask for them, and they show them with a badge.
   */
  async getUsers(options: { includeTestAccounts?: boolean } = {}): Promise<UserProfile[]> {
    const resp = await apiClient.get('/api/users', options.includeTestAccounts ? { params: { include_test_accounts: true } } : undefined);
    return (resp.data ?? []).map(normalizeUser);
  },

  /** What "Sign everyone out and reset keys" would touch (admin). */
  async getSignInResetPreview(): Promise<SignInResetPreview> {
    const resp = await apiClient.get('/api/users/security/sign-in-reset');
    return resp.data;
  },

  /**
   * Revoke and regenerate sign-in keys: everyone's, or one person's when
   * ``username`` is given (admin). The server refuses without ``confirm: "RESET"``.
   */
  async resetSignIn(username?: string): Promise<SignInResetResult> {
    const body = username ? { confirm: 'RESET', username } : { confirm: 'RESET' };
    const resp = await apiClient.post('/api/users/security/sign-in-reset', body);
    return resp.data;
  },

  /** The last sign-in reset's report, or null when there has been none (admin). */
  async getLastSignInReset(): Promise<SignInResetResult | null> {
    const resp = await apiClient.get('/api/users/security/sign-in-reset/last');
    return resp.data ?? null;
  },

  async createUser(data: Partial<UserProfile> & { username: string }): Promise<UserProfile> {
    const resp = await apiClient.post('/api/users', mapUserPayload(data));
    return normalizeUser(resp.data);
  },

  async updateUser(username: string, data: Partial<UserProfile>): Promise<UserProfile> {
    const resp = await apiClient.patch(`/api/users/${username}`, mapUserPayload(data));
    return normalizeUser(resp.data);
  },

  async deleteUser(username: string): Promise<{ status?: string; success?: boolean }> {
    const resp = await apiClient.delete(`/api/users/${username}`);
    return resp.data;
  },

  /** The household's service URLs (system config first), to prefill login forms. No secrets. */
  async getServiceDefaults(): Promise<{ urls: Record<string, string | null>; source: Record<string, string> }> {
    const resp = await apiClient.get('/api/users/service-defaults');
    const { source = {}, ...urls } = (resp.data ?? {}) as Record<string, unknown> & { source?: Record<string, string> };
    return { urls: urls as Record<string, string | null>, source };
  },

  /** A saved credential's value, for a password field's eye. Owner or admin; audited. */
  async revealCredential(username: string, field: string): Promise<string> {
    const resp = await apiClient.post(`/api/users/${encodeURIComponent(username)}/reveal`, { field });
    return String(resp.data?.value ?? '');
  },

  /** Account audit trail (admin): who changed which account fields, never values. */
  async getAccountAudit(params: { target?: string; actor?: string; action?: string; limit?: number } = {}): Promise<AccountAuditEvent[]> {
    const query = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => v !== undefined && v !== '' && query.set(k, String(v)));
    const resp = await apiClient.get(`/api/admin/audit?${query.toString()}`);
    return resp.data?.events ?? [];
  },

  async getMyAccountAudit(): Promise<AccountAuditEvent[]> {
    const resp = await apiClient.get('/api/users/me/audit');
    return resp.data?.events ?? [];
  },

  async chooseAvatar(preset: string): Promise<UserProfile> {
    const resp = await apiClient.put('/api/users/me/avatar', { preset });
    return normalizeUser(resp.data);
  },

  /**
   * Save a profile photo. ``extra.original_url`` and ``extra.crop`` keep the
   * photo it was cut from and where, so it can be moved later; a crop alone
   * re-cuts the original already kept.
   */
  async uploadAvatar(
    dataUrl: string,
    extra?: { original_url?: string; crop?: { x: number; y: number; zoom: number } },
  ): Promise<UserProfile> {
    const resp = await apiClient.post('/api/users/me/avatar/image', { data_url: dataUrl, ...extra });
    return normalizeUser(resp.data);
  },

  /** Your uploaded photo's original and crop, to move or zoom it. */
  async getAvatarSource(): Promise<{ original_url: string; crop: { x: number; y: number; zoom: number } | null; kept_original: boolean }> {
    return (await apiClient.get('/api/users/me/avatar/source')).data;
  },

  async removeAvatar(): Promise<UserProfile> {
    const resp = await apiClient.delete('/api/users/me/avatar');
    return normalizeUser(resp.data);
  },

  /** A family member's uploaded picture, fetched with the user's credentials. */
  async getAvatarImage(username: string, version?: string | null): Promise<Blob> {
    // The version rides in the URL. The picture route sets a day-long browser
    // cache and its URL carries no version, so without this a new photo would
    // keep being served from the browser's cache long after it changed.
    const resp = await apiClient.get(`/api/users/${encodeURIComponent(username)}/avatar/image`, {
      params: version ? { v: version } : undefined,
      responseType: 'blob',
    });
    return resp.data;
  },

  async updateProfile(data: Partial<UserProfile>): Promise<UserProfile> {
    const resp = await apiClient.patch('/api/users/me', mapUserPayload(data));
    return normalizeUser(resp.data);
  },

  /** Which shared (system default) services this user may borrow. */
  async getCredentialShares(username: string): Promise<CredentialShares> {
    const resp = await apiClient.get(`/api/users/${username}/credential-shares`);
    return resp.data;
  },

  /** Grant/revoke shared services. Identity allows admins only. */
  async putCredentialShares(
    username: string,
    services: ShareableService[],
    note?: string,
  ): Promise<CredentialShares> {
    const resp = await apiClient.put(`/api/users/${username}/credential-shares`, {
      services,
      note: note ?? null,
    });
    return resp.data;
  },

  /** Set another user's persona (parent managing child). */
  async putPersona(username: string, persona: string): Promise<PersonaResponse> {
    const resp = await apiClient.put(`/api/users/${username}/persona`, { persona });
    return resp.data;
  },

  /** Set another user's reading level (parent managing child or self). Pass null to clear. */
  async putReadingLevel(username: string, readingLevel: string | null): Promise<ReadingLevelResponse> {
    const resp = await apiClient.put(`/api/users/${username}/reading-level`, { reading_level: readingLevel });
    return resp.data;
  },

  // Admin > Network: the router monitor (docs/NETWORK.md).
  async getNetworkStatus(): Promise<NetworkStatus> {
    return (await apiClient.get('/api/network/status')).data;
  },
  async checkNetwork(): Promise<NetworkStatus> {
    return (await apiClient.post('/api/network/check', {}, { timeout: 60_000 })).data;
  },
  async saveRouterSettings(body: { url: string; username: string; password?: string }): Promise<NetworkStatus> {
    return (await apiClient.put('/api/network/settings', body, { timeout: 60_000 })).data;
  },
  async getRouterLog(params: { limit?: number; level?: string; q?: string } = {}): Promise<{ lines: RouterLogLine[] }> {
    return (await apiClient.get('/api/network/log', { params })).data;
  },
  async getNetworkUsage(hours: number): Promise<NetworkUsage> {
    return (await apiClient.get('/api/network/usage', { params: { hours } })).data;
  },
  async getInternetOutages(days = 30): Promise<{ days: number; outages: InternetOutage[] }> {
    return (await apiClient.get('/api/network/outages', { params: { days } })).data;
  },
  /** Every device Jarvis keeps a record for, with the monitor's live IP and online flag. */
  async getNetworkDevices(): Promise<{ devices: NetworkDevice[] }> {
    return (await apiClient.get('/api/network/devices')).data;
  },
  /** Send only the fields the admin actually changed; '' returns a field to detection. */
  async updateNetworkDevice(mac: string, fields: NetworkDeviceFields): Promise<{ status: string }> {
    return (await apiClient.put(`/api/network/devices/${encodeURIComponent(mac)}`, fields)).data;
  },
  async forgetNetworkDevice(mac: string): Promise<{ status: string }> {
    return (await apiClient.delete(`/api/network/devices/${encodeURIComponent(mac)}`)).data;
  },
  /** Admin > Network: dry-run a proposed OpenWrt config (diff + safety guard; nothing is applied). */
  async previewOpenWrtChanges(body: {
    router?: string;
    current?: Record<string, string>;
    proposed: Record<string, string>;
  }): Promise<OpenWrtPreviewResult> {
    return (await apiClient.post('/api/network/openwrt/preview', body)).data;
  },
  async getUserTheme(): Promise<{ theme_id: string; packs: unknown[] }> {
    // Runs before/independently of auth, so a 401 must not log the user out.
    const resp = await apiClient.get('/api/users/me/theme', { skipAuthRedirect: true });
    return resp.data;
  },

  async updateUserTheme(body: {
    theme_id?: string;
    packs?: unknown[];
  }): Promise<{ status: string; theme_id: string; packs: unknown[] }> {
    const resp = await apiClient.put('/api/users/me/theme', body);
    return resp.data;
  },

  /** Whether the caller has paused location sharing (adults only may). */
  async getLocationPause(): Promise<{ paused: boolean; until: number | null; allowed: boolean }> {
    const resp = await apiClient.get('/api/users/me/location-pause');
    return resp.data;
  },

  /** Pause location sharing for ``minutes``, or until turned back on (null). */
  async setLocationPause(minutes: number | null): Promise<{ paused: boolean; until: number | null }> {
    const resp = await apiClient.put('/api/users/me/location-pause', { minutes });
    return resp.data;
  },

  async clearLocationPause(): Promise<{ paused: boolean }> {
    const resp = await apiClient.delete('/api/users/me/location-pause');
    return resp.data;
  },

  async getActivitySharing(): Promise<{
    enabled: boolean;
    audience: 'circle' | 'users';
    user_ids: string[];
    share: string[];
    /** child/teen: circle sharing is mandatory and the toggle is disabled. */
    sharing_locked?: boolean;
  }> {
    const resp = await apiClient.get('/api/users/me/activity-sharing');
    return resp.data;
  },

  /**
   * Accounts an activity-sharing grant may name.
   *
   * Deliberately NOT `getUsers()`: that route is admin-only, so using it here
   * left every non-admin with an empty picker and "Everyone" as their only
   * choice. This returns username + display name and nothing else.
   */
  /** One person's profile stats as the caller may see them (docs/PROFILE_STATS.md). */
  async getProfileStats(username: string, fresh = false): Promise<ProfileStats> {
    const resp = await apiClient.get(`/api/profile/stats/${encodeURIComponent(username || 'me')}`, { params: fresh ? { fresh: 1 } : undefined });
    return resp.data;
  },

  /** Admin > People: one person's stats without the opt-in (admins only, refused on the server otherwise). */
  async getAdminPersonStats(username: string, fresh = false): Promise<AdminPersonStats> {
    const resp = await apiClient.get(`/api/profile/admin/${encodeURIComponent(username)}`, { params: fresh ? { fresh: 1 } : undefined });
    return resp.data;
  },

  /** The caller's own sharing choice, with the switches other areas already have. */
  async getProfileSharing(): Promise<SharingState> {
    const resp = await apiClient.get('/api/profile/sharing');
    return resp.data;
  },

  async setProfileSharing(areas: ShareArea[]): Promise<SharingState> {
    const resp = await apiClient.put('/api/profile/sharing', { areas });
    return resp.data;
  },

  /** Everyone in the household with their chat picture and Talk account. */
  async getFamilyDirectory(): Promise<FamilyMember[]> {
    const resp = await apiClient.get('/api/users/family-directory');
    return resp.data;
  },

  async getSharingRecipients(): Promise<ShareRecipient[]> {
    const resp = await apiClient.get('/api/users/sharing-recipients');
    return resp.data ?? [];
  },

  /** One person's recent days of phone usage (newest first); parents' or their own. */
  async getUsage(username: string, days = 7): Promise<{ status: string; days: UsageDay[] }> {
    const resp = await apiClient.get(`/api/usage/${encodeURIComponent(username)}`, { params: { days } });
    return resp.data;
  },

  /** What the caller does most inside Jarvis (Phase 10), from their own feed. */
  async getJarvisUse(days = 7): Promise<{ status: string; use: JarvisUse }> {
    const resp = await apiClient.get('/api/activity/use', { params: { days } });
    return resp.data;
  },

  /**
   * Time left today and whether the phone should be locked (the member or their parents).
   * A phone that names itself (`deviceKey`) also gets its own offline schedule
   * snapshot (`offline_schedule`) back; a page view without it never does.
   */
  async getScreenTimeStatus(username: string, deviceKey?: string): Promise<ScreenTimeStatus> {
    const query = deviceKey ? `?device_key=${encodeURIComponent(deviceKey)}` : '';
    const resp = await apiClient.get(`/api/screen-time/${encodeURIComponent(username)}/status${query}`);
    return resp.data;
  },

  /** The phone reports Jarvis's protection being switched off; the parents hear. */
  async reportGuardTamper(event: 'admin_disabled' | 'guard_disabled' | 'guard_missing' | 'uninstall_attempt'): Promise<void> {
    await apiClient.post('/api/guard/tamper', { event });
  },

  async setScreenRules(username: string, rules: ScreenRules): Promise<{ rules: ScreenRules }> {
    const resp = await apiClient.put(`/api/screen-time/${encodeURIComponent(username)}/rules`, rules);
    return resp.data;
  },

  /** `{}` pauses until lifted, `{ until }` for a while, `{ resume: true }` lifts it. */
  async pauseScreenTime(username: string, body: { until?: string; resume?: boolean }): Promise<{ rules: ScreenRules }> {
    const resp = await apiClient.post(`/api/screen-time/${encodeURIComponent(username)}/pause`, body);
    return resp.data;
  },

  async giveScreenTimeBonus(username: string, minutes: number): Promise<{ request: ScreenTimeRequest }> {
    const resp = await apiClient.post(`/api/screen-time/${encodeURIComponent(username)}/bonus`, { minutes });
    return resp.data;
  },

  async getScreenTimeRequests(status: 'pending' | 'granted' | 'declined' = 'pending'): Promise<{ requests: ScreenTimeRequest[] }> {
    const resp = await apiClient.get('/api/screen-time/requests', { params: { status } });
    return resp.data;
  },

  async askForScreenTime(minutes: number, note?: string): Promise<{ request: ScreenTimeRequest }> {
    const resp = await apiClient.post('/api/screen-time/requests', { minutes, note });
    return resp.data;
  },

  async decideScreenTimeRequest(id: number, grant: boolean, minutes?: number): Promise<{ request: ScreenTimeRequest }> {
    const resp = await apiClient.post(`/api/screen-time/requests/${id}`, { grant, ...(minutes ? { minutes } : {}) });
    return resp.data;
  },

  /** Ticked-off chores waiting on a parent: the caller's own and their children's. */
  async getChoreChecks(status: 'pending' | 'approved' | 'declined' = 'pending'): Promise<{ checks: ChoreCheck[] }> {
    const resp = await apiClient.get('/api/screen-time/chore-checks', { params: { status } });
    return resp.data;
  },

  /** A parent says a chore was done right (it earns its minutes) or asks for a redo (it is unticked). */
  async decideChoreCheck(id: number, approve: boolean): Promise<{ check: ChoreCheck; unticked?: boolean }> {
    const resp = await apiClient.post(`/api/screen-time/chore-checks/${id}`, { approve });
    return resp.data;
  },

  /** Whether Spotify linking is set up here, and the caller's own link. */
  async getSpotifyStatus(): Promise<SpotifyStatus> {
    const resp = await apiClient.get('/api/spotify/status');
    return resp.data;
  },

  /** Where to send the browser to link the caller's Spotify. */
  async startSpotifyLink(): Promise<{ url: string }> {
    const resp = await apiClient.post('/api/spotify/link');
    return resp.data;
  },

  async unlinkSpotify(): Promise<{ linked: boolean }> {
    const resp = await apiClient.delete('/api/spotify/link');
    return resp.data;
  },

  /** Asking a parent first: the caller's own requests and their children's. */
  async getGuardRequests(status: 'pending' | 'approved' | 'denied' = 'pending'): Promise<{ requests: GuardRequest[] }> {
    const resp = await apiClient.get('/api/guard/requests', { params: { status } });
    return resp.data;
  },

  /** A child asks a parent first (the phone asks for new apps and permissions itself). */
  async askAParent(kind: GuardRequest['kind'], target: string, note?: string, label?: string): Promise<{ request: GuardRequest }> {
    const resp = await apiClient.post('/api/guard/requests', {
      kind,
      target,
      ...(note ? { note } : {}),
      ...(label ? { label } : {}),
    });
    return resp.data;
  },

  /** A parent answers; a site is allowed for `minutes` or `always`. */
  async decideGuardRequest(id: number, body: { approve: boolean; minutes?: number; always?: boolean }): Promise<{ request: GuardRequest }> {
    const resp = await apiClient.post(`/api/guard/requests/${id}`, body);
    return resp.data;
  },

  /** Locked devices asking a parent to unlock them: the caller's children's (and their own). */
  async getUnlockRequests(status: UnlockRequest['status'] = 'pending'): Promise<{ requests: UnlockRequest[] }> {
    const resp = await apiClient.get('/api/guard/unlock-requests', { params: { status } });
    return resp.data;
  },

  /** A parent answers an unlock request: approve for `minutes` (the minutes asked when left out), or deny. */
  async decideUnlockRequest(id: number, body: { approve: boolean; minutes?: number }): Promise<{ request: UnlockRequest }> {
    const resp = await apiClient.post(`/api/guard/unlock-requests/${id}`, body);
    return resp.data;
  },

  /** App vetting: a child's installed apps with their verdicts (their parents and admins only). */
  async getGuardianApps(username: string): Promise<GuardianApps> {
    const resp = await apiClient.get(`/api/guardian/apps/${encodeURIComponent(username)}`);
    return resp.data;
  },

  /** The age rule: a birth date, a rating limit other than the age's (null clears), unused days. */
  async putAppPolicy(
    username: string,
    body: { birth_date?: string | null; max_rating?: AppRating | null; unused_days?: number },
  ): Promise<AppPolicy> {
    const resp = await apiClient.put(`/api/guardian/apps/${encodeURIComponent(username)}/policy`, body);
    return resp.data;
  },

  /** A parent's choice for one app: always allow, always flag, or (null) the rules decide. */
  async putAppOverride(username: string, pkg: string, mode: 'allow' | 'flag' | null): Promise<AppPolicy> {
    const resp = await apiClient.put(`/api/guardian/apps/${encodeURIComponent(username)}/apps/${encodeURIComponent(pkg)}`, { mode });
    return resp.data;
  },

  /** "Reviewed, keep" a flagged app (its verdict's fingerprint) or a removal suggestion; `undo` takes it back. */
  async dismissApp(
    username: string,
    body: { package: string; kind: 'flag' | 'unused'; fingerprint?: string; undo?: boolean },
  ): Promise<AppPolicy> {
    const resp = await apiClient.post(`/api/guardian/apps/${encodeURIComponent(username)}/dismiss`, body);
    return resp.data;
  },

  /** Block or unblock an app on every device, or queue / cancel its removal (device-owner devices only). */
  async appAction(username: string, pkg: string, action: AppAction): Promise<AppPolicy> {
    const resp = await apiClient.post(`/api/guardian/apps/${encodeURIComponent(username)}/action`, { package: pkg, action });
    return resp.data;
  },

  /** Which suggestion lanes are on for a member (the member or their parents). */
  async getRecommendationLanes(username: string): Promise<RecommendationLanes> {
    const resp = await apiClient.get(`/api/recommendation-lanes/${encodeURIComponent(username)}`);
    return resp.data;
  },

  /** A parent blesses (true) or blocks (false) lanes; lanes left out keep their setting. */
  async setRecommendationLanes(username: string, lanes: Partial<Record<RecommendationLane, boolean>>): Promise<RecommendationLanes> {
    const resp = await apiClient.put(`/api/recommendation-lanes/${encodeURIComponent(username)}`, { lanes });
    return resp.data;
  },

  /** Whether the caller has an offline unlock code for their children's phones. */
  async getOfflineCode(): Promise<{ set: boolean; updated_at: string | null; can_set: boolean }> {
    const resp = await apiClient.get('/api/guard/offline-code');
    return resp.data;
  },

  async setOfflineCode(code: string): Promise<{ set: boolean; updated_at: string }> {
    const resp = await apiClient.put('/api/guard/offline-code', { code });
    return resp.data;
  },

  async clearOfflineCode(): Promise<{ set: boolean }> {
    const resp = await apiClient.delete('/api/guard/offline-code');
    return resp.data;
  },

  /** A child's devices with their technical side: the father's and admins' only (403 for anyone else). */
  /** The APK the server offers now (its build number tells how far behind a device is). */
  async getAppUpdateOffer(): Promise<{ apk_available?: boolean; apk_version_code?: number; apk_flavor?: string }> {
    let flavor = 'full';
    try {
      const { Capacitor } = await import('@capacitor/core');
      if (Capacitor.isNativePlatform()) {
        const mod = await import('../plugins/deviceInfo');
        const info = await mod.default.getAppInfo();
        flavor = (info?.appFlavor || 'full').trim().toLowerCase() || 'full';
      }
    } catch {
      // Web or older native build: default flavor.
    }
    const resp = await apiClient.get('/api/app-updates/version', { params: { flavor } });
    return resp.data;
  },

  async getMemberDevices(username: string): Promise<MemberDevices> {
    const resp = await apiClient.get(`/api/family/member/${encodeURIComponent(username)}/devices`);
    return resp.data;
  },

  /** Clear a child's tamper reports off the Devices section (father or admin). */
  async clearMemberTamper(username: string): Promise<{ cleared: number }> {
    const resp = await apiClient.delete(`/api/family/member/${encodeURIComponent(username)}/devices/tamper`);
    return resp.data;
  },

  // --- Device management (MDM, HANDOVER.md Phase 12) -----------------------

  /** Every family device in one list: the father's and admins' only. */
  async getMdmDevices(): Promise<MdmInventory> {
    const resp = await apiClient.get('/api/mdm/devices');
    return resp.data;
  },

  /** Push an app-update notice to selected people, or to specific devices (admin).
   *
   * A person is pushed to on every device they are signed in on; a named device
   * instead gets its own notice on its next check-in (``queued``), so one of a
   * person's two devices can be told without telling the other.
   */
  async pushMdmAppUpdate(body: { device_keys?: string[]; usernames?: string[] }): Promise<{
    sent: number; queued: number; owners: string[]; devices: string[]; version: string;
  }> {
    const resp = await apiClient.post('/api/mdm/devices/update', body);
    return resp.data;
  },

  /** Queue a remote wipe on a device-owner phone; the phone erases itself on its next check-in. */
  async wipeMdmDevice(deviceKey: string): Promise<{ status: string; delivery: string }> {
    const resp = await apiClient.post(`/api/mdm/devices/${encodeURIComponent(deviceKey)}/wipe`, { confirm: true });
    return resp.data;
  },

  /** Devices that may be the same physical device, with the reason and confidence (admin). */
  async getDeviceDuplicates(): Promise<DeviceDuplicates> {
    const resp = await apiClient.get('/api/admin/devices/duplicates');
    return resp.data;
  },

  /** Merge one device record into another, keeping the chosen record's identity (admin). */
  async mergeDevices(body: { keep_key: string; merge_key: string }): Promise<unknown> {
    const resp = await apiClient.post('/api/admin/devices/merge', body);
    return resp.data;
  },

  /** Hard-delete a device record, its agent key and its per-device history (admin). */
  async deleteManagedDevice(deviceKey: string): Promise<{ status: string }> {
    const resp = await apiClient.delete(`/api/admin/devices/${encodeURIComponent(deviceKey)}`, {
      params: { confirm: true },
    });
    return resp.data;
  },

  /** The shared School and Library folders, their files and who each is pushed to (admin). */
  async getMdmFiles(): Promise<{ folders: MdmFolder[] }> {
    const resp = await apiClient.get('/api/mdm/files');
    return resp.data;
  },

  /** Upload one file into a shared folder (admin). */
  async uploadMdmFile(folder: string, file: File): Promise<{ file: MdmSharedFile }> {
    const form = new FormData();
    form.append('file', file);
    const resp = await apiClient.post(`/api/mdm/files/${encodeURIComponent(folder)}`, form);
    return resp.data;
  },

  /** Remove one file from a shared folder (admin). */
  async deleteMdmFile(folder: string, name: string): Promise<{ status: string }> {
    const resp = await apiClient.delete(`/api/mdm/files/${encodeURIComponent(folder)}/${encodeURIComponent(name)}`);
    return resp.data;
  },

  /** Push a shared folder to selected people's devices (admin). */
  async pushMdmFiles(folder: string, usernames: string[]): Promise<{ pushed_to: string[] }> {
    const resp = await apiClient.post('/api/mdm/files/push', { folder, usernames });
    return resp.data;
  },

  /** The shared folders pushed to the caller, for the device-facing list. */
  async getMdmFilesForMe(): Promise<{ folders: Array<{ folder: string; files: MdmSharedFile[] }> }> {
    const resp = await apiClient.get('/api/mdm/files/for-me');
    return resp.data;
  },

  /** One shared file's bytes, so the app can preview or download it with the key. */
  async getMdmFileBlob(folder: string, name: string): Promise<Blob> {
    const resp = await apiClient.get(
      `/api/mdm/files/${encodeURIComponent(folder)}/${encodeURIComponent(name)}`,
      { responseType: 'blob' },
    );
    return resp.data;
  },

  /** The family PC installer on the server: version, SHA-256 and files (parents who manage devices). */
  async getWindowsInstaller(): Promise<WindowsInstallerInfo> {
    const resp = await apiClient.get('/api/app-updates/windows/info');
    return resp.data;
  },

  /** One file of the family PC installer, with the parent's key (never a public link). */
  async getWindowsInstallerFile(name: string): Promise<Blob> {
    const resp = await apiClient.get(`/api/app-updates/windows/files/${encodeURIComponent(name)}`, {
      responseType: 'blob',
      timeout: 10 * 60 * 1000,
    });
    return resp.data;
  },

  /** The read-only family Library set, sourced from the Calibre shelf. */
  async getMdmLibraryBooks(): Promise<MdmLibraryListing> {
    const resp = await apiClient.get('/api/mdm/library/books');
    return resp.data;
  },

  /** One Library book's bytes (read-only). */
  async getMdmLibraryBookBlob(path: string): Promise<Blob> {
    const resp = await apiClient.post('/api/mdm/library/books/file', { path }, { responseType: 'blob' });
    return resp.data;
  },

  /** Who did what to the family's devices and shared files, newest first (admin). */
  async getMdmAudit(limit = 100): Promise<{ events: MdmAuditEvent[] }> {
    const resp = await apiClient.get('/api/mdm/audit', { params: { limit } });
    return resp.data;
  },

  /** What content monitoring found on a child's phone, newest first (parents only). */
  async getGuardianConcerns(username: string, limit = 50): Promise<{ concerns: GuardianConcern[] }> {
    const resp = await apiClient.get(`/api/guardian/concerns/${encodeURIComponent(username)}`, { params: { limit } });
    return resp.data;
  },

  /** The whole retained concern list for a child (an admin or their parents only). */
  async exportGuardianConcerns(username: string, format: 'csv' | 'json' = 'csv'): Promise<Blob> {
    const resp = await apiClient.get(`/api/guardian/concerns/${encodeURIComponent(username)}/export`, {
      params: { format },
      responseType: 'blob',
    });
    return resp.data;
  },

  /** Confirm a concern or mark it a false alarm (an admin or their parents only). */
  async reviewGuardianConcern(
    username: string,
    concernId: string,
    verdict: 'confirmed' | 'dismissed',
    note = '',
  ): Promise<{ concern: GuardianConcern }> {
    const resp = await apiClient.post(
      `/api/guardian/concerns/${encodeURIComponent(username)}/${encodeURIComponent(concernId)}/review`,
      { verdict, note },
    );
    return resp.data;
  },

  /** The signed-in parent's own level for being notified about this child (null: the child's default). */
  async setNotifyLevel(username: string, level: NotifyLevel | null): Promise<{ level: NotifyLevel | null; effective: NotifyLevel }> {
    const resp = await apiClient.put(`/api/screen-time/${encodeURIComponent(username)}/notify-level`, { level });
    return resp.data;
  },

  /** Clear one concern, with its review and any kept image (parents and admins). */
  async clearGuardianConcern(username: string, concernId: string): Promise<{ cleared: string[] }> {
    const resp = await apiClient.delete(
      `/api/guardian/concerns/${encodeURIComponent(username)}/${encodeURIComponent(concernId)}`,
    );
    return resp.data;
  },

  /** Clear every concern the viewer can see on a child's list. */
  async clearGuardianConcerns(username: string): Promise<{ cleared: string[] }> {
    const resp = await apiClient.delete(`/api/guardian/concerns/${encodeURIComponent(username)}`);
    return resp.data;
  },

  /** Download one concern's image as a file. It is never shown inside Jarvis. */
  async downloadGuardianConcernImage(
    username: string,
    concernId: string,
  ): Promise<{ blob: Blob; filename: string }> {
    const resp = await apiClient.get(
      `/api/guardian/concerns/${encodeURIComponent(username)}/${encodeURIComponent(concernId)}/image`,
      { responseType: 'blob' },
    );
    const headers = resp.headers as Record<string, unknown>;
    const disposition = String(headers?.['content-disposition'] || '');
    const match = /filename="?([^";]+)"?/i.exec(disposition);
    return {
      blob: resp.data,
      filename: match?.[1] || `concern-${concernId}.jpg`,
    };
  },

  /** A child's week (parents only). */
  /**
   * A child's week (parents only): this week so far, or a finished week as the
   * recap that was sent. `weeks` lists every kept week, newest first.
   */
  async getGuardianRecap(
    username: string,
    day?: string,
  ): Promise<{ recap: GuardianRecap; current?: boolean; saved?: boolean; weeks?: string[] }> {
    const resp = await apiClient.get(`/api/guardian/recap/${encodeURIComponent(username)}`, { params: day ? { day } : {} });
    return resp.data;
  },

  async getGuardianGuidance(username: string): Promise<{ week: { start: string; end: string }; prompts: GuardianPrompt[] }> {
    const resp = await apiClient.get(`/api/guardian/guidance/${encodeURIComponent(username)}`);
    return resp.data;
  },

  /** Calls, texts and message notifications over the last ``days`` (parents only). */
  async getGuardianComms(username: string, days = 7): Promise<{ days: number; events: ActivityEvent[] }> {
    const resp = await apiClient.get(`/api/guardian/comms/${encodeURIComponent(username)}`, { params: { days } });
    return resp.data;
  },

  /** Whether a child's phone is still collecting calls, texts and screen time (parents only). */
  async getGuardianCollectorHealth(username: string): Promise<CollectorHealth> {
    const resp = await apiClient.get(`/api/guardian/collector-health/${encodeURIComponent(username)}`);
    return resp.data;
  },

  /** A child's locks, app blocks and parent unlocks, with per-day and range stats (parents only). */
  async getGuardianLocks(username: string, days = 7): Promise<GuardianLocks> {
    const resp = await apiClient.get(`/api/guardian/locks/${encodeURIComponent(username)}`, { params: { days } });
    return resp.data;
  },

  /** A child's screen-time metrics and the suggestions that follow from them (parents only). */
  async getGuardianInsights(username: string, days: 14 | 30 = 14): Promise<GuardianInsights> {
    const resp = await apiClient.get(`/api/guardian/insights/${encodeURIComponent(username)}`, { params: { days } });
    return resp.data;
  },

  /** Every child's screen-time rollup, for admins tuning limits and defaults. */
  async getAdminGuardianMetrics(days = 30): Promise<{ days: number; children: AdminGuardianMetric[] }> {
    const resp = await apiClient.get('/api/admin/guardian/metrics', { params: { days } });
    return resp.data;
  },

  async getGuardianActivity(
    username: string,
    limit = 100,
    window?: { since: string; until: string },
  ): Promise<{ events: ActivityEvent[]; truncated?: boolean }> {
    const resp = await apiClient.get(`/api/guardian/activity/${encodeURIComponent(username)}`, { params: { limit, ...window } });
    return resp.data;
  },

  /** How many events of each feature a person recorded between two moments, over their whole record. */
  async getGuardianActivityCounts(username: string, since: string, until: string): Promise<{ counts: Record<string, number> }> {
    const resp = await apiClient.get(`/api/guardian/activity/${encodeURIComponent(username)}/counts`, { params: { since, until } });
    return resp.data;
  },

  /** Ring another member's phone (a parent's Find my phone for a child). */
  async ringMemberPhone(username: string): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post(`/api/guardian/find-phone/${encodeURIComponent(username)}`);
    return resp.data;
  },

  async getGuardianJournal(username: string): Promise<{ notes: GuardianJournalNote[] }> {
    const resp = await apiClient.get(`/api/guardian/journal/${encodeURIComponent(username)}`);
    return resp.data;
  },

  async addGuardianJournal(username: string, text: string, shared: boolean): Promise<GuardianJournalNote> {
    const resp = await apiClient.post(`/api/guardian/journal/${encodeURIComponent(username)}`, { text, shared });
    return resp.data;
  },

  async deleteGuardianJournal(username: string, id: number): Promise<void> {
    await apiClient.delete(`/api/guardian/journal/${encodeURIComponent(username)}/${id}`);
  },

  /** A child's own parents, for "I need to talk". */
  async getMyParents(): Promise<{ parents: string[] }> {
    const resp = await apiClient.get('/api/guardian/my-parents');
    return resp.data;
  },

  async askToTalk(to: string[], note: string): Promise<{ told: string[] }> {
    const resp = await apiClient.post('/api/guardian/talk', { to, note });
    return resp.data;
  },

  /** Submit a photo or video thumbnail to be scanned for safety concerns. */
  async scanGuardianMedia(payload: {
    user?: string;
    file_name: string;
    media_type?: string;
    image_b64: string;
    metadata?: Record<string, unknown>;
  }): Promise<{ status: string; concern: boolean; category?: string; level?: string; label?: string }> {
    const resp = await apiClient.post('/api/guardian/media/scan', payload);
    return resp.data;
  },

  /** Household roster with family roles; parent/household-manager only. */
  async getFamily(): Promise<FamilyRecord[]> {
    const resp = await apiClient.get('/api/users/family');
    return resp.data ?? [];
  },

  async updateFamilyMember(
    username: string,
    body: { family_role?: FamilyRole; mother_username?: string | null; clear_mother?: boolean },
  ): Promise<FamilyRecord> {
    const resp = await apiClient.patch(`/api/users/${username}/family`, body);
    return resp.data;
  },

  async updateActivitySharing(body: {
    enabled?: boolean;
    audience?: 'circle' | 'users';
    user_ids?: string[];
    share?: string[];
  }): Promise<{ status: string; enabled: boolean; audience: string; user_ids: string[]; share: string[] }> {
    const resp = await apiClient.put('/api/users/me/activity-sharing', body);
    return resp.data;
  },

  /** How far the signed-in user's voice enrollment has got. */
  async getMyVoice(): Promise<VoiceStatus> {
    const resp = await apiClient.get('/api/users/me/voice');
    return resp.data;
  },

  /** Add one recording to the user's voice profile (signed on the server). */
  async enrollVoice(audio: Blob): Promise<VoiceStatus & { speech_seconds: number }> {
    const resp = await apiClient.post('/api/users/me/enroll', voiceForm(audio), VOICE_UPLOAD);
    return resp.data;
  },

  /** Who the household's voice matching thinks is speaking in `audio`. */
  async checkMyVoice(audio: Blob): Promise<VoiceCheck> {
    const resp = await apiClient.post('/api/users/me/voice/check', voiceForm(audio), VOICE_UPLOAD);
    return resp.data;
  },

  async forgetMyVoice(): Promise<VoiceStatus> {
    const resp = await apiClient.delete('/api/users/me/voice');
    return resp.data;
  },

  /** Admin: enrolled voices (counts only), the calibration, and candidate samples to review. */
  async getVoiceAdmin(): Promise<VoiceAdminOverview> {
    const resp = await apiClient.get('/api/admin/voice');
    return resp.data;
  },

  /** Admin: calibrate the voice threshold again from the enrolled voices. */
  async recalibrateVoice(): Promise<VoiceCalibration> {
    const resp = await apiClient.post('/api/admin/voice/calibrate');
    return resp.data;
  },

  /** Admin: add a candidate sample to its person's voice (an auto sample). */
  async approveVoiceCandidate(id: number): Promise<{ status: string; samples: number }> {
    const resp = await apiClient.post(`/api/admin/voice/candidates/${id}`);
    return resp.data;
  },

  /** Admin: reject a candidate sample. */
  async rejectVoiceCandidate(id: number): Promise<{ status: string }> {
    const resp = await apiClient.delete(`/api/admin/voice/candidates/${id}`);
    return resp.data;
  },

  /** Admin: stop listing a voice nobody enrolled (its counts are dropped; it was never a profile). */
  async forgetNewVoice(id: string, device: string): Promise<{ status: string }> {
    const resp = await apiClient.delete(`/api/admin/voice/new_voices/${encodeURIComponent(id)}`, { params: { device } });
    return resp.data;
  },

  /** Admin: HomeHub's voice settings (whisper mode). */
  async getHubVoiceSettings(): Promise<HubVoiceSettings> {
    const resp = await apiClient.get('/api/dashboard/voice/settings');
    return resp.data;
  },

  /** Admin: change HomeHub's whisper mode; used from the next command, no restart. */
  async updateHubVoiceSettings(whisper: Partial<WhisperModeSettings>): Promise<HubVoiceSettings> {
    const resp = await apiClient.put('/api/dashboard/voice/settings', { whisper });
    return resp.data;
  },

  /** Admin: remove every auto-added sample from a person's voice. */
  async clearAutoVoiceSamples(username: string): Promise<{ status: string; samples: number }> {
    const resp = await apiClient.delete(`/api/admin/voice/${encodeURIComponent(username)}/auto`);
    return resp.data;
  },

  /** Admin: HomeHub's voice satellites, speakers and TVs, with their assignments. */
  async getHubDevices(): Promise<HubDevice[]> {
    const resp = await apiClient.get('/api/admin/hub-devices');
    return resp.data?.devices ?? [];
  },

  /** Admin: read HomeHub's devices now. */
  async refreshHubDevices(): Promise<HubDevice[]> {
    const resp = await apiClient.post('/api/admin/hub-devices/refresh');
    return resp.data?.devices ?? [];
  },

  /** Admin: assign a shared device to one or more people and/or a room. */
  async assignHubDevice(deviceKey: string, change: {
    owner_username?: string | null;
    assigned_usernames?: string[];
    add_assigned_username?: string;
    remove_assigned_username?: string;
    room?: string | null;
  }): Promise<HubDevice> {
    const resp = await apiClient.patch(`/api/admin/hub-devices/${encodeURIComponent(deviceKey)}`, change);
    return resp.data;
  },

  /** Approve sentences taught at your voice satellite: they join your profile. */
  async approvePendingVoice(id: string): Promise<VoiceStatus & { added: number }> {
    const resp = await apiClient.post(`/api/users/me/voice/pending/${encodeURIComponent(id)}`);
    return resp.data;
  },

  /** Discard sentences taught at your voice satellite without using them. */
  async discardPendingVoice(id: string): Promise<VoiceStatus> {
    const resp = await apiClient.delete(`/api/users/me/voice/pending/${encodeURIComponent(id)}`);
    return resp.data;
  },

  async getHealth(): Promise<HealthStatus> {
    const resp = await apiClient.get('/health/ready');
    return resp.data;
  },

  /** Documents the Docs page can open (docs/*.md and the README). */
  async listDocs(): Promise<Array<{ name: string; title: string }>> {
    const resp = await apiClient.get('/api/docs');
    return Array.isArray(resp.data?.docs) ? resp.data.docs : [];
  },

  /** One document's markdown. Goes through apiClient so the phone app reaches
   * the server (a bare relative fetch hit the app's own localhost). */
  async getDoc(name: string): Promise<string> {
    const resp = await apiClient.get(`/api/docs/${encodeURIComponent(name)}`);
    return String(resp.data?.content ?? '');
  },

  async getInfo(): Promise<ServiceInfo | null> {
    try {
      const resp = await apiClient.get('/info');
      return resp.data;
    } catch {
      return null;
    }
  },

  /**
   * Hear one recorded turn. The clip never leaves the house: the gateway hands
   * it to the household's own Whisper and answers with the words.
   */
  async voiceListen(audioB64: string, mime = 'audio/wav', signal?: AbortSignal): Promise<{ text: string }> {
    const resp = await apiClient.post('/api/voice/listen', { audio_b64: audioB64, mime }, { timeout: 120_000, signal });
    return { text: String(resp.data?.text || '') };
  },

  /**
   * Speak a line in this person's own voice (their Kokoro voice when they have
   * chosen one, the house voice otherwise). Returns base64 WAV for the caller
   * to play, so the sheet can speak the first sentence while the rest arrives.
   */
  async voiceSpeak(
    text: string,
    voice?: string,
    signal?: AbortSignal,
  ): Promise<{ audio_b64: string; mime: string; voice: string | null }> {
    const resp = await apiClient.post('/api/voice/speak', { text, voice }, { timeout: 120_000, signal });
    return {
      audio_b64: String(resp.data?.audio_b64 || ''),
      mime: String(resp.data?.mime || 'audio/wav'),
      voice: (resp.data?.voice as string | null) ?? null,
    };
  },

  /** The words in a chat answer, whichever shape the gateway answered in. */
  replyText(data: unknown): string {
    if (typeof data === 'string') return data;
    if (!data || typeof data !== 'object') return '';
    const d = data as Record<string, unknown>;
    const direct = d.reply ?? d.response ?? d.text ?? d.answer;
    if (typeof direct === 'string' && direct.trim()) return direct;
    const message = d.message as { content?: unknown } | undefined;
    if (message && typeof message.content === 'string' && message.content.trim()) return message.content;
    const inner = d.data as Record<string, unknown> | undefined;
    if (inner) {
      const value = inner.reply ?? inner.response ?? inner.text ?? inner.answer;
      if (typeof value === 'string' && value.trim()) return value;
    }
    return '';
  },

  async chat(message: string, workspaceId?: string, userId?: string, stream = false): Promise<unknown> {
    // A non-streaming turn is billed to the model, so it outlives the 15s
    // axios default: the quick assistant aborted every question it asked and
    // showed a failure for a request the server answered seconds later.
    const resp = await apiClient.post(
      '/api/chat',
      {
        query: message,
        workspace_id: workspaceId,
        user_id: userId,
        stream,
      },
      { timeout: 640_000 },
    );
    return resp.data;
  },

  /**
   * Ask the house a question and hear the answer as it is written.
   *
   * `/api/chat` with `speech_stream` splits the answer into sentences as the
   * model produces them, so the phone can start speaking sentence one while
   * sentence two is still being generated - the way the Echo Dots answer.
   * `voice_context` is what marks the turn as spoken: without one the gateway
   * streams plain text tokens instead, which are not sentences.
   */
  async voiceChatStream(
    message: string,
    options: {
      deviceName?: string;
      area?: string;
      userId?: string;
      /** The session's conversation, so follow-up turns remember the last answer. */
      conversationId?: string;
      onSentence: (sentence: { text: string; voice: string | null }) => void;
      onReply?: (text: string) => void;
      signal?: AbortSignal;
    },
  ): Promise<string> {
    const body: Record<string, unknown> = {
      query: message,
      user_id: options.userId,
      stream: true,
      speech_stream: true,
      voice_context: {
        source: 'android',
        ...(options.conversationId ? { conversation_id: options.conversationId } : {}),
        ...(options.deviceName ? { device_name: options.deviceName } : {}),
        ...(options.area ? { area: options.area } : {}),
      },
    };
    let failure = '';
    let failureCode = '';
    let failureOffline = '';
    let tokens = '';
    let spoke = false;
    let full = '';
    await postNdjson<Record<string, unknown>>(
      '/api/chat',
      body,
      (event) => {
        const chunk = event.message as { content?: unknown } | undefined;
        const content = typeof chunk?.content === 'string' ? chunk.content : '';
        const voice = typeof event.voice === 'string' ? event.voice : null;
        if (event.done === true) {
          if (typeof event.error === 'string' && event.error.trim()) {
            failure = event.error.trim();
            failureCode = typeof event.error_code === 'string' ? event.error_code : '';
            failureOffline = typeof event.offline === 'string' ? event.offline : '';
            return;
          }
          // A fast path (the time, the weather, a calendar answer, a sentence
          // trigger) does not stream: it answers with one finished object whose
          // words are in `message.content`, with no `reply` and no sentence
          // envelopes. Reading only `reply` here threw those answers away - the
          // phone transcribed the question, posted it, got a 200 and stayed
          // silent. Prefer the explicit reply, then whatever streamed, then the
          // finished object's own words.
          const reply = typeof event.reply === 'string' ? event.reply.trim() : '';
          full = reply || tokens.trim() || content.trim();
          const rest = typeof event.speech_rest === 'string' ? event.speech_rest.trim() : '';
          if (rest) options.onSentence({ text: rest, voice });
          else if (!spoke && full) options.onSentence({ text: full, voice });
          if (full) options.onReply?.(full);
          return;
        }
        if (!content.trim()) return;
        if (event.speech === true) {
          spoke = true;
          options.onSentence({ text: content.trim(), voice });
        } else {
          tokens += content;
        }
      },
      options.signal,
      'Jarvis could not answer',
    );
    if (failure) throw new NdjsonError(failure, 502, failureCode, failureOffline);
    return full;
  },

  async getGatewayConfig(): Promise<GatewayConfig> {
    const resp = await apiClient.get('/api/config');
    return resp.data.config;
  },

  async updateGatewayConfig(config: Partial<GatewayConfig>): Promise<GatewayConfig> {
    const resp = await apiClient.post('/api/config', config);
    return resp.data.config;
  },

  async getAvailableModels(): Promise<string[]> {
    const resp = await apiClient.get('/api/config/models');
    if (resp.data.status === 'ERROR' || !resp.data.models) {
      console.warn('Failed to fetch available models:', resp.data.message || 'No models returned');
      return [];
    }
    return resp.data.models;
  },

  async globalSearch(query: string, signal?: AbortSignal): Promise<SearchResult> {
    const url = `/api/search?q=${encodeURIComponent(query)}`;
    // Only pass a config object when there is something to cancel with, so
    // callers that do not abort see the plain request shape.
    const resp = signal ? await apiClient.get(url, { signal }) : await apiClient.get(url);
    return resp.data as SearchResult;
  },

  async getLogs(limit = 50, levels?: string[], stream?: 'audit'): Promise<LogEntry[]> {
    // Admin only: these are the whole system's logs. `levels` (e.g.
    // ['warning', 'error']) filters server-side over the whole buffer.
    // `stream: 'audit'` reads the account/admin audit stream, which has its
    // own, longer retention and never includes device state history.
    const level = levels?.length ? `&level=${encodeURIComponent(levels.join(','))}` : '';
    const audit = stream === 'audit' ? '&stream=audit' : '';
    const resp = await apiClient.get(`/api/admin/logs?limit=${limit}${level}${audit}`);
    // Always a list: the header and dashboard call .filter on it, and an
    // error body ({detail: ...}) used to take the whole app down.
    return Array.isArray(resp.data) ? resp.data : [];
  },

  async getFaults(): Promise<FaultEntry[]> {
    // Admin only: fault groups from the logging service (services/logging/faults.py),
    // kept for 30 days after the last time. Always a list, as getLogs is.
    const resp = await apiClient.get('/api/admin/faults');
    const faults = (resp.data as { faults?: FaultEntry[] } | null)?.faults;
    return Array.isArray(faults) ? faults : [];
  },

  async setFaultState(fingerprint: string, action: FaultEntry['state']): Promise<void> {
    // Admin only: mark a fault group known (no more notices), solved, or new again.
    // The logging service takes both as query parameters on the POST.
    await apiClient.post('/api/admin/faults', null, { params: { fingerprint, action } });
  },

  async getHealthOverview(): Promise<HealthOverview> {
    // Admin only: the combined audit/health view (readiness board, failed
    // announcements, parked timers, breaker states, recent audit events).
    // Every section degrades to an `errors` entry server-side, so a partial
    // answer is normal and worth showing rather than retrying.
    const resp = await apiClient.get('/api/admin/health-overview');
    return resp.data as HealthOverview;
  },

  getLogWebSocketUrl(): string {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const host = window.location.host;
    const token = storageGetSync('jarvis_api_key') || '';
    return `${protocol}//${host}/api/logs/stream?token=${encodeURIComponent(token)}`;
  },

  async getSettings(): Promise<GlobalSetting[]> {
    const resp = await apiClient.get('/api/settings');
    return resp.data;
  },

  async updateSetting(key: string, value: string): Promise<GlobalSetting> {
    const resp = await apiClient.patch(`/api/settings/${key}`, { value });
    return resp.data;
  },

  async getOldChatsCopy(): Promise<OldChatsCopy> {
    return (await apiClient.get('/api/chat/import/talk')).data;
  },

  async startOldChatsCopy(what: 'messages' | 'files'): Promise<OldChatsCopy> {
    return (await apiClient.post(`/api/chat/import/talk${what === 'files' ? '/files' : ''}`, { dry_run: false })).data;
  },

  async updateSettingsBulk(settings: Record<string, string>): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post('/api/settings', settings);
    return resp.data;
  },

  /** The household time zone in effect and where it comes from (admin only). */
  async getHouseholdTimezone(): Promise<HouseholdTimezone> {
    const resp = await apiClient.get('/api/household-timezone');
    return resp.data;
  },

  /** Set or clear ("") the household zone, or switch deriving it from the home location. */
  async setHouseholdTimezone(update: HouseholdTimezoneUpdate): Promise<HouseholdTimezone> {
    const resp = await apiClient.put('/api/household-timezone', update);
    return resp.data;
  },

  async getDnsRecords(): Promise<Array<{
    id: number;
    domain: string;
    record_type: string;
    values: string[];
    ttl: number;
    is_active: boolean;
    created_at: string;
    updated_at: string;
  }>> {
    const resp = await apiClient.get('/api/dns');
    return resp.data;
  },

  async createDnsRecord(record: {
    domain: string;
    record_type: string;
    values: string[];
    ttl: number;
  }): Promise<{
    id: number;
    domain: string;
    record_type: string;
    values: string[];
    ttl: number;
    is_active: boolean;
    created_at: string;
    updated_at: string;
  }> {
    const resp = await apiClient.post('/api/dns', record);
    return resp.data;
  },

  async updateDnsRecord(id: number, record: {
    domain?: string;
    record_type?: string;
    values?: string[];
    ttl?: number;
    is_active?: boolean;
  }): Promise<{
    id: number;
    domain: string;
    record_type: string;
    values: string[];
    ttl: number;
    is_active: boolean;
    created_at: string;
    updated_at: string;
  }> {
    const resp = await apiClient.put(`/api/dns/${id}`, record);
    return resp.data;
  },

  async deleteDnsRecord(id: number): Promise<{ status: string; message: string }> {
    const resp = await apiClient.delete(`/api/dns/${id}`);
    return resp.data;
  },

  // Presence
  async getUserPresence(userId: string, signal?: AbortSignal): Promise<{ status: string; user_id: string; presence: { room: string; confidence: number } | null }> {
    const resp = await apiClient.get(`/api/presence/${userId}`, { signal });
    return resp.data;
  },

  async getAllPresence(): Promise<{ status: string; presence: Record<string, { room: string; confidence: number }> }> {
    const resp = await apiClient.get('/api/presence/all');
    return resp.data;
  },

  async getPresenceRooms(): Promise<{ status: string; rooms: string[] }> {
    const resp = await apiClient.get('/api/presence/rooms');
    return resp.data;
  },

  // Location
  async updateUserLocation(userId: string, location: {
    latitude: number;
    longitude: number;
    accuracy?: number;
    speed?: number;
    bearing?: number;
    timestamp?: number;
  }): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post(`/api/users/${userId}/location`, location);
    return resp.data;
  },

  async getUserLocation(userId: string): Promise<{
    latitude: number;
    longitude: number;
    accuracy?: number;
    speed?: number;
    bearing?: number;
    timestamp?: number;
  }> {
    const resp = await apiClient.get(`/api/users/${userId}/location`);
    return resp.data;
  },

  // Life360 & Vehicle Telemetry
  async getVehicles(): Promise<{ vehicles: Array<{ id: string; name: string; mpg: number; cost_per_gallon: number; fuel_type: string; fuel_price_location?: string; fuel_price_source?: string; fuel_price_updated_at?: string; bluetooth?: VehicleBtLink[] }> }> {
    const resp = await apiClient.get('/api/geo/vehicles');
    return resp.data;
  },

  async saveVehicle(vehicle: { id: string; name: string; mpg: number; cost_per_gallon: number; fuel_type?: string; fuel_price_location?: string }): Promise<{ status: string; vehicle: Record<string, unknown> }> {
    const resp = await apiClient.post('/api/geo/vehicles', vehicle);
    return resp.data;
  },

  /** Link a Bluetooth device to a vehicle by its hardware address (the name is display only). */
  async linkVehicleBluetooth(vehicleId: string, link: { address: string; kind?: string | null; name?: string }): Promise<{ status: string; vehicle: { id: string; name: string; bluetooth?: VehicleBtLink[] } }> {
    const resp = await apiClient.post(`/api/geo/vehicles/${encodeURIComponent(vehicleId)}/bluetooth`, {
      address: link.address,
      kind: link.kind ?? 'classic',
      name: link.name ?? '',
    });
    return resp.data;
  },

  async unlinkVehicleBluetooth(vehicleId: string, address: string): Promise<{ status: string; vehicle: { id: string; name: string; bluetooth?: VehicleBtLink[] } }> {
    const resp = await apiClient.delete(
      `/api/geo/vehicles/${encodeURIComponent(vehicleId)}/bluetooth/${encodeURIComponent(address)}`,
    );
    return resp.data;
  },

  /** Family members whose phones were near the signed-in person's in the last few minutes. */
  async getProximityNear(): Promise<{ viewer: string; near: NearPerson[] }> {
    const resp = await apiClient.get('/api/geo/proximity/near');
    return resp.data;
  },

  async deleteVehicle(vehicleId: string): Promise<{ status: string; deleted: string }> {
    const resp = await apiClient.delete(`/api/geo/vehicles/${encodeURIComponent(vehicleId)}`);
    return resp.data;
  },

  async getAssignedVehicle(userId: string): Promise<{ user_id: string; vehicle_id: string | null; vehicle: Record<string, unknown> | null }> {
    const resp = await apiClient.get(`/api/geo/vehicles/assigned/${encodeURIComponent(userId)}`);
    return resp.data;
  },

  async assignVehicle(userId: string, vehicleId: string | null): Promise<{ status: string; user_id: string; vehicle_id: string | null }> {
    const resp = await apiClient.post('/api/geo/vehicles/assign', { user_id: userId, vehicle_id: vehicleId });
    return resp.data;
  },

  // Fuel Price & Vehicle Lookup
  async getFuelPrices(location: string): Promise<{
    location: string;
    source: string;
    prices: { regular: number | null; midgrade: number | null; premium: number | null; diesel: number | null };
  }> {
    const resp = await apiClient.get(`/api/geo/fuel-prices?location=${encodeURIComponent(location)}`);
    return resp.data;
  },

  async getVehicleLookupYears(): Promise<{ menuItem: Array<{ text: string; value: string }> }> {
    const resp = await apiClient.get('/api/geo/vehicle-lookup/years');
    return resp.data;
  },

  async getVehicleLookupMakes(year: number): Promise<{ menuItem: Array<{ text: string; value: string }> }> {
    const resp = await apiClient.get(`/api/geo/vehicle-lookup/makes?year=${year}`);
    return resp.data;
  },

  async getVehicleLookupModels(year: number, make: string): Promise<{ menuItem: Array<{ text: string; value: string }> }> {
    const resp = await apiClient.get(`/api/geo/vehicle-lookup/models?year=${year}&make=${encodeURIComponent(make)}`);
    return resp.data;
  },

  async getVehicleLookupOptions(year: number, make: string, model: string): Promise<{ menuItem: Array<{ text: string; value: string }> | { text: string; value: string } }> {
    const resp = await apiClient.get(`/api/geo/vehicle-lookup/options?year=${year}&make=${encodeURIComponent(make)}&model=${encodeURIComponent(model)}`);
    return resp.data;
  },

  async getVehicleLookupDetail(vehicleId: string): Promise<{
    year: number; make: string; model: string;
    comb08: number; city08: number; highway08: number;
    fuelType1: string;
  }> {
    const resp = await apiClient.get(`/api/geo/vehicle-lookup/${encodeURIComponent(vehicleId)}`);
    return resp.data;
  },

  async getVehicleLookupVin(vin: string): Promise<{
    vin: string;
    year: number;
    make: string;
    model: string;
    trim?: string;
    comb08?: number | null;
    city08?: number | null;
    highway08?: number | null;
    fuelType1: string;
    displ?: string;
    cylinders?: string;
    drive?: string;
  }> {
    const resp = await apiClient.get(`/api/geo/vehicle-lookup/vin/${encodeURIComponent(vin.trim().toUpperCase())}`);
    return resp.data;
  },

  async getGeoTelemetry(userId: string, hours = 24): Promise<{
    status: string;
    entity_id: string;
    friendly_name: string;
    latitude: number;
    longitude: number;
    accuracy?: number;
    battery?: number;
    is_moving: boolean;
    current_speed_mph: number;
    top_speed_mph: number;
    current_zone?: string | null;
    closest_zone?: string | null;
    closest_zone_distance_miles?: number | null;
    distance_to_home_miles?: number | null;
    dwell_time_seconds: number;
    dwell_time_formatted: string;
    distance_traveled_miles: number;
    frequented_locations: Array<{ name: string; dwell_seconds: number; dwell_formatted: string }>;
    vehicle?: {
      id: string;
      name: string;
      mpg: number;
      cost_per_gallon: number;
      fuel_type: string;
      gallons_used?: number;
      estimated_cost_usd?: number;
    } | null;
    speech: string;
  }> {
    const resp = await apiClient.get(`/api/geo/telemetry/${encodeURIComponent(userId)}?hours=${hours}`);
    return resp.data;
  },

  async getGeoPeople(): Promise<Record<string, unknown>> {
    const resp = await apiClient.get('/api/geo/people');
    return resp.data;
  },

  async getGeoZones(): Promise<Record<string, unknown>> {
    const resp = await apiClient.get('/api/geo/zones');
    return resp.data;
  },

  /** The caller's waiting place reminders ("when I get home"); fired ones are gone. */
  async getPlaceReminders(): Promise<{ reminders: PlaceReminder[] }> {
    const resp = await apiClient.get('/api/geo/place-reminders');
    return resp.data;
  },

  /** Remind the caller when they arrive at or leave one of the family's places. */
  async addPlaceReminder(payload: {
    zone: string;
    on: 'arrive' | 'leave';
    title: string;
    url?: string;
  }): Promise<{ reminder: PlaceReminder }> {
    const resp = await apiClient.post('/api/geo/place-reminders', payload);
    return resp.data;
  },

  async removePlaceReminder(id: string): Promise<{ removed: string }> {
    const resp = await apiClient.delete(`/api/geo/place-reminders/${encodeURIComponent(id)}`);
    return resp.data;
  },

  /** The caller's waiting person watches ("tell me when Ava gets home"); fired ones are gone. */
  async getPersonWatches(): Promise<{ watches: PersonWatch[] }> {
    const resp = await apiClient.get('/api/geo/person-watches');
    return resp.data;
  },

  /** Watch a person: arriving at or leaving a family place, or not being there by HH:MM. */
  async addPersonWatch(payload: {
    person: string;
    zone: string;
    on: 'arrive' | 'leave' | 'not_there_by';
    by?: string | null;
  }): Promise<{ watch: PersonWatch }> {
    const resp = await apiClient.post('/api/geo/person-watches', payload);
    return resp.data;
  },

  async removePersonWatch(id: string): Promise<{ removed: string }> {
    const resp = await apiClient.delete(`/api/geo/person-watches/${encodeURIComponent(id)}`);
    return resp.data;
  },

  // Family Circle & Vehicle Trips
  /** The driver report over the last ``days`` (their sharing consent applies). */
  async getDriverReport(username: string, days = 7): Promise<DriverReport> {
    const resp = await apiClient.get(`/api/geo/people/${encodeURIComponent(username)}/driving`, { params: { days } });
    return resp.data;
  },

  /** Whether a person is on the way to one of the family's places (their sharing consent applies). */
  async getHeading(username: string): Promise<HeadingResponse> {
    const resp = await apiClient.get(`/api/geo/people/${encodeURIComponent(username)}/heading`);
    return resp.data;
  },

  /** One person's day: path, stops and trips (their sharing consent applies). */
  async getPersonDay(username: string, day: string): Promise<PersonDay> {
    const resp = await apiClient.get(`/api/geo/people/${encodeURIComponent(username)}/day`, { params: { day } });
    return resp.data;
  },

  async getTrips(userId?: string): Promise<TripsResponse> {
    const resolved = resolveUserId(userId);
    // The whole history in one request (Wander lists it by day/week/month/
    // year); one size everywhere so callers sharing the cache agree.
    const params = new URLSearchParams({ limit: String(TRIPS_FETCH_LIMIT) });
    // No user named: the family's trips -- yours plus those of everyone who
    // shares their activity with you (geo applies that consent).
    if (resolved) params.set('user_id', resolved);
    else params.set('scope', 'family');
    const resp = await apiClient.get(`/api/geo/trips?${params.toString()}`);
    return resp.data;
  },

  /**
   * Last known GPS position for every user whose app has location sharing on.
   * Users with tracking off simply have no entry (or a stale one).
   */
  // Drive time by road from someone's latest position to a place (an HA zone,
  // "home" by default), subject to location-sharing consent.
  async getEta(userId: string, to = 'home'): Promise<EtaResponse> {
    const resp = await apiClient.get('/api/geo/eta', { params: { user_id: userId, to } });
    return resp.data;
  },

  /** Settings > Nearby & offline: a person's parts (``me``, or a child's for their parents). */
  async getNearbySettings(username = 'me'): Promise<NearbySettingsState> {
    const resp = await apiClient.get(`/api/users/${encodeURIComponent(username)}/nearby-settings`);
    return nearbyState(resp.data);
  },

  async setNearbySettings(settings: Partial<NearbyParts>, username = 'me'): Promise<NearbySettingsState> {
    const resp = await apiClient.put(`/api/users/${encodeURIComponent(username)}/nearby-settings`, { settings });
    return nearbyState(resp.data);
  },

  /** Settings > Alarms: a person's default snooze length and wake music. */
  async getAlarmSettings(username = 'me'): Promise<AlarmSettings> {
    const resp = await apiClient.get(`/api/users/${encodeURIComponent(username)}/alarm-settings`);
    return alarmSettings(resp.data);
  },

  async setAlarmSettings(settings: Partial<AlarmSettings>, username = 'me'): Promise<AlarmSettings> {
    const resp = await apiClient.put(`/api/users/${encodeURIComponent(username)}/alarm-settings`, settings);
    return alarmSettings(resp.data);
  },

  /** Settings > Voice: whether a person keeps voice turns (a child's is set by a parent). */
  async getWakeVoiceSetting(username = 'me'): Promise<WakeVoiceSettingState> {
    const resp = await apiClient.get(`/api/users/${encodeURIComponent(username)}/wake-voice`);
    return wakeVoiceSettingState(resp.data);
  },

  async setWakeVoiceSetting(enabled: boolean, username = 'me'): Promise<WakeVoiceSettingState> {
    const resp = await apiClient.put(`/api/users/${encodeURIComponent(username)}/wake-voice`, { settings: { enabled } });
    return wakeVoiceSettingState(resp.data);
  },

  /** Parents/admins: how many training clips each person and style has. */
  async getWakeVoiceSummary(): Promise<WakeVoiceSummary> {
    const resp = await apiClient.get('/api/wake-voice/summary');
    return wakeVoiceSummary(resp.data);
  },

  async listWakeVoiceClips(person?: string, style?: string): Promise<WakeVoiceClip[]> {
    const resp = await apiClient.get('/api/wake-voice/clips', { params: { ...(person ? { person } : {}), ...(style ? { style } : {}) } });
    return Array.isArray(resp.data?.clips) ? (resp.data.clips as WakeVoiceClip[]) : [];
  },

  /** Store one browser take, already 16 kHz mono 16-bit WAV (base64). */
  async addWakeVoiceRecording(body: {
    person: string;
    style: WakeVoiceStyle;
    audio_b64: string;
    room?: string;
    device?: string;
  }): Promise<{ clips: WakeVoiceClip[] }> {
    const resp = await apiClient.post('/api/wake-voice/recordings', body, { timeout: 120_000 });
    const clips = resp.data?.clips ?? (resp.data?.clip ? [resp.data.clip] : []);
    return { clips: Array.isArray(clips) ? clips : [] };
  },

  async deleteWakeVoiceClip(clip: Pick<WakeVoiceClip, 'person' | 'label' | 'style' | 'filename'>): Promise<void> {
    await apiClient.delete(
      `/api/wake-voice/clips/${encodeURIComponent(clip.person)}/${encodeURIComponent(clip.label)}/`
      + `${encodeURIComponent(clip.style)}/${encodeURIComponent(clip.filename)}`,
    );
  },

  /** Parents/admins: remove every clip for one person (or the household negatives). */
  async deleteWakeVoicePerson(person: string): Promise<number> {
    const resp = await apiClient.delete(`/api/wake-voice/people/${encodeURIComponent(person)}`);
    return typeof resp.data?.removed === 'number' ? resp.data.removed : 0;
  },

  /** One page of the Memories photos: the household's Nextcloud pictures and the caller's own, newest first. */
  async getMemoryPhotos(params: { source?: MemorySource; month?: string; face?: string; offset?: number; limit?: number }): Promise<MemoryPhotosPage> {
    return (await apiClient.get('/api/memories/photos', { params, timeout: 60_000 })).data;
  },

  /** One of those pictures: a thumbnail of `size` pixels, or the original file. */
  async getMemoryPhoto(source: MemorySource, id: number, options: { size?: number; original?: boolean }): Promise<Blob> {
    const resp = await apiClient.get(`/api/memories/photos/${source}/${id}`, { params: options, responseType: 'blob', timeout: 180_000 });
    return resp.data as Blob;
  },

  /** An address a `<video>` can open, for this one video and a few hours. */
  async getMemoryVideoUrl(photo: MemoryPhotoRef): Promise<string> {
    const { path } = (await apiClient.post(`/api/memories/videos/${photo.source}/${photo.id}/address`)).data;
    return `${getServerOrigin().replace(/\/+$/, '')}${path}`;
  },

  /** Today's stories from those pictures, and what this person hid from them. */
  async getMemoryStories(): Promise<MemoryStories> {
    return (await apiClient.get('/api/memories/stories', { timeout: 60_000 })).data;
  },

  /** Names assigned to people in visible Memories photos. */
  async getMemoryFaces(source?: MemorySource): Promise<MemoryFaceProfiles> {
    return (await apiClient.get('/api/memories/faces', { params: source ? { source } : {}, timeout: 60_000 })).data;
  },

  async addMemoryFace(photo: MemoryPhotoRef, name: string): Promise<MemoryMarks> {
    return (await apiClient.post(`/api/memories/photos/${photo.source}/${photo.id}/faces`, { name })).data;
  },

  async renameMemoryFace(photo: MemoryPhotoRef, number: number, name: string): Promise<MemoryMarks> {
    return (await apiClient.patch(`/api/memories/photos/${photo.source}/${photo.id}/faces/${number}`, { name })).data;
  },

  async removeMemoryFace(photo: MemoryPhotoRef, number: number): Promise<MemoryMarks> {
    return (await apiClient.delete(`/api/memories/photos/${photo.source}/${photo.id}/faces/${number}`)).data;
  },

  async getMemoryMarks(photo: MemoryPhotoRef): Promise<MemoryMarks> {
    return (await apiClient.get(`/api/memories/photos/${photo.source}/${photo.id}/marks`)).data;
  },

  async heartMemory(photo: MemoryPhotoRef, on: boolean): Promise<MemoryMarks> {
    const url = `/api/memories/photos/${photo.source}/${photo.id}/heart`;
    return (await (on ? apiClient.put(url) : apiClient.delete(url))).data;
  },

  async writeOnMemory(photo: MemoryPhotoRef, text: string): Promise<MemoryMarks> {
    return (await apiClient.post(`/api/memories/photos/${photo.source}/${photo.id}/words`, { text })).data;
  },

  async eraseFromMemory(photo: MemoryPhotoRef, number: number): Promise<MemoryMarks> {
    return (await apiClient.delete(`/api/memories/photos/${photo.source}/${photo.id}/words/${number}`)).data;
  },

  /** Keep a picture, or everything of its day, out of the stories. The picture itself stays. */
  async hideMemory(photo: MemoryPhotoRef, what: 'photo' | 'day', everyone: boolean): Promise<void> {
    await apiClient.post(`/api/memories/photos/${photo.source}/${photo.id}/hide`, { what, everyone });
  },

  async bringMemoryBack(hidden: { kind: 'photo' | 'day'; what: string }): Promise<void> {
    await apiClient.post('/api/memories/hidden/bring-back', { kind: hidden.kind, what: hidden.what });
  },

  /** Put a picture into the signed-in person's own Nextcloud. `new` is false when it was there already. */
  async addMemoryPhoto(file: File, onProgress?: (part: number) => void): Promise<{ new: boolean }> {
    const params = { name: file.name, taken: Math.max(0, Math.floor(file.lastModified / 1000)) };
    return (await apiClient.post('/api/memories/photos/mine', file, {
      params, timeout: 0, headers: { 'Content-Type': pictureType(file) },
      onUploadProgress: (event) => onProgress?.(event.total ? event.loaded / event.total : 0),
    })).data;
  },

  /** Give the family a copy of one of one's own pictures. */
  async shareMemoryPhoto(id: number): Promise<{ new: boolean }> {
    return (await apiClient.post(`/api/memories/photos/mine/${id}/share`, undefined, { timeout: 900_000 })).data;
  },

  /** The family's albums, newest first. */
  async getAlbums(): Promise<MemoryAlbum[]> {
    return (await apiClient.get('/api/memories/albums', { timeout: 60_000 })).data.albums;
  },

  async getAlbum(id: number): Promise<MemoryAlbumWithPhotos> {
    return (await apiClient.get(`/api/memories/albums/${id}`, { timeout: 60_000 })).data;
  },

  async makeAlbum(title: string): Promise<{ id: number }> {
    return (await apiClient.post('/api/memories/albums', { title })).data;
  },

  async renameAlbum(id: number, title: string): Promise<void> {
    await apiClient.put(`/api/memories/albums/${id}`, { title });
  },

  /** The album goes; its photos stay. */
  async deleteAlbum(id: number): Promise<void> {
    await apiClient.delete(`/api/memories/albums/${id}`);
  },

  /** One of one's own photos is shared with the family for it. */
  async addToAlbum(id: number, photo: MemoryPhotoRef): Promise<{ new: boolean }> {
    return (await apiClient.post(`/api/memories/albums/${id}/photos`, { source: photo.source, id: photo.id }, { timeout: 900_000 })).data;
  },

  async takeOutOfAlbum(id: number, photo: number): Promise<void> {
    await apiClient.delete(`/api/memories/albums/${id}/photos/${photo}`);
  },

  /** The household's Frameo picture frames. */
  async getFrames(): Promise<PictureFrame[]> {
    return (await apiClient.get('/api/frames')).data.frames ?? [];
  },

  /** With the code the frame itself shows; the frame has to answer, which takes a while. */
  async pairFrame(name: string, code: string): Promise<PictureFrame> {
    return (await apiClient.post('/api/frames', { name, code }, { timeout: 170_000 })).data.frame;
  },

  async renameFrame(id: string, name: string): Promise<PictureFrame> {
    return (await apiClient.patch(`/api/frames/${id}`, { name })).data.frame;
  },

  async forgetFrame(id: string): Promise<void> {
    await apiClient.delete(`/api/frames/${id}`);
  },

  /** "queued": the frame is off and gets the picture when it is on again. */
  async sendMemoryToFrame(frame: string, photo: MemoryPhotoRef, caption?: string): Promise<{ status: 'sent' | 'queued' }> {
    const text = caption?.trim();
    return (await apiClient.post(`/api/frames/${frame}/memories`, { source: photo.source, file_id: photo.id, ...(text ? { caption: text } : {}) }, { timeout: 330_000 })).data;
  },

  /** One clip's bytes (the audio element cannot send the API key, so fetch it first). */
  async wakeVoiceClipBlob(url: string): Promise<Blob> {
    const resp = await apiClient.get(url, { responseType: 'blob' });
    return resp.data as Blob;
  },

  /** Admin: the training tar for selected people (and household negatives), over the LAN. */
  wakeVoiceExportUrl(people: string[]): string {
    return `/api/wake-voice/export?people=${encodeURIComponent(people.join(','))}`;
  },

  /** Parents/admins: voice satellites eligible for a guided retraining session. */
  async getWakeVoiceRetrainSatellites(): Promise<WakeVoiceRetrainSatellite[]> {
    const resp = await apiClient.get('/api/wake-voice/retrain/satellites');
    return wakeVoiceRetrainSatellites(resp.data);
  },

  async startWakeVoiceRetrain(satellite: string, person: string): Promise<WakeVoiceRetrainSession | null> {
    const resp = await apiClient.post('/api/wake-voice/retrain/start', { satellite, person });
    return wakeVoiceRetrainSession(resp.data?.session ?? resp.data);
  },

  async getWakeVoiceRetrainSession(satellite: string): Promise<WakeVoiceRetrainSession | null> {
    const resp = await apiClient.get('/api/wake-voice/retrain/session', { params: { satellite } });
    return wakeVoiceRetrainSession(resp.data?.session ?? null);
  },

  async cancelWakeVoiceRetrain(satellite: string): Promise<WakeVoiceRetrainSession | null> {
    const resp = await apiClient.post('/api/wake-voice/retrain/cancel', { satellite });
    return wakeVoiceRetrainSession(resp.data?.session ?? null);
  },

  // Family arrival / departure notices for the signed-in user (on by default).
  /** Which notice categories reach the signed-in person (docs/PUSH.md); absent means on. */
  async getNotificationPreferences(): Promise<NotificationPreferencesState> {
    const resp = await apiClient.get('/api/users/me/notification-preferences');
    return preferencesState(resp.data);
  },

  async setNotificationPreferences(preferences: NotificationPreferences): Promise<NotificationPreferencesState> {
    const resp = await apiClient.put('/api/users/me/notification-preferences', preferences);
    return preferencesState(resp.data);
  },

  /** Apps on the caller's phones that use Jarvis as their UnifiedPush distributor. */
  async listPushApps(): Promise<PushAppRegistration[]> {
    const resp = await apiClient.get('/api/push/up');
    const list = Array.isArray(resp.data) ? resp.data : resp.data?.registrations;
    return Array.isArray(list) ? list.filter((r): r is PushAppRegistration => typeof r?.app === 'string') : [];
  },

  async unregisterPushApp(registration: { app: string; token: string }): Promise<void> {
    await apiClient.post('/api/push/up/unregister', registration);
  },

  /** Mark a place (an HA zone) important and choose who hears about it; an empty list means everyone. */
  async setPlaceSettings(
    zoneId: string,
    settings: { important: boolean; notify: string[]; icon?: string },
  ): Promise<{ zone: string; important: boolean; notify: string[]; icon?: string }> {
    const resp = await apiClient.put(`/api/geo/places/${encodeURIComponent(zoneId)}`, settings);
    return resp.data;
  },

  /** Places saved from Wander: the shared family list plus your own private ones. */
  async getSavedPlaces(): Promise<SavedPlace[]> {
    const resp = await apiClient.get('/api/geo/saved-places');
    return resp.data?.places || [];
  },

  /** Add a place from Wander (family-wide, or private to you). */
  async addSavedPlace(place: SavedPlaceInput): Promise<SavedPlace> {
    const resp = await apiClient.post('/api/geo/saved-places', place);
    return resp.data?.place;
  },

  /** Change a place you added (an admin may change any). */
  async updateSavedPlace(placeId: string, place: SavedPlaceInput): Promise<SavedPlace> {
    const resp = await apiClient.put(`/api/geo/saved-places/${encodeURIComponent(placeId)}`, place);
    return resp.data?.place;
  },

  /** Remove a place you added (an admin may remove any). */
  async deleteSavedPlace(placeId: string): Promise<void> {
    await apiClient.delete(`/api/geo/saved-places/${encodeURIComponent(placeId)}`);
  },

  /** Spots someone keeps spending a long time at, worth offering to save. */
  async getVisitSuggestions(): Promise<VisitSuggestion[]> {
    const resp = await apiClient.get('/api/geo/visit-suggestions');
    return resp.data?.suggestions || [];
  },

  /** Stop asking about a spot. */
  async dismissVisitSuggestion(lat: number, lon: number): Promise<void> {
    await apiClient.post('/api/geo/visit-suggestions/dismiss', { lat, lon });
  },

  /** Tell the rest of the family you are heading home (with the drive time when known). */
  async sendOnMyWay(): Promise<{ status: string; sent: number; eta_s?: number | null }> {
    const resp = await apiClient.post('/api/family/on-my-way');
    return resp.data;
  },

  /** An urgent notice to everyone else in the family with your last position. */
  async sendSos(position?: FreshPosition | null): Promise<{ status: string; sent: number; family: number; located: boolean }> {
    const resp = await apiClient.post('/api/family/sos', { confirm: true, ...(position ? { position } : {}) });
    return resp.data;
  },

  /** "I'm here": tell the family where you are now (needs the phone's own position). */
  async checkIn(position: FreshPosition): Promise<{ status: string; sent: number; place: string | null }> {
    const resp = await apiClient.post('/api/family/check-in', { position });
    return resp.data;
  },

  async getAllUserLocations(): Promise<Record<string, UserLiveLocation>> {
    const resp = await apiClient.get('/api/users/location/all');
    return resp.data || {};
  },

  async getTrip(tripId: string): Promise<Trip> {
    const resp = await apiClient.get(`/api/geo/trips/${encodeURIComponent(tripId)}`);
    return resp.data;
  },

  async getTripLocations(tripId: string): Promise<TripLocationsResponse> {
    const resp = await apiClient.get(`/api/geo/trips/${encodeURIComponent(tripId)}/locations`);
    return resp.data;
  },

  async updateTrip(tripId: string, update: TripUpdatePayload): Promise<Trip> {
    const resp = await apiClient.patch(`/api/geo/trips/${encodeURIComponent(tripId)}`, update);
    return resp.data;
  },

  async getLocationSuggestions(lat: number, lon: number): Promise<LocationSuggestionsResponse> {
    const resp = await apiClient.get('/api/geo/locations/suggestions', { params: { lat, lon } });
    return resp.data;
  },

  /** The maps' search box: addresses, businesses and places, nearest `near` first. */
  async searchPlaces(q: string, near?: { lat: number; lon: number } | null, signal?: AbortSignal): Promise<PlaceSearchResponse> {
    const params: Record<string, string | number> = { q };
    if (near) Object.assign(params, { lat: near.lat, lon: near.lon });
    const resp = await apiClient.get('/api/geo/search', { params, signal });
    return resp.data;
  },

  /** A route to draw on the map, from the household's own routing server. */
  async getRoute(
    from: { lat: number; lon: number },
    to: { lat: number; lon: number },
    mode: 'driving' | 'walking',
    signal?: AbortSignal,
  ): Promise<DirectionsResponse> {
    const point = (p: { lat: number; lon: number }) => `${p.lat.toFixed(5)},${p.lon.toFixed(5)}`;
    const resp = await apiClient.get('/api/geo/route', { params: { from: point(from), to: point(to), mode }, signal });
    return resp.data;
  },

  /** Nearby places around a point, filtered by kind (GET /api/geo/places/nearby). */
  async getNearbyPlaces(
    near: { lat: number; lon: number },
    kinds: NearbyKind[],
    opts: { radiusM?: number; limit?: number; diesel?: boolean } = {},
    signal?: AbortSignal,
  ): Promise<NearbyPlacesResponse> {
    const params: Record<string, string | number> = {
      near: `${near.lat.toFixed(5)},${near.lon.toFixed(5)}`,
      kinds: kinds.join(','),
    };
    if (opts.radiusM !== undefined) params.radius_m = opts.radiusM;
    if (opts.limit !== undefined) params.limit = opts.limit;
    // Only request diesel pricing when the household actually has a diesel vehicle.
    if (opts.diesel) params.fuel = 'diesel';
    const resp = await apiClient.get('/api/geo/places/nearby', { params, signal });
    return resp.data;
  },

  /** Places where the given people can all get soonest (by OSRM table). */
  async getMeetup(
    people: string,
    mode: 'driving' | 'walking',
    candidates?: string,
    signal?: AbortSignal,
    kinds?: NearbyKind[],
  ): Promise<MeetupResponse> {
    const params: { people: string; mode: 'driving' | 'walking'; candidates?: string; kinds?: string } = { people, mode };
    if (candidates) params.candidates = candidates;
    // Only send kinds when explicitly requested so existing callers stay unchanged.
    if (kinds && kinds.length > 0) params.kinds = kinds.join(',');
    const resp = await apiClient.get('/api/geo/meetup', { params, signal });
    return resp.data;
  },

  async getTripRoute(tripId: string): Promise<TripRouteResponse> {
    const resp = await apiClient.get(`/api/geo/trips/${encodeURIComponent(tripId)}/route`);
    return resp.data;
  },

  async shareTrip(tripId: string, riderIds: string[]): Promise<Trip> {
    const resp = await apiClient.patch(`/api/geo/trips/${encodeURIComponent(tripId)}/share`, { shared_with: riderIds });
    return resp.data;
  },

  // Workouts (manual activity tracking)
  async startWorkout(activityType: string, userId?: string): Promise<{ status: string; workout: Workout }> {
    const resp = await apiClient.post('/api/geo/workouts/start', { activity_type: activityType, user_id: userId });
    return resp.data;
  },

  async stopWorkout(payload: { user_id?: string; notes?: string; steps?: number; distance_miles?: number }): Promise<{ status: string; workout: Workout }> {
    const resp = await apiClient.post('/api/geo/workouts/stop', payload);
    return resp.data;
  },

  /**
   * The caller's in-progress workout, or null when none is running.
   *
   * Needed because an active session is not in the workouts list: geo only
   * indexes it into history when it stops. The page used to look for a
   * `status === 'active'` entry that the server never emits, so a running
   * workout could never be recovered after a reload and the Stop button went
   * stale.
   */
  async getActiveWorkout(userId?: string): Promise<Workout | null> {
    const resp = await apiClient.get('/api/geo/workouts/active', {
      params: userId ? { user_id: userId } : undefined,
    });
    return (resp.data?.workout ?? null) as Workout | null;
  },

  async getWorkouts(userId?: string, limit = 20): Promise<WorkoutsResponse> {
    const params = new URLSearchParams({ limit: String(limit) });
    withUserParam(params, userId);
    const resp = await apiClient.get(`/api/geo/workouts?${params.toString()}`);
    return resp.data;
  },

  async getWorkoutRoute(workoutId: string): Promise<TripRouteResponse> {
    const resp = await apiClient.get(`/api/geo/workouts/${encodeURIComponent(workoutId)}/route`);
    return resp.data;
  },

  async dismissWorkout(workoutId: string): Promise<{ status: string; id: string }> {
    const resp = await apiClient.post(`/api/geo/workouts/${encodeURIComponent(workoutId)}/dismiss`);
    return resp.data;
  },

  // Daily steps (hardware pedometer)
  async getDailySteps(userId?: string, days = 7): Promise<StepsResponse> {
    const query = new URLSearchParams({ days: String(days) });
    withUserParam(query, userId);
    const resp = await apiClient.get(`/api/geo/steps?${query.toString()}`);
    return resp.data;
  },

  async getStepGoal(userId?: string): Promise<{ user_id: string; goal: number }> {
    const resolved = resolveUserId(userId);
    const query = resolved ? `?user_id=${encodeURIComponent(resolved)}` : '';
    const resp = await apiClient.get(`/api/geo/steps/goal${query}`);
    return resp.data;
  },

  /**
   * Pre-aggregated history for an event metric (workouts, distances).
   *
   * An empty day here means "no workout recorded", not "no reading" -- unlike
   * steps, where a missing day is a sensor that did not sync. The response
   * says which, via `empty`/`active_days` rather than `has_gaps`.
   *
   * A metric this install does not record is a 422 naming the metric and the
   * reason, never a confident zero.
   */
  async getMetricRanges(metric: string, userId?: string, range: StepRange = 'W'): Promise<MetricRangeResponse> {
    const query = new URLSearchParams({ metric, range });
    withUserParam(query, userId);
    const resp = await apiClient.get(`/api/geo/metrics/ranges?${query.toString()}`);
    return resp.data;
  },

  /** Which metrics this install records, and why the others are absent. */
  async getMetricCatalog(): Promise<MetricCatalogResponse> {
    const resp = await apiClient.get('/api/geo/metrics/catalog');
    return resp.data;
  },

  /**
   * The caller's personal event timeline, newest first and grouped by day.
   * Steps are deliberately not here: a day bucket is not an event.
   */
  async getTimeline(userId?: string, days = 30, limit = 60): Promise<TimelineResponse> {
    const query = new URLSearchParams({ days: String(days), limit: String(limit) });
    withUserParam(query, userId);
    const resp = await apiClient.get(`/api/geo/events?${query.toString()}`);
    return resp.data;
  },

  /**
   * Pre-aggregated step history for one range.
   *
   * The server folds the daily buckets so a month, quarter or year does not
   * mean shipping 365 days to the browser and aggregating per surface.
   * `range` is validated server-side; an unknown value is a 422 naming the
   * valid set, not a silent fallback.
   */
  async getStepRanges(userId?: string, range: StepRange = 'W'): Promise<StepRangeResponse> {
    const query = new URLSearchParams({ range });
    withUserParam(query, userId);
    const resp = await apiClient.get(`/api/geo/steps/ranges?${query.toString()}`);
    return resp.data;
  },

  async setStepGoal(goal: number, userId?: string): Promise<{ user_id: string; goal: number }> {
    const resp = await apiClient.put('/api/geo/steps/goal', { goal, user_id: userId });
    return resp.data;
  },

  // --- Health hub (profiles, sleep, check-ins, nutrition) -----------------

  async getHealthProfile(): Promise<HealthProfile> {
    const resp = await apiClient.get('/api/health/profile');
    return resp.data;
  },

  async updateHealthProfile(profile: Partial<HealthProfile>): Promise<HealthProfile> {
    const resp = await apiClient.put('/api/health/profile', profile);
    return resp.data;
  },

  /** One call for the Today screen. Activity comes from geo separately. */
  async getHealthSummary(day?: string): Promise<HealthSummary> {
    const query = day ? `?day=${encodeURIComponent(day)}` : '';
    const resp = await apiClient.get(`/api/health/summary${query}`);
    return resp.data;
  },

  /** The seven days ending on `end` (today by default) against the week before. */
  async getHealthWeekly(end?: string): Promise<HealthWeekly> {
    const resp = await apiClient.get('/api/health/weekly', { params: end ? { end } : {} });
    return resp.data;
  },

  async getClinicianConsent(): Promise<ClinicianConsent> {
    const resp = await apiClient.get('/api/health/clinician-export/consent');
    return resp.data;
  },

  async updateClinicianConsent(body: { consented: boolean; include_cycle: boolean }): Promise<ClinicianConsent> {
    const resp = await apiClient.put('/api/health/clinician-export/consent', body);
    return resp.data;
  },

  /** The member's own readings for a doctor; 403 until they switched it on. */
  async getClinicianExport(days: number): Promise<ClinicianExport> {
    const resp = await apiClient.get('/api/health/clinician-export', { params: { days } });
    return resp.data;
  },

  /** Deploys, newest first; `before` is the last one already shown. */
  async getChangelog(before?: string): Promise<{ deploys: ChangelogDeploy[]; more: boolean }> {
    const resp = await apiClient.get('/api/changelog', { params: before ? { before } : {} });
    return resp.data;
  },

  /** Seasons and, when the calendar can be read, birthdays and anniversaries. */
  async getCelebrations(daysAhead: number): Promise<CelebrationCard[]> {
    const read = async (calendar: boolean): Promise<CelebrationCard[]> => {
      const resp = await apiClient.get('/api/celebrations/cards', {
        params: { days_ahead: daysAhead, include_calendar: calendar },
      });
      return resp.data?.cards ?? [];
    };
    try {
      return await read(true);
    } catch {
      // An unreadable calendar must not hide the seasons.
      return read(false);
    }
  },

  async celebrate(card: CelebrationCard, action: 'announce' | 'decorate'): Promise<void> {
    await apiClient.post(`/api/celebrations/cards/${encodeURIComponent(card.id)}/${action}`, null, {
      params: { include_calendar: card.source !== 'config' },
    });
  },

  /** The family's challenges for the week `day` falls in, with live standings. */
  async getHealthChallenges(day?: string): Promise<HealthChallengeWeek> {
    const resp = await apiClient.get('/api/health/challenges', { params: day ? { day } : {} });
    return resp.data;
  },

  async createHealthChallenge(body: {
    kind: HealthChallengeKind;
    day: string;
    target_days: number;
  }): Promise<HealthChallenge> {
    const resp = await apiClient.post('/api/health/challenges', body);
    return resp.data;
  },

  async joinHealthChallenge(id: number): Promise<HealthChallenge> {
    const resp = await apiClient.post(`/api/health/challenges/${id}/join`);
    return resp.data;
  },

  async leaveHealthChallenge(id: number): Promise<HealthChallenge> {
    const resp = await apiClient.delete(`/api/health/challenges/${id}/join`);
    return resp.data;
  },

  async deleteHealthChallenge(id: number): Promise<{ deleted: number }> {
    const resp = await apiClient.delete(`/api/health/challenges/${id}`);
    return resp.data;
  },

  async getHealthMetrics(metric: string, days = 30): Promise<HealthMetricHistory> {
    const resp = await apiClient.get(
      `/api/health/metrics/${encodeURIComponent(metric)}?days=${days}`,
    );
    return resp.data;
  },

  async addHealthMetrics(
    samples: Array<{
      metric: string;
      value: number;
      unit: string;
      recorded_at?: string;
      source?: string;
      external_id?: string;
      metadata?: Record<string, unknown>;
    }>,
  ): Promise<{ accepted: number; duplicates: number; samples: HealthMetricSample[] }> {
    const resp = await apiClient.post('/api/health/metrics', { samples });
    return resp.data;
  },

  async deleteHealthMetric(sampleId: number): Promise<{ deleted: number }> {
    const resp = await apiClient.delete(`/api/health/metrics/${sampleId}`);
    return resp.data;
  },

  async getSleep(days = 14): Promise<{ user_id: string; sessions: SleepSession[] }> {
    const resp = await apiClient.get(`/api/health/sleep?days=${days}`);
    return resp.data;
  },

  async logSleep(body: {
    night: string;
    bedtime?: string | null;
    wake_time?: string | null;
    duration_minutes?: number | null;
    efficiency?: number | null;
    quality?: number | null;
    note?: string;
    source?: string;
  }): Promise<SleepSession & { duplicate: boolean }> {
    const resp = await apiClient.post('/api/health/sleep', body);
    return resp.data;
  },

  /** Correct a saved night in place. */
  async updateSleep(sleepId: number, body: {
    night: string;
    bedtime?: string | null;
    wake_time?: string | null;
    duration_minutes?: number | null;
    efficiency?: number | null;
    quality?: number | null;
    note?: string;
    source?: string;
  }): Promise<SleepSession> {
    const resp = await apiClient.put(`/api/health/sleep/${sleepId}`, body);
    return resp.data;
  },

  /** Sleep for `night`, estimated from when this person's phones and tablets were in use. */
  async getSleepEstimate(night: string): Promise<{ estimate: SleepEstimate | null; devices: number }> {
    const resp = await apiClient.get('/api/health/sleep/estimate', { params: { night } });
    return resp.data;
  },

  async deleteSleep(sleepId: number): Promise<{ deleted: number }> {
    const resp = await apiClient.delete(`/api/health/sleep/${sleepId}`);
    return resp.data;
  },

  async saveCheckin(
    day: string,
    body: { energy?: number; mood?: number; soreness?: number; stress?: number; note?: string },
  ): Promise<HealthCheckin> {
    const resp = await apiClient.put(`/api/health/checkins/${encodeURIComponent(day)}`, body);
    return resp.data;
  },

  async getNutritionDay(day: string): Promise<NutritionDay> {
    const resp = await apiClient.get(`/api/health/nutrition/day?day=${encodeURIComponent(day)}`);
    return resp.data;
  },

  async getNutritionHistory(days = 30, end?: string): Promise<NutritionHistory> {
    const params = new URLSearchParams({ days: String(days) });
    if (end) params.set('end', end);
    const resp = await apiClient.get(`/api/health/nutrition/history?${params.toString()}`);
    return resp.data;
  },

  async getFoodEntries(day: string): Promise<{ user_id: string; entries: FoodEntry[] }> {
    const resp = await apiClient.get(`/api/health/food?day=${encodeURIComponent(day)}`);
    return resp.data;
  },

  async addFood(
    body: Partial<FoodEntry> & { day: string; name: string; meal: FoodEntry['meal']; seed_key?: string },
  ): Promise<FoodEntry & { duplicate: boolean }> {
    const resp = await apiClient.post('/api/health/food', body);
    return resp.data;
  },

  async deleteFood(entryId: number): Promise<{ deleted: number }> {
    const resp = await apiClient.delete(`/api/health/food/${entryId}`);
    return resp.data;
  },

  /** USDA seed + OpenFoodFacts search; results are per 100 g plus portion options. */
  async searchFood(
    q: string,
    limit = 10,
  ): Promise<{
    query: string;
    sources: string[];
    offline_sources: string[];
    seed: { present: boolean; results: number };
    results: FoodSearchItem[];
  }> {
    const params = new URLSearchParams({ q, limit: String(limit) });
    const resp = await apiClient.get(`/api/health/food/search?${params.toString()}`);
    return resp.data;
  },

  /** A nutrition-label photo read by the vision OCR into a draft; nothing is saved. */
  async readFoodLabelPhoto(photo: Blob): Promise<FoodLabelDraft> {
    const form = new FormData();
    form.append('image', photo, 'label.jpg');
    const resp = await apiClient.post('/api/health/food/photo', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      // The vision model runs locally and can take a minute or two.
      timeout: 300_000,
    });
    return resp.data;
  },

  async lookupBarcode(code: string): Promise<FoodSearchItem> {
    const resp = await apiClient.get(`/api/health/food/barcode/${encodeURIComponent(code)}`);
    return resp.data;
  },

  /**
   * An **estimate** of a recipe's nutrition from the USDA seed, one line per
   * ingredient. Used when a recipe states no nutrition of its own; the caller
   * must label it as an estimate, and `unknown` ingredients carry no number.
   */
  async estimateRecipeNutrition(ingredients: string[]): Promise<RecipeEstimate> {
    const resp = await apiClient.post(
      '/api/health/food/estimate',
      { ingredients },
      { timeout: 30_000 },
    );
    return resp.data;
  },

  async getHealthShares(): Promise<{ owner: string; shares: HealthShare[] }> {
    const resp = await apiClient.get('/api/health/shares');
    return resp.data;
  },

  async updateHealthShare(body: {
    viewer: string;
    scope: HealthShare['scope'];
    enabled: boolean;
  }): Promise<{ owner: string; viewer: string; scope: string; enabled: boolean }> {
    const resp = await apiClient.put('/api/health/shares', body);
    return resp.data;
  },

  async getHealthFamily(day?: string): Promise<{
    viewer: string;
    day: string;
    people: HealthFamilyPerson[];
  }> {
    const query = day ? `?day=${encodeURIComponent(day)}` : '';
    const resp = await apiClient.get(`/api/health/family${query}`);
    return resp.data;
  },

  // --- Cycle tracking (opt-in, private, owner-only by default) -----------

  async getHealthCycle(day?: string): Promise<HealthCycleState> {
    const query = day ? `?day=${encodeURIComponent(day)}` : '';
    const resp = await apiClient.get(`/api/health/cycle${query}`);
    return resp.data;
  },

  async updateHealthCycleSettings(body: {
    enabled?: boolean;
    average_cycle_length?: number | null;
    average_period_length?: number | null;
    guardian_username?: string | null;
    show_fertile_window?: boolean;
  }): Promise<HealthCycleState> {
    const resp = await apiClient.put('/api/health/cycle/settings', body);
    return resp.data;
  },

  async addHealthCyclePeriod(body: {
    start_day: string;
    end_day?: string | null;
    flow?: 'spotting' | 'light' | 'medium' | 'heavy';
    note?: string;
  }): Promise<{ period: HealthCyclePeriod; summary: HealthCycleSummary | null }> {
    const resp = await apiClient.post('/api/health/cycle/periods', body);
    return resp.data;
  },

  async deleteHealthCyclePeriod(periodId: number): Promise<void> {
    await apiClient.delete(`/api/health/cycle/periods/${periodId}`);
  },

  async getHealthCycleLog(day: string): Promise<{ day: string; log: HealthCycleLog | null }> {
    const resp = await apiClient.get(`/api/health/cycle/logs/${encodeURIComponent(day)}`);
    return resp.data;
  },

  async saveHealthCycleLog(
    day: string,
    body: {
      symptoms?: string[];
      mood?: number | null;
      energy?: number | null;
      bbt_c?: number | null;
      ovulation_test?: 'negative' | 'positive' | 'inconclusive' | null;
      note?: string;
    },
  ): Promise<{ log: HealthCycleLog }> {
    const resp = await apiClient.put(`/api/health/cycle/logs/${encodeURIComponent(day)}`, body);
    return resp.data;
  },

  async deleteHealthCycleLog(day: string): Promise<void> {
    await apiClient.delete(`/api/health/cycle/logs/${encodeURIComponent(day)}`);
  },

  /** The week's active minutes from steps, workouts, heart rate and device totals. */
  async getHealthActiveMinutes(day?: string): Promise<HealthActiveMinutes> {
    const resp = await apiClient.get('/api/health/active-minutes', { params: day ? { day } : {} });
    return resp.data;
  },

  async getHealthCheers(day?: string): Promise<HealthCheersDay> {
    const resp = await apiClient.get('/api/health/cheers', { params: day ? { day } : {} });
    return resp.data;
  },

  async sendHealthCheer(body: { to_user: string; kind: string; day: string }): Promise<HealthCheer & { duplicate: boolean }> {
    const resp = await apiClient.post('/api/health/cheers', body);
    return resp.data;
  },

  async getHealthGoals(day?: string): Promise<HealthGoalsWeek> {
    const resp = await apiClient.get('/api/health/goals', { params: day ? { day } : {} });
    return resp.data;
  },

  async createHealthGoal(body: { kind: HealthChallengeKind; day: string; target_days: number }): Promise<HealthGoalsWeek> {
    const resp = await apiClient.post('/api/health/goals', body);
    return resp.data;
  },

  async deleteHealthGoal(id: number): Promise<{ deleted: number }> {
    const resp = await apiClient.delete(`/api/health/goals/${id}`);
    return resp.data;
  },

  async getHealthStreaks(day?: string): Promise<HealthStreaks> {
    const resp = await apiClient.get('/api/health/streaks', { params: day ? { day } : {} });
    return resp.data;
  },

  /** The running fast and the last week's (adults only; `allowed: false` for a minor). */
  async getHealthFasting(): Promise<HealthFastingState> {
    const resp = await apiClient.get('/api/health/fasting');
    return resp.data;
  },

  // --- Garden hub (species, profile, locations, plants, today, care) -------

  async gardenSearch(params: { q?: string; category?: string; usda_zone?: number; limit?: number }): Promise<{
    query: string; category: string | null; usda_zone: number | null; count: number;
    results: GardenSpecies[]; seed_present: boolean;
  }> {
    const resp = await apiClient.get('/api/garden/species/search', { params });
    return resp.data;
  },

  async gardenGetSpecies(key: string): Promise<{ key: string; present: boolean; species: GardenSpecies }> {
    const resp = await apiClient.get(`/api/garden/species/${encodeURIComponent(key)}`);
    return resp.data;
  },

  async gardenListSpecies(params?: { category?: string; usda_zone?: number; limit?: number }): Promise<{
    category: string | null; usda_zone: number | null; count: number; results: GardenSpecies[]; seed_present: boolean;
  }> {
    const resp = await apiClient.get('/api/garden/species', { params });
    return resp.data;
  },

  async gardenGetProfile(): Promise<GardenProfile> {
    const resp = await apiClient.get('/api/garden/profile');
    return resp.data;
  },

  async gardenUpdateProfile(body: Partial<GardenProfile>): Promise<GardenProfile> {
    const resp = await apiClient.put('/api/garden/profile', body);
    return resp.data;
  },

  async gardenListLocations(): Promise<GardenLocation[]> {
    const resp = await apiClient.get('/api/garden/locations');
    return resp.data;
  },

  async gardenCreateLocation(body: Partial<GardenLocation>): Promise<GardenLocation> {
    const resp = await apiClient.post('/api/garden/locations', body);
    return resp.data;
  },

  async gardenPatchLocation(id: string, body: Partial<GardenLocation>): Promise<GardenLocation> {
    const resp = await apiClient.patch(`/api/garden/locations/${encodeURIComponent(id)}`, body);
    return resp.data;
  },

  async gardenDeleteLocation(id: string): Promise<void> {
    await apiClient.delete(`/api/garden/locations/${encodeURIComponent(id)}`);
  },

  async gardenListPlants(): Promise<GardenPlant[]> {
    const resp = await apiClient.get('/api/garden/plants');
    return resp.data;
  },

  async gardenCreatePlant(body: Partial<GardenPlant>): Promise<GardenPlant> {
    const resp = await apiClient.post('/api/garden/plants', body);
    return resp.data;
  },

  async gardenGetPlant(id: string): Promise<GardenPlant> {
    const resp = await apiClient.get(`/api/garden/plants/${encodeURIComponent(id)}`);
    return resp.data;
  },

  async gardenPatchPlant(id: string, body: Partial<GardenPlant>): Promise<GardenPlant> {
    const resp = await apiClient.patch(`/api/garden/plants/${encodeURIComponent(id)}`, body);
    return resp.data;
  },

  async gardenDeletePlant(id: string): Promise<void> {
    await apiClient.delete(`/api/garden/plants/${encodeURIComponent(id)}`);
  },

  async gardenToday(params?: { mine?: boolean; assigned_to?: string }): Promise<GardenTodaySummary> {
    const resp = await apiClient.get('/api/garden/today', { params });
    return resp.data;
  },

  async gardenLogCare(plantId: string, body: { action: string; performed_by?: string; source?: string; notes?: string }): Promise<{ ok: boolean; action: string; plant_id: string; logged_by: string; next_due_at: string | null }> {
    const resp = await apiClient.post(`/api/garden/plants/${encodeURIComponent(plantId)}/care`, body);
    return resp.data;
  },

  async gardenSnooze(plantId: string, params?: { still_damp?: boolean; postpone_days?: number }): Promise<{ ok: boolean; plant_id: string; still_damp: boolean; postpone_days: number; calibration_factor: number; next_due_at: string | null }> {
    const resp = await apiClient.post(`/api/garden/plants/${encodeURIComponent(plantId)}/snooze`, {}, { params });
    return resp.data;
  },

  async gardenWaterAll(
    locationId: string,
    options?: { source?: string; dueOnly?: boolean },
  ): Promise<{ ok: boolean; location_id: string; location_name: string; watered_count: number; watered: GardenPlant[] }> {
    const params: Record<string, string> = {};
    // The Garden records where a watering came from, so a scanned tag is not
    // indistinguishable from someone tapping the room button.
    if (options?.source) params.source = options.source;
    if (options?.dueOnly === false) params.due_only = 'false';
    const resp = await apiClient.post(
      `/api/garden/locations/${encodeURIComponent(locationId)}/water-all`,
      {},
      { params: Object.keys(params).length ? params : undefined },
    );
    return resp.data;
  },

  async gardenGetPlantLogs(plantId: string, limit = 100): Promise<{ plant_id: string; count: number; logs: GardenCareLog[] }> {
    const resp = await apiClient.get(`/api/garden/plants/${encodeURIComponent(plantId)}/logs`, { params: { limit } });
    return resp.data;
  },

  async gardenListCareRules(plantId: string): Promise<{ plant_id: string; rules: GardenCareRule[] }> {
    const resp = await apiClient.get(`/api/garden/plants/${encodeURIComponent(plantId)}/care-rules`);
    return resp.data;
  },

  async gardenAssignLocation(id: string, body: GardenAssignBody): Promise<GardenLocation> {
    const resp = await apiClient.patch(`/api/garden/locations/${encodeURIComponent(id)}/assign`, body);
    return resp.data;
  },

  async gardenAssignPlant(id: string, body: GardenAssignBody): Promise<GardenPlant> {
    const resp = await apiClient.patch(`/api/garden/plants/${encodeURIComponent(id)}/assign`, body);
    return resp.data;
  },

  async gardenSkylightOptions(plantId: string): Promise<GardenSkylightOptions> {
    const resp = await apiClient.get(`/api/garden/plants/${encodeURIComponent(plantId)}/skylight-options`);
    return resp.data;
  },

  async gardenCreateSkylightChore(
    plantId: string,
    body: { assignee_username: string; title?: string; repeat?: string; time?: string; stars?: number; note?: string },
  ): Promise<{ plant: GardenPlant; chore: { id: string; assignee: string; skylight_name: string; repeat: string; title: string } }> {
    const resp = await apiClient.post(`/api/garden/plants/${encodeURIComponent(plantId)}/skylight-chore`, body);
    return resp.data;
  },

  async gardenDeleteSkylightChore(plantId: string): Promise<{ plant: GardenPlant; removed_chore_id: string | null }> {
    const resp = await apiClient.delete(`/api/garden/plants/${encodeURIComponent(plantId)}/skylight-chore`);
    return resp.data;
  },

  // --- Seed Packets (Phase 9) ----------------

  async gardenListSeedPackets(params?: {
    wishlisted?: boolean;
    limit?: number;
  }): Promise<{ seed_packets: Array<{ id: string; cultivar_name: string; species_ref: string; seeds_remaining: number }>; count: number }> {
    const resp = await apiClient.get('/api/garden/seed-packets', { params });
    return resp.data;
  },

  // --- Seed Starts / Seedlings (Phase 9) ----------------

  async gardenListSeedStarts(params?: {
    seed_packet_id?: string | null;
    location_id?: string | null;
    stage?: string | null;
  }): Promise<GardenSeedStartList> {
    const resp = await apiClient.get('/api/garden/seed-starts', { params });
    return resp.data;
  },

  async gardenCreateSeedStart(body: {
    seed_packet_id?: string | null;
    location_id?: string | null;
    sowed_date: string;
    method: string;
    seeds_sown: number;
    medium?: string | null;
    heat_mat?: boolean;
    grow_light?: boolean;
    humidity_dome?: boolean;
    expected_germ_start?: string | null;
    expected_germ_end?: string | null;
    notes?: string | null;
  }): Promise<GardenSeedStart> {
    const resp = await apiClient.post('/api/garden/seed-starts', body);
    return resp.data;
  },

  async gardenGetSeedStart(startId: string): Promise<GardenSeedStart> {
    const resp = await apiClient.get(`/api/garden/seed-starts/${encodeURIComponent(startId)}`);
    return resp.data;
  },

  async gardenPatchSeedStart(startId: string, body: Partial<GardenSeedStart>): Promise<GardenSeedStart> {
    const resp = await apiClient.patch(`/api/garden/seed-starts/${encodeURIComponent(startId)}`, body);
    return resp.data;
  },

  async gardenAdvanceSeedStartStage(startId: string, stage: string): Promise<GardenSeedStart> {
    const resp = await apiClient.post(`/api/garden/seed-starts/${encodeURIComponent(startId)}/advance-stage`, {}, { params: { stage } });
    return resp.data;
  },

  async gardenPromoteSeedStart(startId: string, body: {
    category: string;
    species_ref: string;
    location_id?: string | null;
    nickname?: string | null;
    quantity?: number;
    pot_size_in?: number | null;
    pot_material?: string | null;
    has_drainage?: boolean;
    soil_mix?: string | null;
    window_direction?: string | null;
    distance_from_window?: number | null;
    planted_date?: string | null;
    notes?: string | null;
  }): Promise<{ plant: GardenPlant; seed_start: GardenSeedStart }> {
    const resp = await apiClient.post(`/api/garden/seed-starts/${encodeURIComponent(startId)}/promote`, body);
    return resp.data;
  },

  async gardenDeleteSeedStart(startId: string): Promise<void> {
    await apiClient.delete(`/api/garden/seed-starts/${encodeURIComponent(startId)}`);
  },

  // --- Seed Advisor ---

  async gardenSeedAdvisorSummary(): Promise<GardenSeedAdvisorSummary> {
    const resp = await apiClient.get('/api/garden/seed-advisor/summary');
    return resp.data;
  },

  async gardenSeedAdvisorSowNow(limit?: number): Promise<{ suggestions: GardenSowNowSuggestion[] }> {
    const resp = await apiClient.get('/api/garden/seed-advisor/sow-now', { params: { limit } });
    return resp.data;
  },

  async gardenSeedAdvisorSowNext(weeks_ahead?: number, limit?: number): Promise<{ suggestions: GardenSowNextSuggestion[] }> {
    const resp = await apiClient.get('/api/garden/seed-advisor/sow-next', { params: { weeks_ahead, limit } });
    return resp.data;
  },

  async gardenSeedAdvisorNewCultivars(limit?: number): Promise<{ recommendations: GardenNewCultivarRecommendation[] }> {
    const resp = await apiClient.get('/api/garden/seed-advisor/new-cultivars', { params: { limit } });
    return resp.data;
  },

  async gardenStreaks(): Promise<GardenStreaks> {
    const resp = await apiClient.get('/api/garden/streaks');
    return resp.data;
  },

  async gardenNoticesTest(body: Record<string, never> = {}): Promise<GardenNoticeTest> {
    const resp = await apiClient.post('/api/garden/notices/test', body);
    return resp.data;
  },

  // --- Weather-smart care & unknown species lookup (Phase 3) ----------------

  async gardenSpeciesLookup(body: { name: string; category?: string | null }): Promise<{
    draft: boolean; source: string; species: GardenSpecies; warnings: string[];
  }> {
    const resp = await apiClient.post('/api/garden/species/lookup', body);
    return resp.data;
  },

  async gardenSaveCustomSpecies(body: GardenCustomSpeciesIn): Promise<{
    ok: boolean; key: string; source: string; warnings: string[];
  }> {
    const resp = await apiClient.post('/api/garden/species/custom', body);
    return resp.data;
  },

  async gardenDeleteCustomSpecies(key: string): Promise<{ ok: boolean; key: string }> {
    const resp = await apiClient.delete(`/api/garden/species/custom/${encodeURIComponent(key)}`);
    return resp.data;
  },

  // --- Harvest log (Phase 4) ----------------

  async gardenLogHarvest(plantId: string, body: {
    plant_id: string;
    harvested_at?: string | null;
    harvested_by?: string | null;
    quantity?: number;
    unit?: string;
    disposition?: string;
    notes?: string | null;
  }): Promise<{
    ok: boolean;
    harvest_id: string;
    plant_id: string;
    harvested_at: string;
    harvested_by: string | null;
    quantity: number;
    unit: string;
    disposition: string;
    plant: unknown;
  }> {
    const resp = await apiClient.post(`/api/garden/plants/${encodeURIComponent(plantId)}/harvest`, body);
    return resp.data;
  },

  async gardenListHarvests(params?: {
    plant_id?: string | null;
    days?: number | null;
    disposition?: string | null;
  }): Promise<{
    count: number;
    filters: { plant_id?: string | null; days?: number | null; disposition?: string | null };
    harvests: HarvestLogOut[];
    totals: unknown[];
  }> {
    const resp = await apiClient.get('/api/garden/harvests', { params });
    return resp.data;
  },

  async gardenDeleteHarvest(harvestId: string): Promise<void> {
    await apiClient.delete(`/api/garden/harvests/${encodeURIComponent(harvestId)}`);
  },

  async gardenHarvestReady(): Promise<{
    count: number;
    ready: HarvestReadyItem[];
  }> {
    const resp = await apiClient.get('/api/garden/harvest/ready');
    return resp.data;
  },

  // --- Recipe matches & draft (Phase 4) ----------------

  async gardenRecipeMatches(): Promise<{
    ready_ingredients: HarvestReadyItem[];
    matches: RecipeMatch[];
  }> {
    const resp = await apiClient.get('/api/garden/recipes/matches');
    return resp.data;
  },

  async gardenRecipeDraft(body: {
    ingredients?: string[];
    focus_crop?: string;
    servings?: number;
  }): Promise<{
    status: string;
    draft: boolean;
    servings: number;
    ingredients: string[];
    focus_crop: string;
    markdown: string;
    note: string;
  }> {
    const resp = await apiClient.post('/api/garden/recipes/draft', body);
    return resp.data;
  },

  // --- Garden Planner (Phase 5) ----------------

  async gardenDetectZone(): Promise<ZoneDetectResponse> {
    const resp = await apiClient.post('/api/garden/profile/detect-zone');
    return resp.data;
  },

  async gardenListPantryGoals(params?: { season_year?: number | null }): Promise<{
    count: number;
    goals: PantryGoalOut[];
  }> {
    const resp = await apiClient.get('/api/garden/pantry-goals', { params });
    return resp.data;
  },

  async gardenCreatePantryGoal(body: PantryGoalIn): Promise<PantryGoalOut> {
    const resp = await apiClient.post('/api/garden/pantry-goals', body);
    return resp.data;
  },

  async gardenPatchPantryGoal(goalId: string, body: Partial<PantryGoalIn>): Promise<PantryGoalOut> {
    const resp = await apiClient.patch(`/api/garden/pantry-goals/${encodeURIComponent(goalId)}`, body);
    return resp.data;
  },

  async gardenDeletePantryGoal(goalId: string): Promise<void> {
    await apiClient.delete(`/api/garden/pantry-goals/${encodeURIComponent(goalId)}`);
  },

  async gardenCalculatePantryGoal(params: {
    item: string;
    crop_refs?: string | null;
    target_qty: number;
    unit?: string;
    method?: string;
  }): Promise<PantryGoalCalcResponse> {
    const resp = await apiClient.get('/api/garden/pantry-goals/calculate', { params });
    return resp.data;
  },

  async gardenListPlans(params?: { status?: string | null; season?: string | null }): Promise<{
    count: number;
    plans: GardenPlanOut[];
  }> {
    const resp = await apiClient.get('/api/garden/plans', { params });
    return resp.data;
  },

  async gardenCreatePlan(body: GardenPlanIn): Promise<GardenPlanOut> {
    const resp = await apiClient.post('/api/garden/plans', body);
    return resp.data;
  },

  async gardenGetPlan(planId: string): Promise<{
    plan: GardenPlanOut;
    cells: PlanCellOut[];
  }> {
    const resp = await apiClient.get(`/api/garden/plans/${encodeURIComponent(planId)}`);
    return resp.data;
  },

  async gardenPatchPlan(planId: string, body: Partial<GardenPlanIn>): Promise<GardenPlanOut> {
    const resp = await apiClient.patch(`/api/garden/plans/${encodeURIComponent(planId)}`, body);
    return resp.data;
  },

  async gardenDeletePlan(planId: string): Promise<void> {
    await apiClient.delete(`/api/garden/plans/${encodeURIComponent(planId)}`);
  },

  async gardenListPlanCells(planId: string, bedId: string): Promise<{
    plan_id: string;
    bed_id: string;
    cells: PlanCellOut[];
  }> {
    const resp = await apiClient.get(`/api/garden/plans/${encodeURIComponent(planId)}/beds/${encodeURIComponent(bedId)}/cells`);
    return resp.data;
  },

  async gardenUpsertPlanCells(planId: string, bedId: string, cells: PlanCellIn[]): Promise<{
    plan_id: string;
    bed_id: string;
    cells_upserted: number;
  }> {
    const resp = await apiClient.put(`/api/garden/plans/${encodeURIComponent(planId)}/beds/${encodeURIComponent(bedId)}/cells`, cells);
    return resp.data;
  },

  async gardenAutoArrange(planId: string, bedId: string, body?: { species_refs?: string[]; apply?: boolean }): Promise<{
    plan_id: string;
    bed_id: string;
    placements: GardenPlacement[];
    checks?: GardenPlanCheck[];
    warning_count?: number;
    applied?: boolean;
  }> {
    const resp = await apiClient.post(`/api/garden/plans/${encodeURIComponent(planId)}/beds/${encodeURIComponent(bedId)}/auto-arrange`, body ?? {});
    return resp.data;
  },

  async gardenPlanChecks(planId: string): Promise<{
    plan_id: string;
    checks: GardenPlanCheck[];
    warning_count: number;
  }> {
    const resp = await apiClient.get(`/api/garden/plans/${encodeURIComponent(planId)}/checks`);
    return resp.data;
  },

  async gardenPlanTimeline(planId: string): Promise<PlanTimelineResponse> {
    const resp = await apiClient.get(`/api/garden/plans/${encodeURIComponent(planId)}/timeline`);
    return resp.data;
  },

  async gardenPlannerSizing(params: {
    mode?: string;
    family_size?: number;
    species_refs?: string | null;
  }): Promise<PlannerSizingResponse> {
    const resp = await apiClient.get('/api/garden/planner/sizing', { params });
    return resp.data;
  },

  // --- Harvest forecast, preservation & Put-Up Pantry (Phase 6) ----

  async gardenHarvestForecast(params?: { days?: number }): Promise<HarvestForecastResponse> {
    const resp = await apiClient.get('/api/garden/harvest/forecast', { params });
    return resp.data;
  },

  async gardenPreservationAdvice(params?: { days?: number }): Promise<PreservationAdviceResponse> {
    const resp = await apiClient.get('/api/garden/preservation/advice', { params });
    return resp.data;
  },

  // --- Preservation Tools (Phase 9) ----
  async gardenCanningRuleOfThumb(body: CanningRuleOfThumbIn): Promise<CanningRuleOfThumbResult> {
    const resp = await apiClient.post('/api/garden/preservation/canning/rule-of-thumb', body);
    return resp.data;
  },

  async gardenCanningChecklist(body: CanningChecklistIn): Promise<CanningChecklistResult> {
    const resp = await apiClient.post('/api/garden/preservation/canning/checklist', body);
    return resp.data;
  },

  async gardenCanningAltitude(): Promise<CanningAltitude> {
    return (await apiClient.get('/api/garden/preservation/altitude')).data;
  },

  /** Start the timer of one canning step. */
  async gardenCanningStartTimer(body: CanningChecklistIn & { step_number: number }): Promise<{ scheduled: boolean; timer_minutes: number }> {
    return (await apiClient.post('/api/garden/preservation/canning/checklist/start-timer', body)).data;
  },

  /** Remind me in 24 hours to check that the jars sealed. */
  async gardenCanningSealCheck(): Promise<{ scheduled: boolean }> {
    return (await apiClient.post('/api/garden/preservation/canning/seal-check', {})).data;
  },

  async gardenTinctureRatio(body: TinctureRatioIn): Promise<TinctureRatioResult> {
    const resp = await apiClient.post('/api/garden/preservation/tincture', body);
    return resp.data;
  },

  async gardenOxymelRatio(body: OxymelRatioIn): Promise<OxymelRatioResult> {
    const resp = await apiClient.post('/api/garden/preservation/oxymel', body);
    return resp.data;
  },

  async gardenGlyceriteRatio(body: GlyceriteRatioIn): Promise<GlyceriteRatioResult> {
    const resp = await apiClient.post('/api/garden/preservation/glycerite', body);
    return resp.data;
  },

  async gardenInfusedOilRatio(body: InfusedOilRatioIn): Promise<InfusedOilRatioResult> {
    const resp = await apiClient.post('/api/garden/preservation/infused-oil', body);
    return resp.data;
  },

  async gardenSalveRatio(body: SalveRatioIn): Promise<SalveRatioResult> {
    const resp = await apiClient.post('/api/garden/preservation/salve', body);
    return resp.data;
  },

  /** Remind me when a tincture or oil is ready to strain. */
  async gardenStrainReminder(body: { name: string; days: number }): Promise<{ scheduled: boolean }> {
    return (await apiClient.post('/api/garden/preservation/strain-reminder', body)).data;
  },

  async gardenBrineCalculator(body: BrineCalculatorIn): Promise<BrineCalculatorResult> {
    const resp = await apiClient.post('/api/garden/preservation/brine', body);
    return resp.data;
  },

  async gardenDehydrationGuide(body: DehydrationGuideIn): Promise<DehydrationGuideResult> {
    const resp = await apiClient.post('/api/garden/preservation/dehydration', body);
    return resp.data;
  },

  async gardenPreservationSupplies(): Promise<PreservationSupplies> {
    const resp = await apiClient.get('/api/garden/preservation/supplies');
    return resp.data;
  },

  async gardenListPantryBatches(params?: { goal_id?: string | null; include_empty?: boolean }): Promise<PantryViewResponse> {
    const resp = await apiClient.get('/api/garden/pantry-batches', { params });
    return resp.data;
  },

  async gardenCreatePantryBatch(body: PantryBatchIn): Promise<PantryBatch> {
    const resp = await apiClient.post('/api/garden/pantry-batches', body);
    return resp.data;
  },

  async gardenPatchPantryBatch(batchId: string, body: Partial<PantryBatchIn>): Promise<PantryBatch> {
    const resp = await apiClient.patch(`/api/garden/pantry-batches/${encodeURIComponent(batchId)}`, body);
    return resp.data;
  },

  /** Take something out of the pantry. Every family role may do this. */
  async gardenUsePantryBatch(batchId: string, qtyUsed = 1): Promise<PantryBatch> {
    const resp = await apiClient.post(`/api/garden/pantry-batches/${encodeURIComponent(batchId)}/use`, { qty_used: qtyUsed });
    return resp.data;
  },

  async gardenDeletePantryBatch(batchId: string): Promise<void> {
    await apiClient.delete(`/api/garden/pantry-batches/${encodeURIComponent(batchId)}`);
  },

  // --- Root-cellar curing tracker ---

  async gardenListCuringEntries(params?: { include_done?: boolean }): Promise<CuringViewResponse> {
    const resp = await apiClient.get('/api/garden/curing', { params });
    return resp.data;
  },

  async gardenListCuringProfiles(): Promise<{ profiles: import('../types/api').CuringProfile[] }> {
    const resp = await apiClient.get('/api/garden/curing/profiles');
    return resp.data;
  },

  async gardenCreateCuringEntry(body: CuringEntryIn): Promise<CuringEntry> {
    const resp = await apiClient.post('/api/garden/curing', body);
    return resp.data;
  },

  async gardenPatchCuringEntry(entryId: string, body: Partial<CuringEntryIn>): Promise<CuringEntry> {
    const resp = await apiClient.patch(`/api/garden/curing/${encodeURIComponent(entryId)}`, body);
    return resp.data;
  },

  async gardenDeleteCuringEntry(entryId: string): Promise<void> {
    await apiClient.delete(`/api/garden/curing/${encodeURIComponent(entryId)}`);
  },

  // --- Herbal Batches ---

  async gardenListHerbalBatches(params?: { herb_key?: string | null; include_empty?: boolean }): Promise<HerbalBatch[]> {
    const resp = await apiClient.get('/api/garden/herbal-batches', { params });
    return resp.data;
  },

  async gardenCreateHerbalBatch(body: HerbalBatchIn): Promise<HerbalBatch> {
    const resp = await apiClient.post('/api/garden/herbal-batches', body);
    return resp.data;
  },

  async gardenPatchHerbalBatch(batchId: string, body: HerbalBatchPatch): Promise<HerbalBatch> {
    const resp = await apiClient.patch(`/api/garden/herbal-batches/${encodeURIComponent(batchId)}`, body);
    return resp.data;
  },

  /** Use some of a herbal batch. Every family role may do this. */
  async gardenUseHerbalBatch(batchId: string, qtyUsed = 1): Promise<HerbalBatch> {
    const resp = await apiClient.post(`/api/garden/herbal-batches/${encodeURIComponent(batchId)}/use`, { qty_used: qtyUsed });
    return resp.data;
  },

  async gardenDeleteHerbalBatch(batchId: string): Promise<void> {
    await apiClient.delete(`/api/garden/herbal-batches/${encodeURIComponent(batchId)}`);
  },

  // --- Herbal Guide (Herbal Tracker) ---

  /** Get the full herbal remedy catalog (herbs, preparation methods, seed suggestions). */
  async gardenGetHerbalCatalog(): Promise<HerbalCatalog> {
    const resp = await apiClient.get('/api/garden/herbal/catalog');
    return resp.data;
  },

  /** Get a single herb's entry from the catalog. */
  async gardenGetHerb(key: string): Promise<HerbalCatalogHerb> {
    const resp = await apiClient.get(`/api/garden/herbal/herbs/${encodeURIComponent(key)}`);
    return resp.data;
  },

  /** Get harvest window status for herbs. */
  async gardenGetHarvestWindows(herbKeys?: string[]): Promise<HarvestWindowStatus[]> {
    const params = herbKeys ? { herb_keys: herbKeys } : undefined;
    const resp = await apiClient.get('/api/garden/herbal/harvest-windows', { params });
    return resp.data;
  },

  /** Get herb seed suggestions from the catalog. */
  async gardenGetSeedSuggestions(): Promise<HerbalSeedSuggestion[]> {
    const resp = await apiClient.get('/api/garden/herbal/seed-suggestions');
    return resp.data;
  },

  /** Get preparation method descriptions from the catalog. */
  async gardenGetPreparationMethods(): Promise<Record<string, HerbalPreparationMethod>> {
    const resp = await apiClient.get('/api/garden/herbal/preparation-methods');
    return resp.data;
  },

  /** Get remedy suggestions matched to household's growing/stored herbs. */
  async gardenGetRemedySuggestions(params?: { max_results?: number; include_stored?: boolean }): Promise<RemedySuggestion[]> {
    const resp = await apiClient.get('/api/garden/herbal/remedies/suggest', { params });
    return resp.data;
  },

  // --- Photos, Plant ID & Plant Doctor (Phase 7) ----------------

  /** Snap-to-add: identify a plant or seed packet; nothing is created. */
  async gardenIdentifyPhoto(photo: Blob): Promise<GardenIdentifyResult> {
    const form = new FormData();
    form.append('image', photo, 'plant.jpg');
    const resp = await apiClient.post('/api/garden/vision/identify', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 300_000,
    });
    return resp.data;
  },

  /** Plant Doctor: a diagnosis from a leaf photo plus this plant's history. */
  async gardenDiagnosePlant(plantId: string, photo: Blob, symptoms?: string): Promise<GardenDiagnoseResult> {
    const form = new FormData();
    form.append('image', photo, 'leaf.jpg');
    if (symptoms) form.append('symptoms', symptoms);
    const resp = await apiClient.post(
      `/api/garden/plants/${encodeURIComponent(plantId)}/diagnose`,
      form,
      { headers: { 'Content-Type': 'multipart/form-data' }, timeout: 300_000 },
    );
    return resp.data;
  },

  /** A growth-journal photo. Every family role may add one. */
  async gardenUploadPlantPhoto(
    plantId: string,
    photo: Blob,
    options?: { notes?: string; kind?: 'progress' | 'diagnosis' },
  ): Promise<GardenPhotoUploadResult> {
    const form = new FormData();
    form.append('image', photo, 'growth.jpg');
    if (options?.notes) form.append('notes', options.notes);
    if (options?.kind) form.append('kind', options.kind);
    const resp = await apiClient.post(
      `/api/garden/plants/${encodeURIComponent(plantId)}/photos`,
      form,
      { headers: { 'Content-Type': 'multipart/form-data' }, timeout: 300_000 },
    );
    return resp.data;
  },

  async gardenListPlantPhotos(plantId: string): Promise<GardenPhotoList> {
    const resp = await apiClient.get(`/api/garden/plants/${encodeURIComponent(plantId)}/photos`);
    return resp.data;
  },

  async gardenDeletePlantPhoto(plantId: string, photoId: string): Promise<void> {
    await apiClient.delete(
      `/api/garden/plants/${encodeURIComponent(plantId)}/photos/${encodeURIComponent(photoId)}`,
    );
  },

  /** Where a photo's cached thumbnail is served from (no Nextcloud round-trip). */
  gardenPlantPhotoThumbUrl(plantId: string, photoId: string): string {
    return `/api/garden/plants/${encodeURIComponent(plantId)}/photos/${encodeURIComponent(photoId)}/thumb`;
  },

  // --- Home Hub hardware (Phase 8) -----------------------------

  /** What garden hardware Home Hub has; `has_any_hardware` gates the whole UI. */
  async gardenHardwareDiscover(fresh = false): Promise<GardenHardwareDiscovery> {
    const resp = await apiClient.get('/api/garden/hardware/discover', {
      params: fresh ? { fresh: 'true' } : undefined,
    });
    return resp.data;
  },

  async gardenListBindings(params?: { plant_id?: string; location_id?: string }): Promise<GardenBindingList> {
    const resp = await apiClient.get('/api/garden/bindings', { params });
    return resp.data;
  },

  async gardenSaveBinding(
    targetKind: 'plant' | 'location',
    targetId: string,
    body: GardenBindingIn,
  ): Promise<GardenHomeHubBinding> {
    const resp = await apiClient.put(
      `/api/garden/bindings/${targetKind}/${encodeURIComponent(targetId)}`,
      body,
    );
    return resp.data;
  },

  async gardenDeleteBinding(targetKind: 'plant' | 'location', targetId: string): Promise<void> {
    await apiClient.delete(`/api/garden/bindings/${targetKind}/${encodeURIComponent(targetId)}`);
  },

  /** Open a bound valve; the Garden enforces the caps and the rain interlock. */
  async gardenRunValve(bindingId: string, body?: { minutes?: number; override_rain?: boolean }): Promise<GardenValveRun> {
    const resp = await apiClient.post(
      `/api/garden/bindings/${encodeURIComponent(bindingId)}/valve/run`,
      body ?? {},
    );
    return resp.data;
  },

  async gardenStopValve(bindingId: string): Promise<{ binding_id: string; stopped: boolean }> {
    const resp = await apiClient.post(`/api/garden/bindings/${encodeURIComponent(bindingId)}/valve/stop`);
    return resp.data;
  },

  /** Scan an NFC/QR tag: which plant or bed, and what it is owed. */
  async gardenScanTag(tagId: string): Promise<GardenTagScan> {
    const resp = await apiClient.get(`/api/garden/tags/${encodeURIComponent(tagId)}`);
    return resp.data;
  },

  /** The family's Calibre library: search, by tag, or untagged. */
  async libraryBooks(params: { q?: string; tag?: string; untagged?: boolean; limit?: number; offset?: number }): Promise<{ total: number; books: LibraryBook[] }> {
    const resp = await apiClient.get('/api/library/books', { params });
    return resp.data;
  },

  async libraryTags(): Promise<{ tags: { name: string; books: number }[] }> {
    const resp = await apiClient.get('/api/library/tags');
    return resp.data;
  },

  /** Copies, other editions, books with no file or only PDF, and untagged books. */
  async libraryAudit(): Promise<LibraryAudit> {
    const resp = await apiClient.get('/api/library/audit', { timeout: 120_000 });
    return resp.data;
  },

  /** Add and remove tags on one book (admins). */
  async libraryTagBook(id: number, add: string[], remove: string[]): Promise<{ book_id: number; tags: string[] }> {
    const resp = await apiClient.post(`/api/library/books/${id}/tags`, { add, remove }, { timeout: 180_000 });
    return resp.data;
  },

  /** Everything Jarvis can find about a book file before adding it (admins); nothing is saved. */
  async libraryInspectBook(file: File): Promise<BookInspection> {
    const form = new FormData();
    form.append('file', file);
    const resp = await apiClient.post('/api/library/books/inspect', form, { headers: { 'Content-Type': 'multipart/form-data' }, timeout: 120_000 });
    return resp.data;
  },

  /** Add a book to the library (admins): the file, with title, authors, tags, series and comments. */
  /** The reply says what Jarvis filled in, or (identified false) that it could not identify the book. */
  async libraryAddBook(form: FormData): Promise<{
    book_id: number; title: string; tags: string[]; path: string;
    identified?: boolean; filled?: Record<string, string>; message?: string; catalogues?: BookCatalogueReport;
  }> {
    const resp = await apiClient.post('/api/library/books', form, { headers: { 'Content-Type': 'multipart/form-data' }, timeout: 600_000 });
    return resp.data;
  },

  /** The book catalogues (Google Books, Open Library) as they apply to the caller, with each one's last answer. */
  async libraryCatalogues(): Promise<BookCatalogues> {
    const resp = await apiClient.get('/api/library/catalogues', { timeout: 30_000 });
    return resp.data;
  },

  /** The Test button on a book catalogue card: one lookup with the typed (else saved) key or email. */
  async testBookCatalogue(body: { source: BookCatalogueId; api_key?: string; contact_email?: string }): Promise<BookCatalogueTest> {
    const resp = await apiClient.post('/api/users/me/book-metadata/test', body, { timeout: 30_000 });
    return resp.data;
  },

  /** Books and documents about a topic (a Calibre tag or a Resources/<Topic>/ folder), and passages for `q`. */
  async getResources(topic: string, q?: string): Promise<TopicResources> {
    const resp = await apiClient.get('/api/resources', { params: { topic, ...(q ? { q } : {}) } });
    return resp.data;
  },

  async getFastingTraditions(): Promise<FastingTraditions> {
    const resp = await apiClient.get('/api/health/fasting/traditions');
    return resp.data;
  },

  async startHealthFast(body: {
    started_at?: string;
    target_hours?: number | null;
    kind?: string | null;
    until?: string | null;
    days?: number | null;
    intention?: string | null;
    notify_shared?: boolean;
    prayer_reminders?: boolean;
  }): Promise<HealthFast> {
    const resp = await apiClient.post('/api/health/fasting/start', body);
    return resp.data;
  },

  /** Correct when the running fast began (a planned end moves with it). */
  async adjustHealthFast(startedAt: string): Promise<HealthFast> {
    const resp = await apiClient.patch('/api/health/fasting/active', { started_at: startedAt });
    return resp.data;
  },

  async stopHealthFast(body: { ended_at?: string } = {}): Promise<HealthFast> {
    const resp = await apiClient.post('/api/health/fasting/stop', body);
    return resp.data;
  },

  async deleteHealthFast(id: number): Promise<{ deleted: number }> {
    const resp = await apiClient.delete(`/api/health/fasting/${id}`);
    return resp.data;
  },

  async exportHealth(): Promise<Record<string, unknown>> {
    const resp = await apiClient.get('/api/health/export');
    return resp.data;
  },

  async getGoals(userId?: string): Promise<{ user_id: string; goals: ActivityGoals }> {
    const resolved = resolveUserId(userId);
    const query = resolved ? `?user_id=${encodeURIComponent(resolved)}` : '';
    const resp = await apiClient.get(`/api/geo/goals${query}`);
    return resp.data;
  },

  async updateGoals(
    goals: Partial<ActivityGoals>,
    userId?: string
  ): Promise<{ user_id: string; goals: ActivityGoals }> {
    const resp = await apiClient.put('/api/geo/goals', { goals, user_id: userId });
    return resp.data;
  },

  /** Queue a song; it is written on the audio server and polled with getSong. */
  async startSong(payload: { prompt: string; duration_s: number; structure: string; seed?: number }): Promise<SongJob> {
    const resp = await apiClient.post('/api/music/songs', payload, { timeout: 30_000 });
    return resp.data.job;
  },

  async getSong(id: string): Promise<SongJob> {
    const resp = await apiClient.get(`/api/music/songs/${encodeURIComponent(id)}`, { timeout: 30_000 });
    return resp.data.job;
  },

  async cancelSong(id: string): Promise<SongJob> {
    const resp = await apiClient.delete(`/api/music/songs/${encodeURIComponent(id)}`);
    return resp.data.job;
  },

  async joinTalkCall(token: string, as_user?: 'admin'): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/talk/call', { token, as_user });
    return resp.data;
  },

  async leaveTalkCall(token: string, as_user?: 'admin'): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/talk/call', { token, leave: true, as_user });
    return resp.data;
  },

  /** The family calls that currently have someone in them. */
  async getActiveCalls(): Promise<ActiveCall[]> {
    return (await this.getCallList()).calls;
  },

  /**
   * The family calls, and with `deviceKey` whether this device answers
   * drop-ins by itself (a parent may switch it from another phone).
   */
  async getCallList(deviceKey?: string): Promise<{ calls: ActiveCall[]; deviceDropIn?: boolean; deviceDropInVideo?: boolean }> {
    const query = deviceKey ? `?device_key=${encodeURIComponent(deviceKey)}` : '';
    const resp = await apiClient.get(`/api/communication/calls${query}`);
    const data = resp.data ?? {};
    return {
      calls: Array.isArray(data.calls) ? data.calls : [],
      deviceDropIn: typeof data.device_drop_in === 'boolean' ? data.device_drop_in : undefined,
      deviceDropInVideo: typeof data.device_drop_in_video === 'boolean' ? data.device_drop_in_video : undefined,
    };
  },

  /** Who may drop in on you (and, for a parent, on each child), with their devices. */
  async getDropInSettings(): Promise<DropInSettings> {
    const resp = await apiClient.get('/api/communication/calls/drop-in');
    return resp.data;
  },

  async setDropInList(username: string, allowFrom: string[]): Promise<void> {
    await apiClient.put(`/api/communication/calls/drop-in/${encodeURIComponent(username)}`, { allow_from: allowFrom });
  },

  async setDeviceDropIn(username: string, deviceKey: string, dropIn: boolean): Promise<void> {
    await apiClient.put(
      `/api/communication/calls/drop-in/${encodeURIComponent(username)}/devices/${encodeURIComponent(deviceKey)}`,
      { drop_in: dropIn },
    );
  },

  /** Whether one of ``username``'s devices turns its camera on by itself on a video drop-in. */
  async setDeviceDropInVideo(username: string, deviceKey: string, on: boolean): Promise<void> {
    await apiClient.put(
      `/api/communication/calls/drop-in/${encodeURIComponent(username)}/devices/${encodeURIComponent(deviceKey)}`,
      { drop_in_video: on },
    );
  },

  /** Queue firmware updates for all Echos that have an update available (one at a time). */
  async updateAllEchos(): Promise<{ queued: number }> {
    const resp = await apiClient.post('/api/homehub/echo_ota/update_all', {});
    return resp.data ?? { queued: 0 };
  },

  /** Every device's firmware, what is offered, and whether the hub can install it (admin only). */
  async getFirmware(): Promise<FirmwareReport> {
    const resp = await apiClient.get('/api/firmware', { timeout: 30000 });
    return resp.data ?? { devices: [], installing: 0 };
  },

  /** Install the offered version on one update entity (an ESPHome node compiles and flashes it). */
  async installFirmware(entityId: string): Promise<{ started: boolean }> {
    const resp = await apiClient.post('/api/firmware/install', { entity_id: entityId }, { timeout: 60000 });
    return resp.data ?? { started: false };
  },

  /** Tell a device with no update entity (Tasmota) to fetch and flash the image at its own update address. */
  async upgradeDeviceFirmware(deviceId: string): Promise<{ reply?: unknown }> {
    const resp = await apiClient.post(
      `/api/firmware/${encodeURIComponent(deviceId)}/upgrade`,
      undefined,
      { timeout: 120000 },
    );
    return resp.data ?? {};
  },

  /** Ring the conversation's other members for a call you just started; ``video`` rings it as a video call. */
  async ringCall(room: string, opts: { video?: boolean } = {}): Promise<{ ringing: string[]; reason?: string }> {
    const resp = await apiClient.post(`/api/communication/calls/${encodeURIComponent(room)}/ring`, { video: Boolean(opts.video) });
    const data = resp.data ?? {};
    return {
      ringing: Array.isArray(data.ringing) ? data.ringing : [],
      reason: typeof data.reason === 'string' ? data.reason : undefined,
    };
  },

  /** Stop a call ringing you, and let the caller know. */
  async declineCall(room: string): Promise<void> {
    await apiClient.post(`/api/communication/calls/${encodeURIComponent(room)}/decline`);
  },

  async getStars(userId?: string): Promise<StarsResponse> {
    const query = new URLSearchParams();
    withUserParam(query, userId);
    const resp = await apiClient.get(`/api/geo/stars?${query.toString()}`);
    return resp.data;
  },

  async getAllowances(userId?: string): Promise<AllowancesResponse> {
    const query = new URLSearchParams();
    withUserParam(query, userId);
    const resp = await apiClient.get(`/api/geo/allowances?${query.toString()}`);
    return resp.data;
  },

  async getAwards(userId?: string): Promise<AwardsResponse> {
    const query = new URLSearchParams();
    withUserParam(query, userId);
    const resp = await apiClient.get(`/api/geo/awards?${query.toString()}`);
    return resp.data;
  },

  async grantStars(payload: {
    user_id: string;
    stars: number;
    reason?: string;
    note?: string;
  }): Promise<StarGrant> {
    const resp = await apiClient.post('/api/geo/stars', payload);
    return resp.data;
  },

  /**
   * Admin grant that mirrors into the target's Skylight account.
   *
   * The target is the path, never a body field: a body `user_id` could disagree
   * with the URL and there would be no way to tell which one the stars went to.
   * The ledger write and the mirror are reported apart, so an admin surface can
   * say "recorded, mirror failed" instead of guessing.
   */
  async grantStarsForUser(
    userId: string,
    payload: {
      stars: number;
      reason?: string;
      note?: string;
      mirror_to_skylight?: boolean;
    },
  ): Promise<AdminStarGrantResponse> {
    const resp = await apiClient.post(
      `/api/admin/users/${encodeURIComponent(userId)}/stars`,
      payload,
    );
    return resp.data;
  },

  async getAchievements(userId?: string, days = 30): Promise<AchievementsResponse> {
    const query = new URLSearchParams({ days: String(days) });
    withUserParam(query, userId);
    const resp = await apiClient.get(`/api/geo/achievements?${query.toString()}`);
    return resp.data;
  },

  // Activity trends: reading data never generates an analysis.
  async getActivityTrends(userId?: string, days = 7, refresh = false): Promise<ActivityTrendsResponse> {
    const params = new URLSearchParams({ days: String(days) });
    withUserParam(params, userId);
    if (refresh) params.set('refresh', 'true');
    const resp = await apiClient.get(`/api/geo/trends/activity?${params.toString()}`);
    return resp.data;
  },

  // Explicit opt-in analysis. Only call this when the user asks for it.
  async analyzeActivityTrends(userId?: string, days = 7, refresh = false): Promise<ActivityTrendsResponse> {
    const params = new URLSearchParams({ days: String(days) });
    withUserParam(params, userId);
    if (refresh) params.set('refresh', 'true');
    const resp = await apiClient.post(`/api/geo/trends/activity/analyze?${params.toString()}`);
    return resp.data;
  },

  // Opt-in shared activity. The server enforces audiences; the client only
  // ever requests what the viewer is allowed to see.
  async getActivitySummary(window: ActivityWindow = 'week'): Promise<ActivitySummaryResponse> {
    const resp = await apiClient.get('/api/geo/activity/summary', { params: { window } });
    return resp.data;
  },

  async getActivityFeed(window: ActivityWindow = 'week'): Promise<ActivityFeedResponse> {
    const resp = await apiClient.get('/api/geo/activity/feed', { params: { window } });
    return resp.data;
  },

  // Speech-to-Text
  async transcribeAudio(audioBlob: Blob, model = '', language = 'en'): Promise<{ status: string; transcript: string }> {
    const formData = new FormData();
    formData.append('audio', audioBlob, 'recording.wav');
    // No code-side model name: the gateway resolves stt_model when this is empty.
    if (model) formData.append('model', model);
    formData.append('language', language);
    const resp = await apiClient.post('/api/stt/transcribe', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return resp.data;
  },

  // Voice Commands
  async executeVoiceCommand(transcript: string, userId: string, entityId?: string): Promise<{ status: string; message: string; transcript?: string }> {
    const resp = await apiClient.post('/api/voice/command', {
      transcript,
      user_id: userId,
      entity_id: entityId,
    });
    return resp.data;
  },

  async testConnection(service: string, config: Record<string, unknown>): Promise<{ status: 'SUCCESS' | 'ERROR'; message?: string }> {
    const resp = await apiClient.post('/api/auth/test-connection', { service, config });
    return resp.data;
  },

  /** Which Music Assistant the signed-in person uses and whether it answers (never a token). */
  async getMusicAssistantStatus(): Promise<MusicAssistantStatus> {
    const resp = await apiClient.get('/api/auth/music-assistant/status');
    return resp.data;
  },

  async getWorkspaces(): Promise<Workspace[]> {
    const resp = await apiClient.get<WorkspaceListResponse>('/api/workspaces');
    return normalizeWorkspaces(resp.data);
  },

  async createWorkspace(data: Partial<Workspace> & { id: string }): Promise<Workspace> {
    const resp = await apiClient.post('/api/workspaces', data);
    return resp.data.workspace;
  },

  /**
   * Every workspace session saved for this account, keyed by workspace id.
   *
   * Typed loosely on purpose: the session blob is validated field by field in
   * workspaceSession.ts, and the server is not trusted to hand back a shape it
   * was given.
   */
  async getWorkspaceSessions(): Promise<{ sessions: Record<string, unknown> }> {
    const resp = await apiClient.get<{ sessions: Record<string, unknown> }>(
      '/api/workspaces/sessions',
    );
    return { sessions: resp.data?.sessions ?? {} };
  },

  async putWorkspaceSession(workspaceId: string, session: Record<string, unknown>): Promise<void> {
    await apiClient.put(
      `/api/workspaces/sessions/${encodeURIComponent(workspaceId)}`,
      session,
    );
  },

  /** Anyone who may write in a workspace may choose what it is for. */
  async setWorkspaceMode(id: string, mode: WorkspaceMode): Promise<void> {
    await apiClient.put(`/api/workspaces/${encodeURIComponent(id)}/mode`, { mode });
  },

  async updateWorkspace(id: string, data: Partial<Workspace>): Promise<Workspace> {
    const resp = await apiClient.patch(`/api/workspaces/${id}`, data);
    return resp.data.workspace;
  },

  async deleteWorkspace(id: string, deleteArtifacts?: boolean): Promise<{ status: string; message: string }> {
    const resp = await apiClient.delete(`/api/workspaces/${id}`, {
      data: deleteArtifacts === undefined ? undefined : { delete_artifacts: deleteArtifacts },
    });
    return resp.data;
  },

  async getWorkspaceStorageSummary(): Promise<WorkspaceStorageSummaryResponse> {
    const resp = await apiClient.get('/api/workspaces/storage/summary');
    return resp.data;
  },

  async setUserWorkspaceQuota(username: string, quota_mb: number | null): Promise<{ status: string; quota: UserWorkspaceQuotaRow }> {
    const resp = await apiClient.put(`/api/workspaces/quotas/users/${encodeURIComponent(username)}`, { quota_mb });
    return resp.data;
  },

  async purgeWorkspaceFiles(workspaceId: string, confirm_workspace_id: string, include_hidden = false): Promise<{ workspace_id: string; deleted_files: number; deleted_dirs: number; freed_bytes: number; used_bytes: number }> {
    const resp = await apiClient.post(`/api/workspaces/${encodeURIComponent(workspaceId)}/purge-files`, {
      confirm_workspace_id,
      include_hidden,
    });
    return resp.data;
  },

  async pullWorkspace(id: string, branch?: string): Promise<{ status: string; message?: string; branch: string; recovered?: boolean; recovery_note?: string }> {
    const resp = await apiClient.post('/api/workspaces/git/pull', { workspace_id: id, branch });
    return resp.data;
  },

  async revertWorkspace(id: string): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post('/api/workspaces/git/revert', { workspace_id: id });
    return resp.data;
  },

  async getAPIKeys(): Promise<APIKey[]> {
    const resp = await apiClient.get('/api/users/me/keys');
    return resp.data;
  },

  async generateAPIKey(label: string): Promise<APIKey> {
    const resp = await apiClient.post('/api/users/me/keys', { label });
    return {
      ...resp.data,
      prefix: resp.data.prefix ?? String(resp.data.key || '').slice(0, 8),
    };
  },

  async revokeAPIKey(keyId: string | number): Promise<{ success: boolean }> {
    const resp = await apiClient.delete(`/api/users/me/keys/${keyId}`);
    return resp.data;
  },

  async getDevices(): Promise<DeviceAssignment[]> {
    const resp = await apiClient.get('/api/users/devices');
    return resp.data;
  },

  async getRoles(): Promise<RoleCatalog> {
    const resp = await apiClient.get('/api/users/roles');
    return resp.data;
  },

  async saveRole(role: { id?: number; name: string; description: string; permissions: string[] }): Promise<Role> {
    const body = { name: role.name, description: role.description, permissions: role.permissions };
    const resp = role.id
      ? await apiClient.patch(`/api/users/roles/${role.id}`, body)
      : await apiClient.post('/api/users/roles', body);
    return resp.data;
  },

  async deleteRole(id: number): Promise<void> {
    await apiClient.delete(`/api/users/roles/${id}`);
  },

  /** Replace the roles a user holds. */
  async setUserRoles(username: string, roleIds: number[]): Promise<UserProfile> {
    const resp = await apiClient.put(`/api/users/${encodeURIComponent(username)}/roles`, { role_ids: roleIds });
    return normalizeUser(resp.data);
  },

  /** Let one more user control a device; whoever already has it keeps it. */
  async updateDeviceAssignment(assignment: { username: string; device_id: string }): Promise<DeviceAssignment> {
    const resp = await apiClient.post('/api/users/devices', assignment);
    return resp.data;
  },

  /** Take a device away from one user, or from everyone when no user is named. */
  async deleteDeviceAssignment(deviceId: string, username?: string): Promise<{ status?: string; success?: boolean }> {
    const resp = await apiClient.delete(`/api/devices/${encodeURIComponent(deviceId)}`, {
      params: username ? { username } : undefined,
    });
    return resp.data;
  },

  /** Every entity locked against normal users, with its permit list. Admins only. */
  async getEntityProtections(): Promise<EntityProtection[]> {
    const resp = await apiClient.get('/api/entity-protection');
    return resp.data;
  },

  /**
   * Lock an entity for everyone but the permit list, or release the lock.
   *
   * Admins only (Identity enforces). `protected: false` removes the lock
   * entirely; the entity reverts to plain device-assignment rules. A refusal
   * is re-thrown with Identity's own wording, because "you asked for a permit
   * for a user that does not exist" is the entire point of the check.
   */
  async setEntityProtection(
    entityId: string,
    body: { protected: boolean; permitted_usernames: string[]; note?: string | null },
  ): Promise<EntityProtection> {
    try {
      const resp = await apiClient.put(`/api/entity-protection/${encodeURIComponent(entityId)}`, {
        protected: body.protected,
        permitted_usernames: body.permitted_usernames,
        note: body.note ?? null,
      });
      return resp.data;
    } catch (error) {
      return rethrowWithServerDetail(error, `Failed to update protection for ${entityId}`);
    }
  },

  async syncDiscovery(): Promise<{ status: string; entities_count: number }> {
    const resp = await apiClient.post('/api/discovery/sync', {});
    return resp.data;
  },

  async getEntities(): Promise<{
    entity_id: string;
    friendly_name: string;
    state: string;
    domain: string;
    /** Present when the hub includes raw states (e.g. media volume, hassmic drop-in details). */
    attributes?: Record<string, unknown>;
  }[]> {
    const resp = await apiClient.get('/api/entities');
    // A FAILURE body (no Home Assistant credentials) used to return an empty
    // list, so the dropdown said "No entities found" instead of naming the
    // missing configuration.
    if (resp.data?.status === 'FAILURE') {
      throw new Error(resp.data.message || 'Could not read the entities');
    }
    return resp.data.entities || [];
  },

  async getTimers(): Promise<TimerRecord[]> {
    const resp = await apiClient.get('/api/communication/timers');
    return resp.data;
  },

  async getTimerDevices(): Promise<TimerDevicesResponse> {
    const resp = await apiClient.get('/api/communication/timers/devices');
    return resp.data;
  },

  async createTimer(payload: {
    title: string;
    duration_str?: string;
    time_str?: string;
    type?: 'timer' | 'alarm' | 'reminder';
    recurrence?: string;
    target_device?: string;
    target_devices?: string[];
    scope?: 'user' | 'household' | 'family';
    /** Whose device this is for, when a parent sets an alarm on the phone of a child: the username of that member. */
    target_user?: string;
    emoji?: string;
    sound?: string;
    tts_enabled?: boolean;
    esphome_script?: string;
    flash_screen?: boolean;
    /** Ordered rich alarm experience (weather, calendar, funny, chime, music, tts). */
    alarm_content?: AlarmContentItem[];
    /** This alarm's own snooze length; absent means the person's default. */
    snooze_minutes?: number;
    /** The app page the notice opens, e.g. a note's `/notes?note=...` (in-app paths only). */
    url?: string;
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/timers', payload);
    return resp.data;
  },

  async deleteTimer(title: string, type: 'timer' | 'alarm' | 'reminder' = 'timer', id?: string): Promise<ExecutionResponse> {
    const data: { title: string; type: 'timer' | 'alarm' | 'reminder'; id?: string } = { title, type };
    if (id) data.id = id;
    const resp = await apiClient.delete('/api/communication/timers', { data });
    return resp.data;
  },

  async timerAction(
    action: 'pause' | 'resume' | 'stop' | 'reset',
    payload: { title: string; type?: 'timer' | 'alarm' | 'reminder'; id?: string }
  ): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/timers', { action, ...payload });
    return resp.data;
  },

  async getCalendarList(): Promise<ExecutionResponse> {
    const resp = await apiClient.get('/api/communication/calendar/calendars');
    return resp.data;
  },

  /** Events in `range` (ISO dates, end exclusive; the server caps it at 120 days), or the next week.
   *  `scope: 'shared'` (Daily Brief / dashboard widget) excludes all private
   *  calendars server-side; unset or 'personal' includes the caller's own. */
  async getCalendarEvents(calendar_name?: string, integration?: string, range?: { start: string; end: string }, scope?: 'shared' | 'personal'): Promise<ExecutionResponse> {
    const params: Record<string, string> = {};
    if (calendar_name) params.calendar_name = calendar_name;
    if (integration) params.integration = integration;
    if (scope) params.scope = scope;
    if (range) {
      params.start = range.start;
      params.end = range.end;
    }
    const resp = await apiClient.get('/api/communication/calendar/events', { params });
    return resp.data;
  },

  async addCalendarEvent(payload: { summary: string; start_time: string; calendar_name?: string; integration?: string }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/calendar/events', payload);
    return resp.data;
  },

  async updateCalendarEvent(payload: { action: 'update'; event_id?: string; integration?: string; query?: string; summary?: string; start_time?: string }): Promise<ExecutionResponse> {
    const resp = await apiClient.put('/api/communication/calendar/events', payload);
    return resp.data;
  },

  async deleteCalendarEvent(payload: { action: 'delete'; event_id?: string; integration?: string; query?: string }): Promise<ExecutionResponse> {
    const resp = await apiClient.delete('/api/communication/calendar/events', { data: payload });
    return resp.data;
  },

  async getCalendarSettings(): Promise<ExecutionResponse> {
    const resp = await apiClient.get('/api/calendar/settings');
    return resp.data;
  },

  async updateCalendarSettings(payload: {
    default?: string;
    disabled?: string[];
    priority?: Record<string, number>;
    /** When collapsing cross-source duplicates, the highest-priority source wins. */
    priority_wins?: boolean;
    ical_urls?: string[];
    /** Per-feed visibility: feed URL -> shown in the household agenda. */
    ical_feed_visibility?: Record<string, boolean>;
    people?: CalendarPerson[];
    /** Owner-only private CalDAV connectors; passwords are encrypted at rest
     *  and never returned (entries carry `has_password` instead). */
    private_calendars?: Array<{ kind: string; base_url: string; username: string; password?: string; read_only?: boolean; label?: string; has_password?: boolean }>;
    reminder_minutes?: number;
    timezone?: string;
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.put('/api/calendar/settings', payload);
    return resp.data;
  },

  async createNote(payload: { title: string; content?: string; category?: string; storage?: string; as_user?: 'admin' }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/notes/create', payload, { timeout: 60_000 });
    return resp.data;
  },

  async readNote(title: string, storage?: string, path?: string, as_user?: 'admin'): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/notes/read', { title, storage, path, as_user }, { timeout: 60_000 });
    return resp.data;
  },

  async appendNote(payload: { title: string; content: string; storage?: string; path?: string }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/notes/append', payload, { timeout: 60_000 });
    return resp.data;
  },

  /**
   * Full replace: the editor's Save. Append would duplicate the body.
   * `if_match` is the version `readNote` returned (`detail.etag`); a note
   * changed elsewhere since then comes back as a FAILURE with
   * `detail.conflict` instead of being overwritten.
   */
  async writeNote(payload: {
    title: string;
    content: string;
    category?: string;
    storage?: string;
    path?: string;
    as_user?: 'admin';
    if_match?: string;
    /** The note has no Jarvis header (made in Nextcloud Notes): save it back without one. */
    plain?: boolean;
    /** A new name: refuse (conflict, exists) rather than replace a note already there. */
    if_none_match?: boolean;
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/notes/write', payload, { timeout: 60_000 });
    return resp.data;
  },

  /** Toggle a checklist item ("- [ ] x" <-> "- [x] x") inside a note. */
  async checkOffNote(payload: {
    title: string;
    item: string;
    storage?: string;
    path?: string;
    as_user?: 'admin';
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/notes/check_off', payload, { timeout: 60_000 });
    return resp.data;
  },

  /**
   * Delete a note, and the attachment folders it links to. `attachmentsTo`
   * (a rename's old copy) hands those to the new path instead.
   */
  async deleteNote(
    title: string,
    storage?: string,
    path?: string,
    as_user?: 'admin',
    attachmentsTo?: string,
  ): Promise<ExecutionResponse> {
    const resp = await apiClient.post(
      '/api/communication/notes/delete',
      { title, storage, path, as_user, ...(attachmentsTo ? { attachments_to: attachmentsTo } : {}) },
      { timeout: 60_000 },
    );
    return resp.data;
  },

  /**
   * A saved note's attachment, beside it in Nextcloud as Nextcloud Notes
   * keeps them: `upload` (base64 `data`; `detail.link` is the relative link
   * to put in the note), `read` (`detail.data` base64 and `detail.mime`) or
   * `delete` one by its `attachment` link.
   */
  async noteAttachment(payload: {
    action: 'upload' | 'read' | 'delete';
    path: string;
    attachment?: string;
    filename?: string;
    data?: string;
    as_user?: 'admin';
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post(
      '/api/communication/notes/attachment',
      { storage: 'nextcloud', ...payload },
      { timeout: 120_000 },
    );
    return resp.data;
  },

  // `previews` asks for the newest notes' text in the same reply (on each
  // note's `content`), so a page of cards is one request, not one per card.
  // Listing walks Nextcloud folders over WebDAV, which can outlast 15s.
  async listNotes(payload: { storage?: string; directories?: string[]; as_user?: 'admin'; previews?: boolean } = {}): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/notes/list', payload, { timeout: 60_000 });
    return resp.data;
  },

  /** Read the shared notes index (pin, colour, archive origin) from /Notes. */
  async getNotesMeta(payload: { storage?: string; as_user?: 'admin' } = {}): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/notes/meta', payload, { timeout: 60_000 });
    return resp.data;
  },

  /** Replace the shared notes index. One writer, so callers read-modify-write. */
  async writeNotesMeta(payload: {
    meta: Record<string, unknown>;
    storage?: string;
    as_user?: 'admin';
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/notes/meta', { write: true, ...payload }, { timeout: 60_000 });
    return resp.data;
  },

  /** WebDAV MOVE: archive, trash, restore or rename without copy+delete. */
  async moveNote(payload: {
    path: string;
    destination: string;
    storage?: string;
    as_user?: 'admin';
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/notes/move', payload, { timeout: 60_000 });
    return resp.data;
  },

  /** Copy a note to "<title> (copy).md", never overwriting an existing file. */
  async duplicateNote(payload: {
    path: string;
    title?: string;
    storage?: string;
    as_user?: 'admin';
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/notes/duplicate', payload, { timeout: 60_000 });
    return resp.data;
  },

  /**
   * Nextcloud's earlier versions of one note: `list` (detail.versions, newest
   * first), `read` one (its text in `message`) or `restore` one over the note.
   */
  async noteVersions(payload: {
    path: string;
    action?: 'list' | 'read' | 'restore';
    version?: string;
    storage?: string;
    as_user?: 'admin';
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/notes/versions', payload, { timeout: 60_000 });
    return resp.data;
  },

  /**
   * Nextcloud sharing for one note: `list` who has it (detail.shares),
   * `people` it could be shared with (detail.people), `add` a person
   * (read only, or `can_edit`), `remove` a share by id.
   */
  async noteShare(payload: {
    action: 'list' | 'people' | 'add' | 'remove';
    path?: string;
    share_with?: string;
    can_edit?: boolean;
    share_id?: string;
    search?: string;
    storage?: string;
    as_user?: 'admin';
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/notes/share', payload, { timeout: 60_000 });
    return resp.data;
  },

  /** Permanently delete everything in Notes/Trash. */
  async emptyNotesTrash(payload: { storage?: string; as_user?: 'admin' } = {}): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/notes/empty_trash', payload, { timeout: 60_000 });
    return resp.data;
  },

  /** Teach Jarvis notes: all of them, some folders, the notes with a #label (`tags`) or chosen ones (`paths`). */
  async syncNotesRag(
    payload: { storage?: string; directories?: string[]; paths?: string[]; tags?: string[]; cookbook?: boolean } = {},
  ): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/notes/sync_rag', payload, { timeout: 300_000 });
    return resp.data;
  },

  async postActivity(payload: {
    feature: string;
    item?: string;
    event?: string;
    duration_s?: number;
    detail?: Record<string, unknown>;
  }): Promise<ExecutionResponse> {
    // The activity beacon: a light page view for the family profile.
    const resp = await apiClient.post('/api/activity', payload);
    return resp.data;
  },

  /**
   * The family cookbook: one shelf everyone reads. A recipe is changed only by
   * whoever added it (the Admin account's, by any admin); anyone else suggests
   * a change for the owner or an admin to approve. `read` returns the recipe
   * without its "Added by" line, with `detail.owner_label` and `detail.can_change`.
   */
  async cookbookList(): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/recipes/cookbook/list', {}, { timeout: 60_000 });
    return resp.data;
  },

  async cookbookRead(payload: { path?: string; title?: string }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/recipes/cookbook/read', payload, { timeout: 60_000 });
    return resp.data;
  },

  async cookbookSave(payload: {
    title: string;
    content: string;
    path?: string;
    if_match?: string;
    as_user?: 'admin';
    /** A photo to download and keep beside the recipe (an import's or a search result's). */
    image_url?: string | null;
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/recipes/cookbook/save', payload, { timeout: 60_000 });
    return resp.data;
  },

  /** The whole shelf with browsing facts, family stars and times made. */
  async recipeCatalog(): Promise<{ recipes: CookbookRecipe[]; me: string; is_admin: boolean }> {
    const resp = await apiClient.post('/api/recipes/catalog', {}, { timeout: 90_000 });
    const data = resp.data ?? {};
    return { recipes: Array.isArray(data.recipes) ? data.recipes : [], me: String(data.me ?? ''), is_admin: Boolean(data.is_admin) };
  },

  /** The caller's stars for a recipe (0 clears them). */
  async rateRecipe(recipe: string, stars: number): Promise<RecipeStat> {
    const resp = await apiClient.put('/api/recipes/rating', { recipe, stars });
    return resp.data;
  },

  /** Count a making of a recipe today (or on `day`); once per person and day. */
  async recipeMade(recipe: string, day?: string): Promise<RecipeStat> {
    const resp = await apiClient.post('/api/recipes/made', { recipe, day });
    return resp.data;
  },

  async recipeUnmade(recipe: string, day: string): Promise<RecipeStat> {
    const resp = await apiClient.delete('/api/recipes/made', { params: { recipe, day } });
    return resp.data;
  },

  /** Admins: fill in photos for recipes without one, from their source pages (runs in the background). */
  async findRecipePhotos(): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/recipes/cookbook/find-photos', {});
    return resp.data;
  },

  async cookbookDelete(path: string): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/recipes/cookbook/delete', { path }, { timeout: 60_000 });
    return resp.data;
  },

  async cookbookAttach(payload: { path: string; filename: string; data: string }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/recipes/cookbook/attach', payload, { timeout: 120_000 });
    return resp.data;
  },

  /** A recipe's photos: add one (base64 `data` or a web `url`), choose the cover, or remove one. */
  async cookbookPhoto(payload: {
    path: string;
    action: 'add' | 'cover' | 'remove';
    data?: string;
    filename?: string;
    url?: string;
    link?: string;
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/recipes/cookbook/photo', payload, { timeout: 120_000 });
    return resp.data;
  },

  async cookbookSuggest(payload: { path: string; content: string; message?: string }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/recipes/cookbook/suggest', payload, { timeout: 60_000 });
    return resp.data;
  },

  async cookbookSuggestions(): Promise<CookbookSuggestion[]> {
    const resp = await apiClient.post('/api/recipes/cookbook/suggestions', {}, { timeout: 60_000 });
    const rows = (resp.data?.detail?.suggestions ?? []) as unknown[];
    return rows.filter(
      (row): row is CookbookSuggestion => Boolean(row) && typeof (row as CookbookSuggestion).path === 'string',
    );
  },

  async cookbookResolve(path: string, decision: 'approve' | 'reject' | 'withdraw'): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/recipes/cookbook/suggestions/resolve', { path, decision }, { timeout: 60_000 });
    return resp.data;
  },

  /** Titles still in the caller's own Recipes/ folder, from before the cookbook. */
  async cookbookPersonal(): Promise<string[]> {
    const resp = await apiClient.post('/api/recipes/cookbook/personal', {}, { timeout: 60_000 });
    const titles = (resp.data?.detail?.titles ?? []) as unknown[];
    return titles.filter((title): title is string => typeof title === 'string');
  },

  /**
   * Weekly meal suggestions from the cookbook with optional per-serving nutrition
   * targets. `as_user` is the page's "Send as" choice: it decides whether the
   * caller's own week plan or the household account's plan is read.
   */
  async cookbookWeekSuggestions(payload: {
    as_user?: 'admin';
    calorie_target?: number;
    protein_target?: number;
  } = {}): Promise<WeekSuggestionsResult> {
    const resp = await apiClient.post('/api/recipes/cookbook/week-suggestions', payload, { timeout: 60_000 });
    const rows = (resp.data?.detail?.suggestions ?? []) as unknown[];
    const suggestions = rows.filter(
      (row): row is WeekSuggestion => Boolean(row) && typeof (row as WeekSuggestion).title === 'string',
    );
    return { suggestions, all_planned: resp.data?.detail?.all_planned === true };
  },

  async cookbookAdopt(): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/recipes/cookbook/adopt', {}, { timeout: 300_000 });
    return resp.data;
  },

  async importRecipe(url: string): Promise<ExecutionResponse> {
    // The server fetches the page (a slow site can take a while); 60s like notes.
    const resp = await apiClient.post('/api/recipes/import', { url }, { timeout: 60_000 });
    return resp.data;
  },

  async searchRecipes(query: string): Promise<ExecutionResponse> {
    // Recipe search: the offline index first, then TheMealDB fills the page.
    const resp = await apiClient.post('/api/recipes/search', { query }, { timeout: 60_000 });
    return resp.data;
  },

  async fetchRecipe(id: number): Promise<ExecutionResponse> {
    // One full recipe out of the offline index (search cards carry no body).
    const resp = await apiClient.post('/api/recipes/fetch', { id }, { timeout: 60_000 });
    return resp.data;
  },

  /**
   * The source URLs already imported into Recipes/ (the duplicate-import
   * guard). Reads every recipe note server-side; a repeat call is cached.
   */
  async recipeSources(): Promise<string[]> {
    const resp = await apiClient.post('/api/recipes/sources', {}, { timeout: 60_000 });
    const sources = (resp.data?.detail?.sources ?? []) as unknown[];
    return sources.filter((source): source is string => typeof source === 'string');
  },

  /**
   * The shelf ranked by how many household staples each recipe uses (Phase 6).
   * Reads every recipe note server-side; each read is cached by its version.
   */
  async recipeStaples(): Promise<RecipeStapleRank[]> {
    const resp = await apiClient.post('/api/recipes/staples', {}, { timeout: 60_000 });
    const ranked = (resp.data?.detail?.ranked ?? []) as unknown[];
    return ranked.filter(
      (row): row is RecipeStapleRank =>
        Boolean(row) && typeof (row as RecipeStapleRank).title === 'string',
    );
  },

  /**
   * The week's dinners as an iCalendar feed (the Skylight no-credentials
   * fallback). Nothing is written: the caller offers the ICS as a download or
   * a calendar subscription.
   */
  async mealPlanIcs(as_user?: 'admin'): Promise<{ ics: string; events: number }> {
    const resp = await apiClient.post('/api/recipes/plan/ics', { as_user }, { timeout: 30_000 });
    const detail = (resp.data?.detail ?? {}) as { ics?: unknown; events?: unknown };
    return { ics: String(detail.ics ?? ''), events: Number(detail.events ?? 0) };
  },

  /**
   * Plan one dinner into the week plan from a sentence ("add chili to
   * Tuesday"). The server reads the day from the sentence unless `day` is
   * given, matches `recipe` against the Recipes shelf, and rewrites only that
   * day's line. A plan it cannot read is reported, never replaced with an
   * empty week.
   */
  async planMeal(body: {
    text?: string;
    day?: string;
    recipe?: string;
    as_user?: 'admin';
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/recipes/plan', body, { timeout: 30_000 });
    return resp.data;
  },

  /** A recipe photo (or handwriting) read by the vision OCR into a draft; nothing is saved. */
  async readRecipePhoto(photo: Blob): Promise<RecipePhotoDraft> {
    const form = new FormData();
    form.append('image', photo, 'recipe.jpg');
    const resp = await apiClient.post('/api/recipes/photo', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      // The vision model runs locally and can take a minute or two.
      timeout: 300_000,
    });
    return resp.data;
  },

  async sendAnnouncement(payload: { entity_id: string; message: string; volume?: number }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/announcements', payload);
    return resp.data;
  },

  /** Start a family game in a room: trivia, memory, the Bible quiz, a story, or Draw & Guess. */
  async startTalkGame(token: string, kind: 'trivia' | 'memory' | 'bible' | 'story' | 'draw'): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/talk/game', {
      token,
      game_command: 'start',
      game_kind: kind,
    });
    return resp.data;
  },

  /** Privately fetch the current Draw & Guess secret word for the active artist. */
  async peekTalkDrawWord(token: string): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/talk/game', { token, game_command: 'peek' });
    return resp.data;
  },

  /** End the family game running in a room; anyone playing may. */
  async stopTalkGame(token: string): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/talk/game', { token, game_command: 'stop' });
    return resp.data;
  },

  async getTalkConversations(): Promise<ExecutionResponse> {
    // Talk can take 20s+ on a cold Nextcloud worker. The global 15s client
    // timeout used to abort the request, leaving the Family chat list empty.
    const resp = await apiClient.get('/api/communication/talk/conversations', { timeout: 45_000 });
    return resp.data;
  },

  async createTalkGroup(name: string, participants: string[]): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/talk/conversations/group', { name, participants });
    return resp.data;
  },

  async deleteTalkConversation(token: string): Promise<ExecutionResponse> {
    const resp = await apiClient.delete('/api/communication/talk/conversations', { params: { token } });
    return resp.data;
  },

  async getTalkParticipants(token: string): Promise<ExecutionResponse> {
    const resp = await apiClient.get('/api/communication/talk/participants', { params: { token } });
    return resp.data;
  },

  async addTalkParticipant(token: string, user: string): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/talk/participants', { token, user });
    return resp.data;
  },

  async removeTalkParticipant(token: string, attendeeId: number): Promise<ExecutionResponse> {
    const resp = await apiClient.delete('/api/communication/talk/participants', { params: { token, attendee_id: attendeeId } });
    return resp.data;
  },

  async searchTalkPeople(search: string, token?: string): Promise<ExecutionResponse> {
    const resp = await apiClient.get('/api/communication/talk/people', { params: { search, token } });
    return resp.data;
  },

  async openTalkConversation(payload: { token?: string; target_user?: string; as_user?: 'admin' }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/talk/conversations/open', payload);
    return resp.data;
  },

  async getTalkMessages(token: string, limit = 50): Promise<ExecutionResponse> {
    const resp = await apiClient.get(`/api/communication/talk/messages?token=${encodeURIComponent(token)}&limit=${limit}`);
    return resp.data;
  },

  /** Long poll: answers once a message newer than `lastId` exists, or empty after `wait` s. */
  async waitTalkMessages(token: string, lastId: number, wait = 25, as_user?: 'admin', signal?: AbortSignal): Promise<ExecutionResponse> {
    const resp = await apiClient.get('/api/communication/talk/messages/wait', {
      params: { token, last_id: lastId, wait, ...(as_user ? { as_user } : {}) },
      // Longer than the hold, or the app would abandon every quiet wait.
      timeout: (wait + 20) * 1000,
      signal,
    });
    return resp.data;
  },

  async sendTalkMessage(payload: { token: string; message: string; as_user?: 'admin'; reply_to?: number; effect?: EffectKind }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/talk/messages', payload);
    return resp.data;
  },

  async markTalkRead(token: string, as_user?: 'admin'): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/talk/read', { token, as_user });
    return resp.data;
  },

  async getTalkPolls(token: string): Promise<ExecutionResponse> {
    const resp = await apiClient.get(`/api/communication/talk/polls?token=${encodeURIComponent(token)}`);
    return resp.data;
  },

  async createTalkPoll(payload: {
    token: string;
    question: string;
    options: string[];
    as_user?: 'admin';
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/talk/polls/create', payload);
    return resp.data;
  },

  async voteTalkPoll(payload: {
    token: string;
    poll_id: number;
    option_id: number;
    as_user?: 'admin';
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/talk/polls/vote', payload);
    return resp.data;
  },

  async getTalkReactions(token: string, messageId: number): Promise<ExecutionResponse> {
    const resp = await apiClient.get(
      `/api/communication/talk/reactions?token=${encodeURIComponent(token)}&message_id=${messageId}`
    );
    return resp.data;
  },

  async reactToTalkMessage(payload: {
    token: string;
    message_id: number;
    reaction: string;
    as_user?: 'admin';
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/talk/react', payload);
    return resp.data;
  },

  /** Take my reaction off a message; everyone else's stays. */
  async unreactToTalkMessage(payload: {
    token: string;
    message_id: number;
    reaction: string;
    as_user?: 'admin';
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/talk/unreact', payload);
    return resp.data;
  },

  async sendTalkVoice(payload: {
    token: string;
    audio_base64: string;
    mime_type?: string;
    file_name?: string;
    caption?: string;
    as_user?: 'admin';
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/talk/voice', payload);
    return resp.data;
  },

  /** Share a photo or file into a conversation (base64, up to 25 MB). */
  async sendTalkFile(payload: {
    token: string;
    file_base64: string;
    mime_type: string;
    file_name: string;
    caption?: string;
    as_user?: 'admin';
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/talk/file', payload, { timeout: 180_000 });
    return resp.data;
  },

  // --- Private chat (the parents' end-to-end encrypted conversation) ---

  /**
   * The private chat's thread, oldest first, in the shape of a Talk message list. The gateway keeps
   * these messages itself (a chat not yet moved off Talk is passed through to Talk by the same route).
   */
  async getPrivateMessages(token: string, limit = 50): Promise<ExecutionResponse> {
    const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}/messages`, { params: { limit } });
    return resp.data;
  },

  /** Long poll: answers once a message newer than `lastId` is stored, or empty after `wait` s. */
  async waitPrivateMessages(token: string, lastId: number, wait = 25, signal?: AbortSignal): Promise<ExecutionResponse> {
    const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}/messages/wait`, {
      params: { last_id: lastId, wait },
      timeout: (wait + 20) * 1000,
      signal,
    });
    return resp.data;
  },

  /**
   * Send one sealed message (made on this device; the server refuses anything else). `blobs` names the
   * encrypted blobs it is made of (a picture, or a clip's pieces and poster), which go with it when it is deleted.
   */
  async sendPrivateMessage(token: string, sealed: string, replyTo?: number, blobs?: string[], generated?: boolean): Promise<ExecutionResponse> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/messages`, {
      sealed,
      ...(replyTo ? { reply_to: replyTo } : {}),
      ...(blobs?.length ? { blobs } : {}),
      ...(generated ? { generated: true } : {}),
    });
    return resp.data;
  },

  /** Delete my message for both of us (its edit and reactions go with it). */
  async deletePrivateMessage(token: string, messageId: number): Promise<ExecutionResponse> {
    const resp = await apiClient.delete(`/api/private-chat/chats/${encodeURIComponent(token)}/messages/${messageId}`);
    return resp.data;
  },

  /** I have read the chat (up to `lastId`, or all of it). */
  async markPrivateChatRead(token: string, lastId?: number): Promise<ExecutionResponse> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/read`, lastId ? { last_id: lastId } : {});
    return resp.data;
  },

  /**
   * Export my data (docs/ACCOUNT_EXPORT.md): the person's data as the server
   * streams it, for the device to encrypt as it arrives. An admin may name
   * another person they manage. axios buffers whole responses, so this is fetch.
   */
  async streamAccountExport(user?: string, signal?: AbortSignal): Promise<ReadableStream<Uint8Array>> {
    const { baseURL, headers } = directRequestConfig();
    const resp = await fetch(`${baseURL || ''}/api/account/export`, {
      method: 'POST',
      headers,
      body: JSON.stringify(user ? { user } : {}),
      signal,
      cache: 'no-store',
    });
    if (!resp.ok || !resp.body) {
      const detail = await resp.json().catch(() => ({}));
      throw new Error((detail as { detail?: string }).detail || `The export could not start (${resp.status})`);
    }
    return resp.body;
  },

  /** One service's part of an opened export, merged into the account (dry_run for the summary). */
  async importAccountPart(body: {
    service: string;
    collections: Record<string, unknown[]>;
    dry_run: boolean;
    replace_conflicts?: boolean;
    user?: string;
  }): Promise<{ service: string; dry_run: boolean; collections: Record<string, Record<string, number | string[]>> }> {
    const resp = await apiClient.post('/api/account/import', body, { timeout: 300_000 });
    return resp.data;
  },

  async getPrivateChatStatus(): Promise<PrivateChatStatus> {
    const resp = await apiClient.get('/api/private-chat/status');
    return resp.data;
  },

  async createPrivateChat(body: WrappedRecord & { partner: string; auth: string }): Promise<PrivateChatInfo> {
    const resp = await apiClient.post('/api/private-chat/chats', body);
    return resp.data;
  },

  /** One chat's current key record, fresh (unlocking never uses a cached one). */
  async getPrivateChat(token: string): Promise<PrivateChatInfo> {
    const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}`);
    return resp.data;
  },

  /** Store the chat's backup key (made on this device; never replaces one unless `rotate`). 409 when it already has one. */
  async putPrivateChatBackupKey(token: string, body: BackupKeyUpload): Promise<PrivateChatInfo> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/backup-key`, body);
    return resp.data;
  },

  /** Re-wrap the chat's key under a new password (the body is made on this device). */
  async changePrivateChatPassword(token: string, body: PasswordChangeBody): Promise<PrivateChatInfo & { notified: string[] }> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/password`, body);
    return resp.data;
  },

  /**
   * The chat's encrypted backup file, made by the gateway on demand (only the chat password opens it).
   * The server's reasons (429, 409) come back as an Error with the server's own words.
   */
  async exportPrivateChat(token: string): Promise<{ blob: Blob; filename: string }> {
    try {
      const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}/export`, {
        responseType: 'arraybuffer',
        timeout: 600_000,
      });
      const filename = String(resp.headers?.['x-backup-filename'] || '');
      return { blob: new Blob([resp.data as ArrayBuffer], { type: 'application/octet-stream' }), filename };
    } catch (error) {
      const data = (error as { response?: { data?: unknown } })?.response?.data;
      const detail = data instanceof ArrayBuffer ? arrayBufferDetail(data) : '';
      if (detail) throw new Error(detail, { cause: error });
      throw error;
    }
  },

  /** Open a restore of a chat from its backup's registry record (public key material only). 409 asks to merge. */
  async beginPrivateChatRestore(registry: Record<string, unknown>, merge: boolean): Promise<PrivateChatInfo & { created: boolean; merge: boolean }> {
    const resp = await apiClient.post('/api/private-chat/restore', { registry, merge });
    return resp.data;
  },

  async privateChatRestoreHave(token: string): Promise<{ blobs: string[] }> {
    const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}/restore/have`);
    return resp.data;
  },

  /** One encrypted blob from a backup, under its own id (sent as a File for the Android bridge, like uploadPrivateBlob). */
  async restorePrivateChatBlob(token: string, id: string, data: Blob): Promise<{ id: string; result: string }> {
    const body = new File([data], 'sealed.bin', { type: 'application/octet-stream' });
    const resp = await apiClient.put(`/api/private-chat/chats/${encodeURIComponent(token)}/restore/blobs/${encodeURIComponent(id)}`, body, {
      headers: { 'Content-Type': 'application/octet-stream' },
      timeout: 180_000,
    });
    return resp.data;
  },

  /** A batch of sealed records from a backup (messages, gallery, edits and reactions, Beloved). */
  async restorePrivateChatRecords(token: string, batch: RestoreBatch): Promise<{ result: Record<string, RestoreCounts> }> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/restore/records`, batch, { timeout: 120_000 });
    return resp.data;
  },

  async finishPrivateChatRestore(token: string): Promise<{ counts: Record<string, number> }> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/restore/finish`);
    return resp.data;
  },

  async deletePrivateChat(token: string): Promise<ExecutionResponse> {
    const resp = await apiClient.delete(`/api/private-chat/chats/${encodeURIComponent(token)}`);
    return resp.data;
  },

  /** Keep one encrypted picture or piece of a video clip (IV then ciphertext); returns its id. */
  async uploadPrivateBlob(token: string, bytes: Uint8Array<ArrayBuffer>): Promise<{ id: string }> {
    // Sent as a File: in the Android app CapacitorHttp carries a File as base64 and writes the
    // exact bytes, while a typed array reached the server as "{}" (axios turned it into an
    // ArrayBuffer, which the native bridge serialised as JSON) and every picture was refused.
    const body = new File([bytes], 'sealed.bin', { type: 'application/octet-stream' });
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/blobs`, body, {
      headers: { 'Content-Type': 'application/octet-stream' },
      timeout: 180_000,
    });
    return resp.data;
  },

  async getPrivateBlob(token: string, id: string): Promise<Uint8Array<ArrayBuffer>> {
    const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}/blobs/${encodeURIComponent(id)}`, {
      responseType: 'arraybuffer',
      timeout: 180_000,
    });
    return new Uint8Array(resp.data as ArrayBuffer);
  },

  async deletePrivateBlob(token: string, id: string): Promise<void> {
    await apiClient.delete(`/api/private-chat/chats/${encodeURIComponent(token)}/blobs/${encodeURIComponent(id)}`);
  },

  /** Pictures added straight to the gallery (sealed entries, not chat messages), oldest first. */
  async getPrivateGallery(token: string): Promise<{ entries: Array<{ id: string; at: number; own: boolean; by_name: string; sealed: string; generated?: boolean }> }> {
    const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}/gallery`);
    return resp.data;
  },

  async addPrivateGalleryEntry(token: string, sealed: string, generated?: boolean): Promise<{ id: string; at: number }> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/gallery`, {
      sealed,
      ...(generated ? { generated: true } : {}),
    });
    return resp.data;
  },

  async deletePrivateGalleryEntry(token: string, id: string): Promise<void> {
    await apiClient.delete(`/api/private-chat/chats/${encodeURIComponent(token)}/gallery/${encodeURIComponent(id)}`);
  },

  /**
   * A link preview for a message about to be sent (the server reads the page once; nothing is kept).
   * The answer is checked by the caller (readLinkPreview) before it is shown or sealed.
   */
  async getPrivateLinkPreview(token: string, url: string, signal?: AbortSignal): Promise<unknown> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/link-preview`, { url }, { signal, timeout: 20_000 });
    return resp.data;
  },

  /** The card of a link in the family chat, or null when the page gives none. */
  async getChatLinkPreview(room: string, url: string, signal?: AbortSignal): Promise<unknown> {
    const resp = await apiClient.post(`/api/chat/rooms/${encodeURIComponent(room)}/link-preview`, { url }, { signal, timeout: 20_000 });
    return resp.data?.preview ?? null;
  },

  async nudgePrivateChat(token: string): Promise<{ nudged: string[]; next_in: number }> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/nudge`);
    return resp.data;
  },

  /** My reply reminder setting for this chat (kept on the server, so it holds on every device). */
  async getPrivateChatReminders(token: string): Promise<PrivateChatReminders> {
    const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}/reminders`);
    return resp.data;
  },

  async setPrivateChatReminders(token: string, enabled: boolean): Promise<PrivateChatReminders> {
    const resp = await apiClient.put(`/api/private-chat/chats/${encodeURIComponent(token)}/reminders`, { enabled });
    return resp.data;
  },

  /**
   * One bit about the partner's newest message: it asks something (decided on this device from the
   * text, lib/privateChatReminders.ts). The server learns the bit and the id, nothing else.
   */
  async flagPrivateChatExpectsReply(token: string, messageId: number, expectsReply: boolean): Promise<{ message_id: number; expects_reply: boolean }> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/expects-reply`, {
      message_id: messageId,
      expects_reply: expectsReply,
    });
    return resp.data;
  },

  /** Every edited or reacted-to message's sealed edit and reactions, with whether I have seen each reaction. */
  async getPrivateChatMarks(token: string): Promise<{ marks: MessageMark[] }> {
    const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}/marks`);
    return resp.data;
  },

  /** Replace my message's text with a new sealed version (only the author may; the server checks who sent it). */
  async editPrivateMessage(token: string, messageId: number, sealed: string): Promise<MessageMark> {
    const resp = await apiClient.put(`/api/private-chat/chats/${encodeURIComponent(token)}/messages/${messageId}/edit`, { sealed });
    return resp.data;
  },

  async addPrivateReaction(token: string, messageId: number, sealed: string): Promise<MessageMark & { reaction_id: string; notified: boolean }> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/messages/${messageId}/reactions`, { sealed });
    return resp.data;
  },

  async removePrivateReaction(token: string, messageId: number, reactionId: string): Promise<void> {
    await apiClient.delete(`/api/private-chat/chats/${encodeURIComponent(token)}/messages/${messageId}/reactions/${encodeURIComponent(reactionId)}`);
  },

  /** These reactions have played on this device: they stop waiting for me. */
  async markPrivateReactionsSeen(token: string, ids: string[]): Promise<{ seen: string[] }> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/marks/seen`, { ids });
    return resp.data;
  },

  // --- Beloved (the couple's page in the private chat; sealed records only) ---

  async getBeloved(token: string): Promise<BelovedOverview> {
    const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved`);
    return resp.data;
  },

  async addBelovedRecord(token: string, kind: BelovedKind, sealed: string, notify = false): Promise<SealedRecord & { notified: boolean }> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/${kind}`, { sealed, notify });
    return resp.data;
  },

  /** Change one sealed record. `notify` tells the other spouse about a change that matters. */
  async updateBelovedRecord(token: string, kind: BelovedKind, id: string, sealed: string, notify = false): Promise<SealedRecord & { notified?: boolean }> {
    const resp = await apiClient.put(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/${kind}/${encodeURIComponent(id)}`, { sealed, notify });
    return resp.data;
  },

  /** The former name of `updateBelovedRecord`, kept for callers that have not moved over yet. */
  async replaceBelovedRecord(token: string, kind: BelovedKind, id: string, sealed: string, notify = false): Promise<SealedRecord & { notified?: boolean }> {
    return api.updateBelovedRecord(token, kind, id, sealed, notify);
  },

  async deleteBelovedRecord(token: string, kind: BelovedKind, id: string): Promise<void> {
    await apiClient.delete(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/${kind}/${encodeURIComponent(id)}`);
  },

  /** A metadata-only reading signal: names what was looked at, never any of its content. */
  async belovedSeen(token: string, what: BelovedSeenWhat): Promise<{ shared: boolean; notified: boolean }> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/seen`, { what });
    return resp.data;
  },

  /** The couple's recent reading signals, newest first: `{who, who_name, what, at}` only. */
  async belovedActivity(token: string): Promise<{ me: string; activity: BelovedActivityEntry[] }> {
    const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/activity`);
    return resp.data;
  },

  async getBelovedPrefs(token: string): Promise<BelovedPrefs> {
    const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/prefs`);
    return resp.data;
  },

  async setBelovedPrefs(token: string, prefs: Partial<BelovedPrefs>): Promise<BelovedPrefs> {
    const resp = await apiClient.put(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/prefs`, prefs);
    return resp.data;
  },

  async getBelovedUiState(token: string): Promise<{
    tab: string | null;
    gallery_open: boolean;
    studio_open: boolean;
    active_job: { job_id: string; output_format: 'video' | 'gif'; with_audio: boolean; started_at: number } | null;
  }> {
    const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/ui-state`);
    return resp.data;
  },

  async setBelovedUiState(
    token: string,
    patch: {
      tab?: string | null;
      gallery_open?: boolean;
      studio_open?: boolean;
      active_job?: { job_id: string; output_format: 'video' | 'gif'; with_audio: boolean; started_at: number } | null;
    },
  ): Promise<{
    tab: string | null;
    gallery_open: boolean;
    studio_open: boolean;
    active_job: { job_id: string; output_format: 'video' | 'gif'; with_audio: boolean; started_at: number } | null;
  }> {
    const resp = await apiClient.put(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/ui-state`, patch);
    return resp.data;
  },

  /** Search the household's Calibre library for books to study together. */
  async getBelovedCalibreBooks(token: string, q?: string): Promise<CalibreBooksResponse> {
    const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/calibre-books`, {
      params: q ? { q } : undefined,
    });
    return resp.data;
  },

  async getBelovedStudySources(token: string): Promise<BelovedStudySources> {
    const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/study-sources`);
    return resp.data;
  },

  async updateBelovedStudySources(token: string, body: BelovedStudySourcesUpdate): Promise<BelovedStudySources> {
    const resp = await apiClient.put(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/study-sources`, body);
    return resp.data;
  },

  /** Today's shared study if one is cached; never waits for the model. */
  async getBelovedTodayStudy(token: string, day: string): Promise<BelovedTodayStudy> {
    const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/study/today`, {
      params: { day },
    });
    return resp.data;
  },

  /** Write today's study from the selected book and the Bible, or move to the next section. */
  async generateBelovedTodayStudy(token: string, body: BelovedStudyGenerateBody = {}): Promise<{ study: BelovedStudy } | BelovedStudyQueued> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/study/generate`, body, {
      timeout: 320_000,
    });
    return resp.data;
  },

  async belovedTestNotice(token: string): Promise<{ delivered: boolean }> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/test-notice`);
    return resp.data;
  },

  async getBelovedMediaEvents(token: string): Promise<{ me: string; events: Record<string, BelovedMediaEvent> }> {
    const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/media-events`);
    return resp.data;
  },

  async recordBelovedMediaEvent(
    token: string,
    messageId: number,
    action: BelovedMediaAction,
  ): Promise<{ recorded: boolean; notified: boolean; event: BelovedMediaEvent | null }> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/media-event`, {
      message_id: messageId,
      action,
    });
    return resp.data;
  },

  async getGalleryStats(token: string): Promise<{ me: string; items: Record<string, GalleryItemStats> }> {
    const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/gallery-stats`);
    return resp.data;
  },

  async recordGalleryView(token: string, itemId: string): Promise<GalleryItemStats & { item_id: string }> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/gallery-stats/view`, {
      item_id: itemId,
    });
    return resp.data;
  },

  async toggleGalleryFavourite(
    token: string,
    itemId: string,
    favourite?: boolean,
  ): Promise<GalleryItemStats & { item_id: string }> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/gallery-stats/favourite`, {
      item_id: itemId,
      ...(favourite !== undefined ? { favourite } : {}),
    });
    return resp.data;
  },

  async getBelovedCycleSupport(token: string): Promise<{
    available: boolean;
    reason?: string;
    phase?: string;
    phase_label?: string;
    next_period_start?: string | null;
    days_until_next_period?: number | null;
    confidence?: string;
    title?: string;
    tips?: string[];
    encouragement?: string[];
    meal_ideas?: Array<{ label: string; href: string }>;
    gentle_reminder?: string | null;
    disclaimer?: string;
  }> {
    const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/cycle-support`);
    return resp.data;
  },

  async getBelovedCycleSupportStatus(): Promise<{ available: boolean; role?: string; token?: string; opted_in?: boolean }> {
    const resp = await apiClient.get('/api/beloved/cycle-support-status');
    return resp.data;
  },

  async setBelovedCycleSupportStatus(optedIn: boolean): Promise<{ available: boolean; role?: string; token?: string; opted_in?: boolean }> {
    const resp = await apiClient.put('/api/beloved/cycle-support-status', { opted_in: optedIn });
    return resp.data;
  },

  /** Get the couple's anniversary/special-day milestones (server-side timeline). */
  async getBelovedMilestones(token: string): Promise<BelovedMilestonesResponse> {
    const resp = await apiClient.get(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/milestones`);
    return resp.data;
  },

  /** Add a new anniversary/special-day milestone. */
  async addBelovedMilestone(token: string, body: BelovedMilestoneCreate): Promise<BelovedMilestone> {
    const resp = await apiClient.post(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/milestones`, body);
    return resp.data;
  },

  /** Update a milestone. */
  async updateBelovedMilestone(token: string, id: string, body: BelovedMilestoneUpdate): Promise<BelovedMilestone> {
    const resp = await apiClient.put(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/milestones/${encodeURIComponent(id)}`, body);
    return resp.data;
  },

  /** Delete a milestone. */
  async deleteBelovedMilestone(token: string, id: string): Promise<void> {
    await apiClient.delete(`/api/private-chat/chats/${encodeURIComponent(token)}/beloved/milestones/${encodeURIComponent(id)}`);
  },

  /** A chat attachment's bytes (or its thumbnail), fetched as the caller. */
  async getTalkFileBlob(params: { path?: string; file_id?: string | number; preview?: boolean; size?: number }): Promise<Blob> {
    const query = new URLSearchParams();
    if (params.path) query.set('path', params.path);
    if (params.file_id !== undefined) query.set('file_id', String(params.file_id));
    if (params.preview) query.set('preview', '1');
    if (params.size) query.set('size', String(params.size));
    const resp = await apiClient.get(`/api/communication/talk/file?${query.toString()}`, { responseType: 'blob', timeout: 180_000 });
    return resp.data;
  },

  async editTalkMessage(payload: { token: string; message_id: number; message: string; as_user?: 'admin' }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/talk/messages/edit', payload);
    return resp.data;
  },

  async deleteTalkMessage(payload: { token: string; message_id: number; as_user?: 'admin' }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/communication/talk/messages/delete', payload);
    return resp.data;
  },

  async getTalkMentions(token: string, search: string): Promise<ExecutionResponse> {
    const resp = await apiClient.get(
      `/api/communication/talk/mentions?token=${encodeURIComponent(token)}&search=${encodeURIComponent(search)}`,
    );
    return resp.data;
  },

  async getArcadeGames(sort?: ArcadeSort): Promise<ArcadeGamesResponse> {
    const resp = await apiClient.get('/api/arcade/games', { params: sort ? { sort } : undefined });
    return resp.data;
  },

  async setArcadeFeatured(slugs: string[]): Promise<ExecutionResponse> {
    const resp = await apiClient.put('/api/arcade/featured', { slugs });
    return resp.data;
  },

  async rateArcadeGame(slug: string, stars: number): Promise<{ success: boolean; rating?: { count: number; average: number } }> {
    const resp = await apiClient.post(`/api/arcade/games/${encodeURIComponent(slug)}/rate`, { stars });
    return resp.data;
  },

  async getArcadeScoreboard(collection: ArcadeCollection = 'arcade'): Promise<ArcadeScoreboardResponse> {
    const resp = await apiClient.get('/api/arcade/scoreboard', {
      params: collection === 'family' ? { collection } : undefined,
    });
    return resp.data;
  },

  async getArcadeHighscores(collection: ArcadeCollection = 'arcade'): Promise<ArcadeHighscoresResponse> {
    const resp = await apiClient.get('/api/arcade/highscores', {
      params: collection === 'family' ? { collection } : undefined,
    });
    return resp.data;
  },

  /** Finished matches of the family games and the people their scores sit under. */
  async getArcadeFamilyScores(): Promise<ArcadeFamilyScoresResponse> {
    const resp = await apiClient.get('/api/arcade/scores');
    return resp.data;
  },

  /** Admin: name a person, mark them guest or family, or join two records. */
  async updateArcadePerson(
    personId: number,
    body: { name?: string; kind?: 'family' | 'guest'; same_as?: number },
  ): Promise<{ success?: boolean; error?: string }> {
    const resp = await apiClient.post(`/api/arcade/people/${personId}`, body);
    return resp.data;
  },

  async getFamilyGames(): Promise<FamilyGamesResponse> {
    const resp = await apiClient.get('/api/arcade/family');
    return resp.data;
  },

  async setFamilyGameState(slug: string, state: FamilyGameState): Promise<{ success: boolean; state?: FamilyGameState }> {
    const resp = await apiClient.put(`/api/arcade/family/${encodeURIComponent(slug)}/state`, { state });
    return resp.data;
  },

  async submitArcadeScore(slug: string, score: number, captureId: string): Promise<{ success: boolean; score?: number; rank?: number }> {
    const resp = await apiClient.post(`/api/arcade/games/${encodeURIComponent(slug)}/scores`, {
      score,
      capture_id: captureId,
    });
    return resp.data;
  },

  /** The household's upcoming family game nights (create/list/RSVP/cancel). */
  async getFamilyGameNights(): Promise<FamilyGameNightsResponse> {
    const resp = await apiClient.post('/api/family/game-nights/list', {});
    return resp.data;
  },

  async createFamilyGameNight(body: {
    game_slug?: string;
    title?: string;
    start_time?: string;
    duration_minutes?: number;
    repeat_weekly_on?: string;
    invitees?: string[];
    room_code?: string;
    /** "quiz" schedules a trivia night played in teams; naming teams implies it too. */
    mode?: string;
    /** The quiz-night teams, plain names or a name -> member usernames map. */
    teams?: string[] | Record<string, string[]>;
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/family/game-nights', body);
    return resp.data;
  },

  async rsvpFamilyGameNight(nightId: string, response: 'join' | 'decline'): Promise<ExecutionResponse> {
    const resp = await apiClient.post(`/api/family/game-nights/${encodeURIComponent(nightId)}/rsvp`, { response });
    return resp.data;
  },

  async cancelFamilyGameNight(nightId: string): Promise<ExecutionResponse> {
    const resp = await apiClient.post(`/api/family/game-nights/${encodeURIComponent(nightId)}/cancel`, {});
    return resp.data;
  },

  /** The household's upcoming household meetings (create/list/RSVP/cancel). */
  async getFamilyHouseholdMeetings(): Promise<FamilyHouseholdMeetingsResponse> {
    const resp = await apiClient.post('/api/family/household-meetings/list', {});
    return resp.data;
  },

  async createFamilyHouseholdMeeting(body: {
    title?: string;
    agenda?: string;
    start_time?: string;
    duration_minutes?: number;
    repeat_weekly_on?: string;
    invitees?: string[];
    notes?: string;
    decision?: string;
    conversation_token?: string;
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/family/household-meetings', body);
    return resp.data;
  },

  async rsvpFamilyHouseholdMeeting(meetingId: string, response: 'join' | 'decline'): Promise<ExecutionResponse> {
    const resp = await apiClient.post(`/api/family/household-meetings/${encodeURIComponent(meetingId)}/rsvp`, { response });
    return resp.data;
  },

  async cancelFamilyHouseholdMeeting(meetingId: string): Promise<ExecutionResponse> {
    const resp = await apiClient.post(`/api/family/household-meetings/${encodeURIComponent(meetingId)}/cancel`, {});
    return resp.data;
  },

  /** Adds a quiz night's team points as the signed-in player (negative corrects). */
  async scoreFamilyGameNightTeam(nightId: string, team: string, points: number): Promise<ExecutionResponse> {
    const resp = await apiClient.post(`/api/family/game-nights/${encodeURIComponent(nightId)}/score`, { team, points });
    return resp.data;
  },

  /** The night's leaderboard card (a quiz night's team standings). */
  async getFamilyGameNightLeaderboard(nightId: string): Promise<ExecutionResponse> {
    const resp = await apiClient.post(`/api/family/game-nights/${encodeURIComponent(nightId)}/leaderboard`, {});
    return resp.data;
  },

  async getPartyRooms(): Promise<{ success: boolean; rooms: PartyRoomSummary[] }> {
    const resp = await apiClient.get('/api/arcade/party/rooms');
    return resp.data;
  },

  async endPartyRoom(code: string): Promise<{ success: boolean; ended?: string }> {
    const resp = await apiClient.post(`/api/arcade/party/rooms/${encodeURIComponent(code)}/end`, {});
    return resp.data;
  },

  async getArcadeTvs(refresh = false): Promise<{
    success: boolean;
    tvs: ArcadeScreen[];
    home_assistant?: boolean;
    error?: string;
  }> {
    const resp = await apiClient.get('/api/arcade/tvs', { params: refresh ? { refresh: true } : undefined, timeout: 30000 });
    return resp.data;
  },

  async castArcadeTv(payload: { screen_id: string; room_code: string; game?: string; method?: string; stop?: boolean }): Promise<ArcadeCastResult> {
    const resp = await apiClient.post('/api/arcade/cast', payload, { timeout: 100000 });
    return resp.data;
  },

  async runSmokeTest(): Promise<SmokeTestResult> {
    const resp = await apiClient.post('/api/admin/tests/smoke');
    return resp.data;
  },

  async runUnitTests(): Promise<SmokeTestResult> {
    const resp = await apiClient.post('/api/admin/tests/unit');
    return resp.data;
  },

  async getStorageFiles(path: string): Promise<StorageEntry[]> {
    const resp = await apiClient.post('/api/storage/list', { path, recursive: false });
    return resp.data.entries || [];
  },

  async triggerIndexing(path: string, recursive = true): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post('/api/storage/index', { path, recursive });
    return resp.data;
  },

  async triggerIndexingForce(path: string, recursive = true): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post('/api/storage/index', { path, recursive, force: true });
    return resp.data;
  },

  // The gateway resolves the signed-in user's own provider credentials, so
  // only the kind is sent. (This used to post to /api/storage/index/full,
  // which no service serves.)
  async triggerFullIndex(provider: { kind: string }, options?: {
    path?: string;
    recursive?: boolean;
    force?: boolean;
  }): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post('/api/storage/index', {
      provider_kind: provider.kind,
      path: options?.path ?? '/',
      recursive: options?.recursive ?? true,
      force: options?.force ?? false,
    });
    return resp.data;
  },

  async getRagStats(): Promise<RagStats> {
    const resp = await apiClient.get('/api/storage/stats');
    return resp.data;
  },

  async getStorageStatus(): Promise<StorageStatus> {
    const resp = await apiClient.get('/api/storage/status');
    return resp.data;
  },

  async listArtifacts(params: {
    kind?: string;
    workspace_id?: string;
    attached?: boolean;
    search?: string;
    include_deleted?: boolean;
    limit?: number;
    offset?: number;
  } = {}): Promise<ArtifactListResponse> {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined && value !== '') query.set(key, String(value));
    }
    const suffix = query.toString();
    const resp = await apiClient.get(`/api/artifacts${suffix ? `?${suffix}` : ''}`);
    return resp.data;
  },

  async getArtifact(id: string): Promise<Artifact> {
    const resp = await apiClient.get(`/api/artifacts/${encodeURIComponent(id)}`);
    return resp.data;
  },

  /** A short-lived signed URL; no login header is needed to fetch it. */
  async getArtifactDownloadUrl(id: string): Promise<{ url: string; expires_in: number; name: string }> {
    const resp = await apiClient.get(`/api/artifacts/${encodeURIComponent(id)}/download`);
    return resp.data;
  },

  async patchArtifact(id: string, payload: { name?: string; metadata?: Record<string, unknown>; is_attached?: boolean }): Promise<Artifact> {
    const resp = await apiClient.patch(`/api/artifacts/${encodeURIComponent(id)}`, payload);
    return resp.data;
  },

  async deleteArtifact(id: string, options: { hard?: boolean; confirmPhrase?: string } = {}): Promise<Artifact & { hard: boolean; restored?: boolean }> {
    const suffix = options.hard ? '?hard=true' : '';
    const resp = await apiClient.delete(`/api/artifacts/${encodeURIComponent(id)}${suffix}`, {
      data: options.hard ? { confirm_phrase: options.confirmPhrase ?? '' } : undefined,
    });
    return resp.data;
  },

  async restoreArtifact(id: string): Promise<Artifact> {
    const resp = await apiClient.post(`/api/artifacts/${encodeURIComponent(id)}/restore`);
    return resp.data;
  },

  async checkArtifactFit(size: number): Promise<ArtifactFit> {
    const resp = await apiClient.post('/api/artifacts/check-fit', { size });
    return resp.data;
  },

  async getStorageUsage(): Promise<StorageUsage> {
    const resp = await apiClient.get('/api/storage/usage');
    return resp.data;
  },

  async getSystemStorageUsage(): Promise<SystemStorageUsage> {
    const resp = await apiClient.get('/api/storage/usage/system');
    return resp.data;
  },

  async setStorageQuota(username: string, quotaBytes: number): Promise<{ username: string; quota_bytes: number }> {
    const resp = await apiClient.put(`/api/storage/quota/${encodeURIComponent(username)}`, { quota_bytes: quotaBytes });
    return resp.data;
  },

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  async getCollectionDocs(collectionName: string, limit: number = 100): Promise<any> {
    const resp = await apiClient.get(`/api/storage/collection/${collectionName}?limit=${limit}`);
    return resp.data;
  },

  // The gateway purges the signed-in user's own rows (Jarvis and Nextcloud
  // usernames); it never takes a user from the body, so none is sent.
  async purgeRagCollection(collectionName: string, filter?: Record<string, unknown>): Promise<{ status: string; message: string; removed?: number }> {
    const resp = await apiClient.post(`/api/storage/purge/${collectionName}`, { filter });
    return resp.data;
  },

  async getRavenLearnings(limit: number = 200, sort: 'recent' | 'reuse' = 'recent'): Promise<RavenLearningsResponse> {
    const resp = await apiClient.get(`/api/storage/learning?limit=${limit}&sort=${sort}`);
    return resp.data;
  },

  async editRavenLearning(docId: string, payload: { content?: string; metadata?: Record<string, unknown> }): Promise<{ status: string; id: string }> {
    const resp = await apiClient.patch(`/api/storage/learning/${docId}`, payload);
    return resp.data;
  },

  async deleteRavenLearning(docId: string): Promise<{ status: string; id: string }> {
    const resp = await apiClient.delete(`/api/storage/learning/${docId}`);
    return resp.data;
  },

  async changePassword(newPassword: string): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post('/api/auth/change-password', { new_password: newPassword });
    const data = resp.data as { status?: string; message?: string; api_key?: string };
    // The server rotates the session key on a password change so every other
    // device is signed out. Keep this one signed in with the new key.
    if (data?.api_key) {
      await storageSet('jarvis_api_key', data.api_key);
    }
    return { status: data?.status ?? 'SUCCESS', message: data?.message ?? 'Password updated' };
  },

  async adminSetPassword(username: string, newPassword: string): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post(`/api/users/${username}/password`, { new_password: newPassword });
    return resp.data;
  },

  async importNextcloudUsers(): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post('/api/auth/import/nextcloud');
    return resp.data;
  },

  async getRavenConfig(): Promise<RavenConfig> {
    const resp = await apiClient.get('/api/admin/raven/config');
    return resp.data;
  },

  updateRavenConfig: async (config: Partial<RavenConfig>): Promise<{ status: string }> => {
    const { data } = await apiClient.patch('/api/admin/raven/config', config);
    return data;
  },

  getRavenVoices: async (): Promise<{ status: string, voices: string[], featured?: { id: string, name: string }[], default?: string }> => {
    const { data } = await apiClient.get('/api/admin/raven/tts/voices');
    return data;
  },

  downloadRavenModels: async (): Promise<{ status: string, results: string[] }> => {
    const { data } = await apiClient.post('/execute/tts/download');
    return data;
  },

  async getAdminRavenQueue(): Promise<RavenMission[]> {
    const resp = await apiClient.get('/api/admin/raven/queue');
    return resp.data;
  },

  async executeAdminRavenMission(id: number): Promise<{ status: string; message: string; plan?: AdminFixPlan; deduped?: boolean }> {
    // Plan-first: this creates a fix plan and does NOT start work.
    const resp = await apiClient.post(`/api/admin/raven/queue/${id}/execute`);
    return resp.data;
  },

  async listAdminFixPlans(status?: string): Promise<AdminFixPlan[]> {
    const resp = await apiClient.get('/api/admin/fix-plans', { params: status ? { status } : {} });
    return resp.data?.plans ?? [];
  },

  async getAdminFixPlan(planId: string): Promise<AdminFixPlan> {
    const resp = await apiClient.get(`/api/admin/fix-plans/${encodeURIComponent(planId)}`);
    return resp.data?.plan;
  },

  async createAdminFixPlan(brief: string, title?: string): Promise<{ status: string; plan: AdminFixPlan }> {
    const resp = await apiClient.post('/api/admin/fix-plans', { brief, title: title || undefined, source: { type: 'manual' } });
    return resp.data;
  },

  async createAdminFixPlanFromMission(missionId: number): Promise<{ status: string; plan: AdminFixPlan; deduped?: boolean }> {
    const resp = await apiClient.post(`/api/admin/fix-plans/from-mission/${missionId}`);
    return resp.data;
  },

  async discussAdminFixPlan(planId: string, content: string, kind: 'comment' | 'question' | 'answer' | 'note' = 'comment'): Promise<AdminFixPlan> {
    const resp = await apiClient.post(`/api/admin/fix-plans/${encodeURIComponent(planId)}/discuss`, { content, kind });
    return resp.data?.plan;
  },

  async reviseAdminFixPlan(planId: string, patch: { brief?: string; title?: string; plan?: AdminFixPlan['plan']; status?: string }): Promise<AdminFixPlan> {
    const resp = await apiClient.patch(`/api/admin/fix-plans/${encodeURIComponent(planId)}`, patch);
    return resp.data?.plan;
  },

  async confirmAdminFixPlan(planId: string): Promise<{
    status: string;
    plan: AdminFixPlan;
    result?: { status?: string; message?: string; mission_id?: number; [key: string]: unknown };
    mission?: RavenMission;
  }> {
    const resp = await apiClient.post(`/api/admin/fix-plans/${encodeURIComponent(planId)}/confirm`, {});
    return resp.data;
  },

  async cancelAdminFixPlan(planId: string, reason?: string): Promise<AdminFixPlan> {
    const resp = await apiClient.post(`/api/admin/fix-plans/${encodeURIComponent(planId)}/cancel`, { reason: reason || '' });
    return resp.data?.plan;
  },

  async getUserMissions(): Promise<RavenMission[]> {
    const resp = await apiClient.get('/api/raven/missions');
    return resp.data;
  },

  async getRavenMission(id: number | string): Promise<RavenMission> {
    const resp = await apiClient.get(`/api/raven/missions/${id}`);
    return resp.data;
  },

  async createUserMission(query: string, priority = 1, workspaceId?: string | null): Promise<{ status: string; mission: RavenMission }> {
    const resp = await apiClient.post('/api/raven/missions', { query, priority, workspace_id: workspaceId ?? null });
    return resp.data;
  },

  // Workspace chats: conversations that open as tabs and continue turn by turn.
  async listWorkspaceChats(workspaceId: string): Promise<WorkspaceChatSummary[]> {
    const resp = await apiClient.get(`/api/workspaces/${workspaceId}/chats`);
    return resp.data?.chats ?? [];
  },

  async createWorkspaceChat(workspaceId: string, title?: string): Promise<WorkspaceChatSummary> {
    const resp = await apiClient.post(`/api/workspaces/${workspaceId}/chats`, { title });
    return resp.data;
  },

  async getWorkspaceChat(workspaceId: string, chatId: string): Promise<WorkspaceChat> {
    const resp = await apiClient.get(`/api/workspaces/${workspaceId}/chats/${chatId}`);
    return resp.data;
  },

  async deleteWorkspaceChat(workspaceId: string, chatId: string): Promise<void> {
    await apiClient.delete(`/api/workspaces/${workspaceId}/chats/${chatId}`);
  },

  /**
   * Run one chat turn and hand each streamed event to `onEvent` as it arrives.
   * Aborting `signal` stops the turn on the server too (it sees the stream close).
   */
  async streamWorkspaceChatTurn(
    workspaceId: string,
    chatId: string,
    /** `retry`: ask the last message again; it is not stored a second time. */
    body: { message: string; mode: WorkspaceAskMode; model?: string | null; retry?: boolean },
    onEvent: (event: WorkspaceChatEvent) => void,
    signal?: AbortSignal,
  ): Promise<void> {
    await postNdjson(`/api/workspaces/${workspaceId}/chats/${chatId}/turn`, body, onEvent, signal, 'Chat turn failed');
  },

  /** Stop the turn being answered; closing the page alone does not. */
  async stopWorkspaceChatTurn(workspaceId: string, chatId: string): Promise<void> {
    await apiClient.post(`/api/workspaces/${workspaceId}/chats/${chatId}/stop`);
  },

  async getWorkspaceIntegrations(workspaceId: string): Promise<WorkspaceIntegrationsSnapshot> {
    const resp = await apiClient.get(`/api/workspaces/${workspaceId}/integrations`);
    return resp.data;
  },

  async getWorkspaceCuratorJob(
    workspaceId: string,
    jobId: string,
  ): Promise<{
    job: Record<string, unknown>;
    recent_events: Array<{ sequence?: number; type?: string; summary?: string }>;
  }> {
    const resp = await apiClient.get(`/api/workspaces/${workspaceId}/curator/jobs/${jobId}`);
    return resp.data;
  },

  // Curator Operator (admin-gated, gateway-proxied)
  async getCuratorOperatorSession(): Promise<{ session: import('../types/curator').CuratorOperatorSession }> {
    const resp = await apiClient.get('/api/curator-operator/session');
    return resp.data;
  },

  async listCuratorOperatorChats(limit = 50): Promise<{ chats: import('../types/curator').CuratorOperatorSession[] }> {
    const resp = await apiClient.get('/api/curator-operator/chats', { params: { limit } });
    return resp.data;
  },

  async listCuratorOperatorMessages(
    sessionId: string,
    params: { limit?: number; before?: number } = {},
  ): Promise<{ messages: import('../types/curator').CuratorOperatorMessage[] }> {
    const resp = await apiClient.get(`/api/curator-operator/chats/${encodeURIComponent(sessionId)}/messages`, { params });
    return resp.data;
  },

  async sendCuratorOperatorMessage(
    sessionId: string,
    body: { content: string; delivery?: import('../types/curator').CuratorDelivery },
  ): Promise<{ message: import('../types/curator').CuratorOperatorMessage }> {
    const resp = await apiClient.post(`/api/curator-operator/chats/${encodeURIComponent(sessionId)}/messages`, body);
    return resp.data;
  },

  async getCuratorOperatorModels(sessionId = ''): Promise<import('../types/curator').CuratorModelsResponse> {
    const resp = await apiClient.get('/api/curator-operator/models', { params: sessionId ? { session_id: sessionId } : {} });
    return resp.data;
  },

  async setCuratorOperatorModelOverride(body: {
    session_id: string;
    model: string;
    provider?: string;
  }): Promise<{ session: import('../types/curator').CuratorOperatorSession }> {
    const resp = await apiClient.post('/api/curator-operator/models/override', body);
    return resp.data;
  },

  async listCuratorOperatorTools(): Promise<{ tools: import('../types/curator').CuratorToolSpec[] }> {
    const resp = await apiClient.get('/api/curator-operator/tools');
    return resp.data;
  },

  async callCuratorOperatorTool(
    toolName: string,
    body: { args?: Record<string, unknown>; session_id?: string; model?: string; provider?: string },
  ): Promise<{ ok: boolean; status: string; tool: string; policy: string; data: unknown; confirmation_id?: string }> {
    const resp = await apiClient.post(`/api/curator-operator/tools/${encodeURIComponent(toolName)}`, body);
    return resp.data;
  },

  async listCuratorOperatorConfirmations(status = ''): Promise<{ confirmations: import('../types/curator').CuratorConfirmation[] }> {
    const resp = await apiClient.get('/api/curator-operator/confirmations', { params: status ? { status } : {} });
    return resp.data;
  },

  async decideCuratorOperatorConfirmation(
    confirmationId: string,
    body: { decision: 'approved' | 'rejected'; note?: string },
  ): Promise<{ confirmation: import('../types/curator').CuratorConfirmation }> {
    const resp = await apiClient.post(`/api/curator-operator/confirmations/${encodeURIComponent(confirmationId)}/decision`, body);
    return resp.data;
  },

  async runCuratorOperatorTurn(body: { session_id: string; prompt: string }): Promise<import('../types/curator').CuratorTurnResponse> {
    const resp = await apiClient.post('/api/curator-operator/turn', body);
    return resp.data;
  },

  // Curator Workspace artifacts (workspace access; admin for mutations)
  async listCuratorWorkspaceLinks(workspaceId: string): Promise<{ workspace_id: string; links: import('../types/curator').CuratorWorkspaceLink[] }> {
    const resp = await apiClient.get('/api/curator-workspace/links', { params: { workspace_id: workspaceId } });
    return resp.data;
  },

  async createCuratorWorkspaceLink(body: { workspace_id: string; job_id: string }): Promise<{ link: import('../types/curator').CuratorWorkspaceLink; created: boolean; sync: Record<string, unknown> }> {
    const resp = await apiClient.post('/api/curator-workspace/links', body);
    return resp.data;
  },

  async deleteCuratorWorkspaceLink(body: { workspace_id: string; job_id: string }): Promise<{ removed: boolean }> {
    const resp = await apiClient.delete('/api/curator-workspace/links', { data: body });
    return resp.data;
  },

  async getCuratorWorkspaceArtifacts(workspaceId: string, jobId: string): Promise<{ workspace_id: string; job_id: string; artifacts: import('../types/curator').CuratorWorkspaceArtifacts }> {
    const resp = await apiClient.get('/api/curator-workspace/artifacts', { params: { workspace_id: workspaceId, job_id: jobId } });
    return resp.data;
  },

  async getCuratorWorkspaceTodo(workspaceId: string, jobId: string): Promise<{ workspace_id: string; job_id: string; content: string }> {
    const resp = await apiClient.get('/api/curator-workspace/todo', { params: { workspace_id: workspaceId, job_id: jobId } });
    return resp.data;
  },

  async getCuratorWorkspaceProgress(workspaceId: string, jobId: string): Promise<{ workspace_id: string; job_id: string; content: string }> {
    const resp = await apiClient.get('/api/curator-workspace/progress', { params: { workspace_id: workspaceId, job_id: jobId } });
    return resp.data;
  },

  async syncCuratorWorkspace(body: { workspace_id: string; job_id?: string }): Promise<Record<string, unknown>> {
    const resp = await apiClient.post('/api/curator-workspace/sync', body);
    return resp.data;
  },

  // Curator code review (workspace access for reads; admin for writes)
  async listCuratorReviews(
    workspaceId: string,
    state: 'waiting' | 'all' = 'waiting',
    limit = 50,
  ): Promise<import('../types/curator').CuratorReviewsResponse> {
    const resp = await apiClient.get('/api/curator-workspace/reviews', {
      params: { workspace_id: workspaceId, state, limit },
    });
    return resp.data;
  },

  async getCuratorJobDiff(
    workspaceId: string,
    jobId: string,
    params?: { base?: string; head?: string; context?: number },
  ): Promise<import('../types/curator').CuratorDiffResponse> {
    const resp = await apiClient.get(`/api/curator-workspace/jobs/${encodeURIComponent(jobId)}/diff`, {
      params: { workspace_id: workspaceId, ...params },
    });
    return resp.data;
  },

  async getCuratorJobDiffFile(
    workspaceId: string,
    jobId: string,
    params: { path: string; base?: string; head?: string; context?: number; from_hunk?: number },
  ): Promise<import('../types/curator').CuratorFileDiffResponse> {
    const resp = await apiClient.get(`/api/curator-workspace/jobs/${encodeURIComponent(jobId)}/diff/file`, {
      params: { workspace_id: workspaceId, ...params },
    });
    return resp.data;
  },

  async getCuratorJobDiffLines(
    workspaceId: string,
    jobId: string,
    params: { path: string; side: 'old' | 'new'; start: number; end: number },
  ): Promise<import('../types/curator').CuratorLinesResponse> {
    const resp = await apiClient.get(`/api/curator-workspace/jobs/${encodeURIComponent(jobId)}/diff/lines`, {
      params: { workspace_id: workspaceId, ...params },
    });
    return resp.data;
  },

  async getCuratorJobComments(
    workspaceId: string,
    jobId: string,
  ): Promise<import('../types/curator').CuratorCommentsResponse> {
    const resp = await apiClient.get(`/api/curator-workspace/jobs/${encodeURIComponent(jobId)}/comments`, {
      params: { workspace_id: workspaceId },
    });
    return resp.data;
  },

  async postCuratorJobComment(
    workspaceId: string,
    jobId: string,
    body: import('../types/curator').CuratorPostCommentRequest,
  ): Promise<import('../types/curator').CuratorPostCommentResponse> {
    const resp = await apiClient.post(`/api/curator-workspace/jobs/${encodeURIComponent(jobId)}/comments`, body, {
      params: { workspace_id: workspaceId },
    });
    return resp.data;
  },

  async patchCuratorComment(
    workspaceId: string,
    commentId: string,
    body: import('../types/curator').CuratorPatchCommentRequest,
  ): Promise<import('../types/curator').CuratorPostCommentResponse> {
    const resp = await apiClient.patch(`/api/curator-workspace/comments/${encodeURIComponent(commentId)}`, body, {
      params: { workspace_id: workspaceId },
    });
    return resp.data;
  },

  async deleteCuratorComment(
    workspaceId: string,
    commentId: string,
  ): Promise<Record<string, unknown>> {
    const resp = await apiClient.delete(`/api/curator-workspace/comments/${encodeURIComponent(commentId)}`, {
      params: { workspace_id: workspaceId },
    });
    return resp.data;
  },

  async postCuratorJobVerdict(
    workspaceId: string,
    jobId: string,
    body: import('../types/curator').CuratorPostVerdictRequest,
  ): Promise<import('../types/curator').CuratorPostVerdictResponse> {
    const resp = await apiClient.post(`/api/curator-workspace/jobs/${encodeURIComponent(jobId)}/verdict`, body, {
      params: { workspace_id: workspaceId },
    });
    return resp.data;
  },

  async getCuratorJobFile(
    workspaceId: string,
    jobId: string,
    params: { path: string; ref?: string },
  ): Promise<import('../types/curator').CuratorFileContentResponse> {
    const resp = await apiClient.get(`/api/curator-workspace/jobs/${encodeURIComponent(jobId)}/file`, {
      params: { workspace_id: workspaceId, ...params },
    });
    return resp.data;
  },

  async postCuratorJobEdits(
    workspaceId: string,
    jobId: string,
    body: import('../types/curator').CuratorPostEditsRequest,
  ): Promise<import('../types/curator').CuratorPostEditsResponse> {
    const resp = await apiClient.post(`/api/curator-workspace/jobs/${encodeURIComponent(jobId)}/edits`, body, {
      params: { workspace_id: workspaceId },
    });
    return resp.data;
  },

  /** A study answer as it is written: start, text pieces, then done or error. */
  async streamBibleStudy(
    ref: string,
    question: string,
    opts: { version?: string; edition?: string; crossVersion?: boolean; depth?: BibleStudyDepth },
    onEvent: (event: BibleStudyStreamEvent) => void,
    signal?: AbortSignal,
  ): Promise<void> {
    await postNdjson(
      '/api/bible/study/ask/stream',
      {
        ref,
        question,
        version: opts.version,
        edition: opts.edition,
        cross_version: opts.crossVersion ?? false,
        depth: opts.depth ?? 'adult',
      },
      onEvent,
      signal,
      'Study help unavailable',
    );
  },

  async cancelRavenMission(id: number): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post(`/api/raven/missions/${id}/cancel`);
    return resp.data;
  },

  async killRavenMission(id: number): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post(`/api/raven/missions/${id}/kill`);
    return resp.data;
  },

  async deleteRavenMission(id: number): Promise<void> {
    await apiClient.delete(`/api/raven/missions/${id}`);
  },

  async pauseRavenMission(id: number): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post(`/api/raven/missions/${id}/pause`);
    return resp.data;
  },

  async resumeRavenMission(id: number): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post(`/api/raven/missions/${id}/resume`);
    return resp.data;
  },

  async refineRavenMission(id: number, prompt: string): Promise<{ status: string; message: string; mission_id: number }> {
    const resp = await apiClient.post(`/api/raven/missions/${id}/refine`, { prompt });
    return resp.data;
  },

  async steerRavenMission(idOrSlug: string | number, message: string): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post(`/api/raven/missions/${idOrSlug}/steer`, { message });
    return resp.data;
  },

  async getMissionLogs(id: number | string): Promise<{ logs: string[]; source?: 'full' | 'live' | 'summary' }> {
    const resp = await apiClient.get(`/api/raven/missions/${id}/logs`);
    return resp.data;
  },

  // Jarvis Trainer (Admin > Lab -> Training): what the local model can do, how
  // well it does it, and what the last cycle decided to improve.
  async trainerCatalog(): Promise<TrainerCatalog> {
    const resp = await apiClient.get('/api/trainer/catalog');
    return resp.data;
  },

  async trainerCurriculum(buckets?: string[], limit = 200): Promise<TrainerCurriculum> {
    const resp = await apiClient.get('/api/trainer/curriculum', {
      params: { ...(buckets?.length ? { buckets: buckets.join(',') } : {}), limit },
    });
    return resp.data;
  },

  async runTrainerEval(body: { buckets?: string[]; limit?: number; budget_s?: number }): Promise<TrainerReport> {
    // A run is sequential on a small model, so the request outlives the default
    // 30s axios timeout by design.
    const resp = await apiClient.post('/api/trainer/eval', body, { timeout: 900_000 });
    return resp.data;
  },

  async trainerReports(): Promise<TrainerReportSummary[]> {
    const resp = await apiClient.get('/api/trainer/reports');
    return resp.data?.reports ?? [];
  },

  async trainerReport(id: string): Promise<TrainerReport> {
    const resp = await apiClient.get(`/api/trainer/reports/${encodeURIComponent(id)}`);
    return resp.data;
  },

  async runTrainerCycle(body: { limit?: number; budget_s?: number; apply_lessons?: boolean }): Promise<TrainerCycle> {
    const resp = await apiClient.post('/api/trainer/cycle', body, { timeout: 900_000 });
    return resp.data;
  },

  async trainerBacklog(): Promise<TrainerBacklog> {
    const resp = await apiClient.get('/api/trainer/backlog');
    return resp.data;
  },

  /** The machine that hosts the model: GPU, slots, loaded models, LoRA, verdict. */
  async trainerHardware(): Promise<TrainerHardware> {
    const resp = await apiClient.get('/api/trainer/hardware', { timeout: 30_000 });
    return resp.data;
  },

  /** Alpaca's model inventory, and which model the trainer would use. */
  async trainerModels(): Promise<TrainerModels> {
    const resp = await apiClient.get('/api/trainer/models', { timeout: 30_000 });
    return resp.data;
  },

  /** Alpaca's own benchmark results: the model's report card, weakest first. */
  async trainerBenchmarks(): Promise<TrainerBenchmarks> {
    const resp = await apiClient.get('/api/trainer/benchmarks', { timeout: 30_000 });
    return resp.data;
  },

  /**
   * Self-Improvement Memory: the lessons every harness reads. Omitting `scope`
   * asks for System SIM (admin-filtered) and the caller's User SIM together.
   */
  async trainerSimProblems(
    params: { scope?: SimScope; harness?: SimHarness; status?: string; include_retired?: boolean } = {},
  ): Promise<SimProblemsResponse> {
    const resp = await apiClient.get('/api/trainer/sim/problems', {
      params: {
        ...(params.scope ? { scope: params.scope } : {}),
        ...(params.harness ? { harness: params.harness } : {}),
        ...(params.status ? { status: params.status } : {}),
        ...(params.include_retired ? { include_retired: true } : {}),
      },
    });
    return { status: 'SUCCESS', count: 0, problems: [], ...resp.data };
  },

  /** Admin-only: promote portable winners, mark model-specific rules, retire regressions. */
  async trainerSimConsolidate(): Promise<SimConsolidateResponse> {
    const resp = await apiClient.post('/api/trainer/sim/consolidate', {}, { timeout: 120_000 });
    const data = resp.data ?? {};
    return {
      status: data.status ?? 'SUCCESS',
      checked: Number(data.checked ?? 0),
      updated: Number(data.updated ?? 0),
      promoted: Array.isArray(data.promoted) ? data.promoted : [],
      model_specific: Array.isArray(data.model_specific) ? data.model_specific : [],
      retired: Array.isArray(data.retired) ? data.retired : [],
    };
  },

  /** Teacher traces: imported, scrubbed, and how the local model does on their tasks. */
  async teacherSummary(): Promise<TeacherSummary> {
    const resp = await apiClient.get('/api/trainer/teacher');
    return resp.data;
  },

  async teacherTraces(params: { limit?: number; outcome?: string; status?: string } = {}): Promise<TeacherTraceRow[]> {
    const resp = await apiClient.get('/api/trainer/teacher/traces', { params });
    return resp.data?.traces ?? [];
  },

  async writeTeacherLessons(body: { limit?: number; dry_run?: boolean } = {}): Promise<TeacherLessonsResult> {
    const resp = await apiClient.post('/api/trainer/teacher/lessons', body, { timeout: 300_000 });
    return resp.data;
  },

  async exportTeacherDataset(
    body: { format?: 'openai' | 'sharegpt'; eval_share?: number; include_unverified?: boolean } = {},
  ): Promise<TeacherExport> {
    const resp = await apiClient.post('/api/trainer/teacher/dataset', body, { timeout: 120_000 });
    return resp.data;
  },

  // Workspace Studio: what a workspace's project is, how to run and preview it,
  // and the art / decks / games made for it.
  async studioProfile(workspaceId: string): Promise<StudioProfile> {
    const resp = await apiClient.get('/api/studio/profile', { params: { workspace_id: workspaceId } });
    return resp.data;
  },

  async studioRun(
    workspaceId: string,
    action: string,
    timeoutS = 600,
  ): Promise<StudioRunResult> {
    // A first npm install or a cargo build can take minutes; the default axios
    // timeout would abandon a run that is still going.
    const resp = await apiClient.post(
      '/api/studio/run',
      { workspace_id: workspaceId, action, timeout: timeoutS },
      { timeout: (timeoutS + 60) * 1000 },
    );
    return resp.data;
  },

  async studioPreview(workspaceId: string, port?: number): Promise<StudioPreview> {
    const resp = await apiClient.post(
      '/api/studio/preview',
      { workspace_id: workspaceId, ...(port ? { port } : {}) },
      { timeout: 120_000 },
    );
    return resp.data;
  },

  async studioStopPreview(workspaceId: string): Promise<{ stopped_process: boolean; closed_ports: number[] }> {
    const resp = await apiClient.post('/api/studio/preview/stop', { workspace_id: workspaceId });
    return resp.data;
  },

  async studioAssets(workspaceId: string): Promise<{ assets: StudioAsset[]; updated_at: string | null }> {
    const resp = await apiClient.get('/api/studio/assets', { params: { workspace_id: workspaceId } });
    return resp.data;
  },

  async studioMakeImage(
    workspaceId: string,
    prompt: string,
    name?: string,
  ): Promise<StudioAsset> {
    const resp = await apiClient.post(
      '/api/studio/assets/image',
      { workspace_id: workspaceId, prompt, ...(name ? { name } : {}) },
      { timeout: 660_000 },
    );
    return resp.data;
  },

  /** Which parts of the sandbox shell work, and what is wrong when one is not. */
  // The workspace's music studio. Songs are ordered; the list says when they are there.
  async workspaceSongs(workspaceId: string): Promise<WorkspaceSongs> {
    const resp = await apiClient.post('/api/studio/music/list', { workspace_id: workspaceId }, { timeout: 90_000 });
    return resp.data;
  },

  /** A podcast or a scene in lifelike voices; answers with the order. */
  async orderWorkspaceTalk(workspaceId: string, talk: TalkRequest): Promise<void> {
    await apiClient.post('/api/studio/assets/narration', { workspace_id: workspaceId, ...talk });
  },

  async orderWorkspaceSong(workspaceId: string, song: SongRequest): Promise<{ job: SongOrder }> {
    const resp = await apiClient.post('/api/studio/music/song', { workspace_id: workspaceId, ...song }, { timeout: 90_000 });
    return resp.data;
  },

  async changeWorkspaceSong(workspaceId: string, change: SongChangeRequest): Promise<{ job: SongOrder }> {
    const resp = await apiClient.post('/api/studio/music/change', { workspace_id: workspaceId, ...change }, { timeout: 90_000 });
    return resp.data;
  },

  async mixWorkspaceSongs(workspaceId: string, tracks: MixTrack[], name: string, format: MixFormat): Promise<WorkspaceSong> {
    const resp = await apiClient.post('/api/studio/music/mix', { workspace_id: workspaceId, tracks, name, format }, { timeout: 600_000 });
    return resp.data;
  },

  /** Sheet music as it is written, to be changed by hand. */
  async workspaceScore(workspaceId: string, path: string): Promise<Score> {
    const file = await this.fetchWorkspaceFileRaw(workspaceId, `${path}/song.json`);
    return JSON.parse(await file.text()) as Score;
  },

  async changeWorkspaceSheets(workspaceId: string, path: string, changes: SheetChanges): Promise<void> {
    await apiClient.post('/api/studio/music/sheets', { workspace_id: workspaceId, path, ...changes }, { timeout: 180_000 });
  },

  /** Every step, setting and word behind a sound, as text. */
  async workspaceSongSteps(workspaceId: string, path: string): Promise<string> {
    const resp = await apiClient.post<{ text: string }>('/api/studio/music/steps', { workspace_id: workspaceId, path });
    return resp.data.text;
  },

  async forgetWorkspaceSong(workspaceId: string, jobId: string): Promise<void> {
    await apiClient.post('/api/studio/music/forget', { workspace_id: workspaceId, job_id: jobId });
  },

  async studioDiagnose(workspaceId: string): Promise<StudioDiagnosis> {
    const resp = await apiClient.post('/api/studio/diagnose', { workspace_id: workspaceId });
    return resp.data;
  },

  /** Prove the workspace works: the shell, a real program, and its tests. */
  async studioVerify(
    workspaceId: string,
    options: { runTests?: boolean; timeoutS?: number } = {},
  ): Promise<StudioVerdict> {
    const resp = await apiClient.post(
      '/api/studio/verify',
      {
        workspace_id: workspaceId,
        ...(options.runTests === undefined ? {} : { run_tests: options.runTests }),
        ...(options.timeoutS === undefined ? {} : { timeout: options.timeoutS }),
      },
      { timeout: 700_000 },
    );
    return resp.data;
  },

  /** Open a 3D model in the workspace and describe it. */
  async stlInspect(workspaceId: string, path: string): Promise<StlSummary> {
    const resp = await apiClient.post('/api/studio/stl/inspect', {
      workspace_id: workspaceId,
      path,
    });
    return resp.data;
  },

  /** Scale / rotate / centre / move a model; the answer carries both sizes. */
  async stlTransform(
    workspaceId: string,
    path: string,
    edit: {
      scale?: number | number[];
      rotate?: number[];
      translate?: number[];
      fit?: number;
      center?: boolean;
      format?: 'binary' | 'ascii';
      outPath?: string;
    },
  ): Promise<StlEdit> {
    const resp = await apiClient.post('/api/studio/stl/transform', {
      workspace_id: workspaceId,
      path,
      ...(edit.scale === undefined ? {} : { scale: edit.scale }),
      ...(edit.rotate === undefined ? {} : { rotate: edit.rotate }),
      ...(edit.translate === undefined ? {} : { translate: edit.translate }),
      ...(edit.fit === undefined ? {} : { fit: edit.fit }),
      ...(edit.center === undefined ? {} : { center: edit.center }),
      ...(edit.format === undefined ? {} : { format: edit.format }),
      ...(edit.outPath === undefined ? {} : { out_path: edit.outPath }),
    });
    return resp.data;
  },

  /** `replace` overwrites an existing deck of the same title; without it that is a 409. */
  async studioBuildDeck(workspaceId: string, markdown: string, title = '', replace = false): Promise<StudioBuilt> {
    const resp = await apiClient.post('/api/studio/deck', { workspace_id: workspaceId, markdown, title, replace });
    return resp.data;
  },

  /** `replace` overwrites an existing game of the same title; without it that is a 409. */
  async studioScaffoldGame(
    workspaceId: string,
    title: string,
    sprites?: Record<string, string>,
    replace = false,
  ): Promise<StudioBuilt> {
    const resp = await apiClient.post('/api/studio/game', {
      workspace_id: workspaceId,
      title,
      replace,
      ...(sprites ? { sprites } : {}),
    });
    return resp.data;
  },

  /** Draft a sermon from a passage; the markdown lands in the workspace. */
  async draftSermon(body: {
    workspace_id: string;
    passage: string;
    title?: string;
    theme?: string;
    translation?: string;
    points?: number;
    series?: string;
  }): Promise<{ title: string; path: string; words: number; notes: string[]; markdown: string }> {
    const resp = await apiClient.post('/api/trainer/sermon', body, { timeout: 600_000 });
    return resp.data;
  },

  /** Edit an image inside a workspace (an illustration, a series header). */
  async illustrateInWorkspace(body: {
    workspace_id: string;
    image_path: string;
    prompt: string;
    output_path?: string;
  }): Promise<{ status: string; output_path?: string | null; message?: string }> {
    const resp = await apiClient.post('/api/trainer/illustrate', body, { timeout: 1_200_000 });
    return resp.data;
  },

  // Identity returns these as plain lists of stored records (group_id /
  // group_name, cluster_id / cluster_name, pattern_id / pattern_name); reading
  // `.groups` / `.clusters` / `.patterns` off them always gave [], so nothing
  // created on the Groups page ever showed up.
  async getMediaGroups(): Promise<MediaGroup[]> {
    const resp = await apiClient.get('/api/groups/media');
    return listOf(resp.data, 'groups').map((g) => ({
      ...g,
      name: String(g.name ?? g.group_id ?? g.group_name ?? ''),
      member_entity_ids: (g.member_entity_ids as string[] | undefined) ?? [],
    })) as MediaGroup[];
  },

  async createMediaGroup(data: { name: string; member_entity_ids: string[]; sync_state?: boolean }): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post('/api/groups/media', data);
    return resp.data;
  },

  async deleteMediaGroup(name: string): Promise<{ status: string; message: string }> {
    const resp = await apiClient.delete(`/api/groups/media/${encodeURIComponent(name)}`);
    return resp.data;
  },

  async getLightPatterns(): Promise<LightPattern[]> {
    const resp = await apiClient.get('/api/groups/patterns');
    return listOf(resp.data, 'patterns').map((p) => ({
      name: String(p.name ?? p.pattern_id ?? p.pattern_name ?? ''),
      steps: (p.steps as unknown[] | undefined) ?? [],
    }));
  },

  async createLightPattern(data: { name: string; steps: Array<{ brightness?: number; color_temp?: number; rgb_color?: number[]; transition?: number; delay?: number }> }): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post('/api/groups/patterns', data);
    return resp.data;
  },

  async deleteLightPattern(name: string): Promise<{ status: string; message: string }> {
    const resp = await apiClient.delete(`/api/groups/patterns/${encodeURIComponent(name)}`);
    return resp.data;
  },

  async executeLightPattern(data: { pattern_name: string; target_cluster?: string }): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post('/execute/groups/patterns', {
      action: 'apply',
      pattern_id: data.pattern_name,
      cluster_id: data.target_cluster || null,
    });
    if (resp.data?.status !== 'SUCCESS') throw new Error(resp.data?.message || 'The pattern could not be applied');
    return resp.data;
  },

  async getTelemetryEnrollments(): Promise<TelemetryEnrollment[]> {
    const resp = await apiClient.get('/api/telemetry/enroll');
    return resp.data.enrollments || [];
  },

  async analyzeTelemetry(entityId: string, hours = 168): Promise<{ status: string; message: string }> {
    // entity_id is required by the analysis endpoint; without it the call 400s.
    const resp = await apiClient.post('/api/telemetry/analyze', { entity_id: entityId, hours });
    return resp.data;
  },

  async getIntercomSessions(): Promise<IntercomSessionData[]> {
    const resp = await apiClient.get('/api/intercom/sessions');
    return resp.data || [];
  },

  async startIntercomSession(data: { target_user_id?: string; target_room?: string; target_entity_ids?: string[]; session_type?: string }): Promise<{ session_id: string; status: string }> {
    const resp = await apiClient.post('/api/intercom/sessions', {
      caller_user_id: 'admin',
      ...data,
    });
    return resp.data;
  },

  async endIntercomSession(session_id: string): Promise<{ status: string; message: string }> {
    const resp = await apiClient.delete(`/api/intercom/sessions/${encodeURIComponent(session_id)}`);
    return resp.data;
  },

  async intercomBroadcast(data: { message: string; target_entity_ids: string[] }): Promise<{ status: string; targets_count: number }> {
    const resp = await apiClient.post('/api/intercom/broadcast', data);
    return resp.data;
  },

  async intercomAnnounce(data: { message: string; target_devices: string[] }): Promise<{ status: string; targets_count: number }> {
    const resp = await apiClient.post('/api/intercom/announce', data);
    return resp.data;
  },

  async getIntercomConfig(): Promise<IntercomConfigData> {
    const resp = await apiClient.get('/api/intercom/config');
    return resp.data;
  },

  async mediaPlay(payload: {
    entity_id?: string;
    device_name?: string;
    query?: string;
    media_type?: string;
    media_content_id?: string;
    enqueue?: string;
    volume?: number;
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/execute/media/play', payload);
    return resp.data;
  },

  async mediaTransport(payload: {
    entity_id?: string;
    command: string;
    volume_level?: number;
    /** Seek target in seconds; only meaningful for command: 'seek'. */
    position?: number;
    /** Target mute state; only meaningful for command: 'volume_mute'. */
    muted?: boolean;
    /** Target shuffle state; only meaningful for command: 'shuffle_set'. */
    shuffle?: boolean;
    /** Target repeat mode; only meaningful for command: 'repeat_set'. */
    repeat?: 'off' | 'all' | 'one';
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/execute/media/transport', payload);
    return resp.data;
  },

  /**
   * Run a Music Assistant JSON-RPC command for a remote speaker.
   *
   * Remote `ma:<id>` players go through the gateway so the browser's Sendspin
   * player stays stopped; only "This device" playback uses it.
   */
  async mediaMaCommand(payload: {
    command: string;
    args?: Record<string, unknown>;
  }): Promise<{ status: string; result?: unknown; message?: string }> {
    const resp = await apiClient.post('/api/media/ma-command', payload);
    return resp.data;
  },

  /** Every media player's state. `silent` for background polling (UX-45). */
  async mediaStatus(opts: { silent?: boolean } = {}): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/execute/media/status', {}, { silent: opts.silent });
    return resp.data;
  },

  async syncMediaState(payload: {
    entity_id: string;
    state: string;
    media_type?: string;
    query?: string;
    media_content_id?: string;
    position?: number;
    duration?: number;
    volume_level?: number;
    is_volume_muted?: boolean;
    media_title?: string;
    media_artist?: string;
    media_album?: string;
    queue?: unknown[];
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/execute/media/state/sync', payload);
    return resp.data;
  },

  async getMediaDetail(uri: string): Promise<Record<string, unknown>> {
    const resp = await apiClient.get('/api/media/detail', { params: { uri } });
    return resp.data;
  },

  /**
   * Resolve an Audiobookshelf item id to the URI Music Assistant can play.
   *
   * MA is not a URL player: it only accepts its own `library://audiobook/<n>`
   * URI, where `<n>` is an MA-internal id. Sending an `audiobookshelf://` or a
   * stream URL instead leaves the player idle with the URI as its track title.
   * The gateway owns that mapping, so the browser never guesses one.
   *
   * Rejects when MA does not have the book; callers must surface that rather
   * than falling back to an unplayable URI.
   */
  async resolveMALibraryUri(absItemId: string, title = ''): Promise<{ ma_uri: string; title: string }> {
    const resp = await apiClient.post('/api/media/ma-library-uri', {
      abs_item_id: absItemId,
      title,
    });
    return resp.data;
  },

  async setMediaFavorite(uri: string, favorite: boolean): Promise<{ status: string; favorite: boolean }> {
    const resp = await apiClient.post('/api/media/favorite', { uri, favorite });
    return resp.data;
  },

  /** A podcast's episodes, newest first, each with the Music Assistant URI that plays it. */
  async getPodcastEpisodes(absItemId: string, title = ''): Promise<{
    status: string;
    episodes: Array<{ uri: string; name: string; duration: number | null; published: number | null; fully_played: boolean | null; resume_position_ms: number | null }>;
  }> {
    const resp = await apiClient.get('/api/media/podcast-episodes', { params: { abs_item_id: absItemId, title }, timeout: 20000 });
    return resp.data;
  },

  async getAudiobookshelfLastPlayed(): Promise<{ status: string; notice?: string; books: Array<{ id: string; title: string; author: string; progress: number; last_played: string | number; library_id: string; is_complete?: boolean }> }> {
    const resp = await apiClient.get('/api/media/audiobookshelf/last-played', { timeout: 10000 });
    return resp.data;
  },

  /**
   * Create any missing Audiobookshelf account for a household member and file each
   * one's own token. Needs a temporary password for the accounts it creates, and an
   * administrator token on the default account. Admin only.
   */
  async provisionAudiobookshelfAccounts(password: string, usernames?: string[]): Promise<{
    status: string;
    created: string[];
    filed: Array<{ username: string; audiobookshelf_user: string }>;
    skipped: Array<{ username: string; reason: string }>;
    music_assistant?: {
      created: string[];
      updated: string[];
      skipped: Array<{ username: string; reason: string }>;
    };
  }> {
    const resp = await apiClient.post(
      '/api/media/audiobookshelf/users/provision',
      usernames && usernames.length ? { password, usernames } : { password },
      { timeout: 120000 },
    );
    return resp.data;
  },

  /**
   * Give each member their own Audiobookshelf token, copied from the account of
   * the same name (Audiobookshelf issues one token per account and has no API to
   * mint another). Admin only. Names are read at the time of the call, so
   * nothing here knows a household member by name.
   */
  async issueAudiobookshelfTokens(usernames?: string[]): Promise<{
    status: string;
    issued: Array<{ username: string; audiobookshelf_user: string }>;
    skipped: Array<{ username: string; reason: string }>;
  }> {
    const resp = await apiClient.post(
      '/api/media/audiobookshelf/users/tokens',
      usernames && usernames.length ? { usernames } : {},
      { timeout: 60000 },
    );
    return resp.data;
  },

  /**
   * One admin answer: the server's accounts beside the people of the household
   * (linked / not linked / refused / account without a person). No token or
   * password is ever included.
   */
  async absAdminAccounts(): Promise<{
    people: Array<{ username: string; state: 'linked' | 'not_linked' | 'refused'; audiobookshelf_user: string | null; reason: string | null }>;
    accounts: Array<{ username: string; state: 'linked' | 'unowned'; person: string | null; is_active: boolean }>;
  }> {
    const resp = await apiClient.get('/api/media/audiobookshelf/admin/accounts', { timeout: 30000 });
    return resp.data;
  },

  /**
   * Plan the Audiobookshelf set-up for the named people (or everyone). Changes
   * nothing - the answer says, for each person, what would happen.
   */
  async absAdminPlan(usernames?: string[]): Promise<{
    plan: Array<{ username: string; action: 'create' | 'link' | 'none' | 'blocked'; detail: string; reason?: string | null }>;
    changes_nothing: boolean;
    confirmed: boolean;
  }> {
    const resp = await apiClient.post(
      '/api/media/audiobookshelf/admin/setup/plan',
      usernames && usernames.length ? { usernames } : {},
      { timeout: 30000 },
    );
    return resp.data;
  },

  /**
   * Confirm the Audiobookshelf set-up. Creates/links accounts and reports, per
   * person, what worked and what did not. Each new account gets its own random
   * password (never returned).
   */
  async absAdminConfirm(usernames?: string[]): Promise<{
    confirmed: boolean;
    worked: string[];
    failed: Array<{ username: string; reason: string }>;
    results: Array<{ username: string; ok: boolean; action?: string; reason?: string | null; detail?: string }>;
  }> {
    const resp = await apiClient.post(
      '/api/media/audiobookshelf/admin/setup/confirm',
      usernames && usernames.length ? { usernames } : {},
      { timeout: 120000 },
    );
    return resp.data;
  },

  /**
   * Turn an Audiobookshelf account on or off. Admin only.
   */
  async absAdminSetActive(accountId: string, isActive: boolean): Promise<{
    status: string;
    account: { id: string; username: string; is_active: boolean; type?: string };
  }> {
    const resp = await apiClient.post(
      `/api/media/audiobookshelf/admin/accounts/${encodeURIComponent(accountId)}/active`,
      { is_active: isActive },
      { timeout: 30000 },
    );
    return resp.data;
  },

  /**
   * Set a new random password for an Audiobookshelf account. Admin only.
   * The password is returned once for copying and is never stored in plain text.
   */
  async absAdminResetPassword(accountId: string): Promise<{
    status: string;
    account: { id: string; username: string; is_active: boolean; type?: string };
    password: string;
  }> {
    const resp = await apiClient.post(
      `/api/media/audiobookshelf/admin/accounts/${encodeURIComponent(accountId)}/password`,
      {},
      { timeout: 30000 },
    );
    return resp.data;
  },

  /**
   * The household's Audiobookshelf connection without its secret. Admin only.
   */
  async absAdminConnection(): Promise<{
    configured: boolean;
    url: string;
    auth: 'api_key' | 'password';
    admin_user: string;
    has_secret: boolean;
  }> {
    const resp = await apiClient.get('/api/media/audiobookshelf/admin/connection', { timeout: 30000 });
    return resp.data;
  },

  /**
   * Can this Audiobookshelf be reached, and does the key belong to an admin?
   * Nothing is saved. Admin only.
   */
  async absAdminTestConnection(payload: {
    url: string;
    auth: 'api_key' | 'password';
    admin_user: string;
    secret: string;
  }): Promise<{
    ok: boolean;
    version?: string;
    message?: string;
    hint?: string;
  }> {
    const resp = await apiClient.post(
      '/api/media/audiobookshelf/admin/connection/test',
      payload,
      { timeout: 40000 },
    );
    return resp.data;
  },

  /**
   * Save the household's Audiobookshelf connection, only after it worked.
   * The key is encrypted by Identity and never comes back. Admin only.
   */
  async absAdminSaveConnection(payload: {
    url: string;
    auth: 'api_key' | 'password';
    admin_user: string;
    secret: string;
  }): Promise<{
    configured: boolean;
    url: string;
    auth: 'api_key' | 'password';
    admin_user: string;
    has_secret: boolean;
  }> {
    const resp = await apiClient.put(
      '/api/media/audiobookshelf/admin/connection',
      payload,
      { timeout: 40000 },
    );
    return resp.data;
  },

  /**
   * Forget the household's Audiobookshelf connection. Admin only.
   */
  async absAdminRemoveConnection(): Promise<{
    configured: boolean;
    url: string;
    auth: 'api_key' | 'password';
    admin_user: string;
    has_secret: boolean;
  }> {
    const resp = await apiClient.delete('/api/media/audiobookshelf/admin/connection', { timeout: 30000 });
    return resp.data;
  },

  /**
   * The household's Music Assistant accounts, and the address people open it at.
   * Admin only: an account Jarvis made has a random password nobody knows (the
   * app signs in with a token), so this is what an administrator reads before
   * giving someone a login they can use themselves.
   */
  async musicAssistantUsers(): Promise<{
    status: string;
    users: Array<{
      username: string;
      user_id?: string;
      display_name?: string | null;
      role: string;
      enabled: boolean;
    }>;
    server?: string | null;
  }> {
    const resp = await apiClient.get('/api/media/music-assistant/users');
    return resp.data;
  },

  /** The password that person signs in to Music Assistant itself with. Admin only. */
  async setMusicAssistantPassword(username: string, password: string): Promise<{
    status: string;
    username: string;
    changed: boolean;
  }> {
    const resp = await apiClient.post(
      '/api/media/music-assistant/users/password',
      { username, password },
      { timeout: 30000 },
    );
    return resp.data;
  },

  /**
   * Unified login (docs/UNIFIED_LOGIN.md): buy a short-lived authorization
   * code for an OAuth2 client (HomeHub's sign-in, and anything else registered
   * in Identity). The request carries this browser's own API key, so Identity
   * knows who is signing in; the answer is a single-use code bound to the PKCE
   * challenge, never a key or a secret.
   */
  async oauthAuthorize(body: {
    client_id: string;
    redirect_uri: string;
    state: string;
    code_challenge?: string;
    code_challenge_method?: string;
    response_type?: string;
    scope?: string;
    nonce?: string;
  }): Promise<{ code: string; state: string; redirect_uri: string; expires_in: number }> {
    const resp = await apiClient.post('/api/oauth/authorize', body, { timeout: 15000 });
    return resp.data;
  },

  /**
   * Whether Music Assistant's Home Assistant plugin is linked to HomeHub.
   * Admin only, and the answer never carries a token - only whether the link
   * exists (the plugin's configured address compared with the hub's), the
   * browser-reachable hub address, whether Jarvis sign-in is available to it
   * (and why not, when it is not), and the loopback browser sign-in warning
   * when there is one.
   */
  async musicAssistantHubLinkStatus(): Promise<{
    status: string;
    connected: boolean;
    hub_url?: string;
    sso_available?: boolean;
    sso_reason?: string;
    browser_signin?: string;
  }> {
    const resp = await apiClient.get('/api/media/music-assistant/hub-link/status');
    return resp.data;
  },

  /** Point Music Assistant's Home Assistant plugin at HomeHub. Admin only. */
  async connectMusicAssistantHub(hubUrl?: string): Promise<{
    status: string;
    instance_id?: string;
    hub_url?: string;
    browser_signin?: string;
  }> {
    const resp = await apiClient.post(
      '/api/media/music-assistant/hub-link',
      hubUrl ? { hub_url: hubUrl } : {},
      { timeout: 30000 },
    );
    return resp.data;
  },

  async playAudiobook(payload: {
    book_id: string;
    entity_id?: string;
    device_name?: string;
    resume?: boolean;
  }): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/execute/audiobookshelf', {
      action: 'play',
      book_id: payload.book_id,
      entity_id: payload.entity_id,
      device_name: payload.device_name,
      resume: payload.resume ?? true,
    });
    return resp.data;
  },

  async getWidgetSettings(): Promise<{
    widgets: Array<{
      widget_key: string;
      visibility: WidgetVisibility;
      order_index: number;
      size: WidgetSize;
      is_pinned: boolean;
      sort_mode: DeviceSortMode | null;
      pinned_devices: string[];
      config: Record<string, unknown>;
      updated_at: number;
    }>;
    quick_assistant_enabled: boolean;
  }> {
    const resp = await apiClient.get('/api/widgets/settings');
    return resp.data;
  },

  // Scheduled telemetry reports (health/fitness + power)

  async getTelemetrySchedules(): Promise<{ jobs: TelemetrySchedule[] }> {
    const resp = await apiClient.get('/api/telemetry/schedules');
    return resp.data;
  },

  async saveTelemetrySchedule(body: {
    type: TelemetryReportType;
    period: TelemetryReportPeriod;
    run_at: string;
    timezone: string;
    enabled: boolean;
  }): Promise<{ job: TelemetrySchedule }> {
    const resp = await apiClient.put('/api/telemetry/schedules', body);
    return resp.data;
  },

  async deleteTelemetrySchedule(jobId: string): Promise<{ deleted: string }> {
    const resp = await apiClient.delete(`/api/telemetry/schedules/${encodeURIComponent(jobId)}`);
    return resp.data;
  },

  async requestTelemetryReport(body: {
    type: TelemetryReportType;
    period: TelemetryReportPeriod;
    timezone?: string;
  }): Promise<{ status: string; job_id: string }> {
    const resp = await apiClient.post('/api/telemetry/reports/request', body);
    return resp.data;
  },

  async getTelemetryReports(params: {
    type?: TelemetryReportType;
    period?: TelemetryReportPeriod;
    limit?: number;
  } = {}): Promise<{ reports: TelemetryReport[] }> {
    const query = new URLSearchParams();
    if (params.type) query.set('type', params.type);
    if (params.period) query.set('period', params.period);
    if (params.limit) query.set('limit', String(params.limit));
    const suffix = query.toString() ? `?${query.toString()}` : '';
    const resp = await apiClient.get(`/api/telemetry/reports${suffix}`);
    return resp.data;
  },

  async getLatestTelemetryReport(
    type: TelemetryReportType = 'health',
    period: TelemetryReportPeriod | 'any' = 'any'
  ): Promise<{ report: TelemetryReport | null }> {
    const query = new URLSearchParams({ type, period });
    const resp = await apiClient.get(`/api/telemetry/reports/latest?${query.toString()}`);
    return resp.data;
  },

  async getTelemetryNotifications(limit = 20): Promise<{ notifications: TelemetryNotification[] }> {
    const resp = await apiClient.get(`/api/telemetry/notifications?limit=${limit}`);
    return resp.data;
  },

  /** A notice's callback or reply button, answered as this person (gateway `POST /api/push/action`). */
  async pushAction(callback: string, params: Record<string, unknown>, reply?: string): Promise<{ status?: string; message?: string }> {
    const resp = await apiClient.post('/api/push/action', reply === undefined ? { callback, params } : { callback, params, reply });
    return resp.data;
  },

  /** Parent-only alerts surface (SOS, screen-time requests, unlock requests, etc.). */
  async getParentAlerts(limit = 50): Promise<{ status: string; alerts: Array<TelemetryNotification & { category?: string }> }> {
    const resp = await apiClient.get('/api/parent/alerts', { params: { limit } });
    return resp.data;
  },

  async getPushPublicKey(): Promise<{ public_key: string | null }> {
    const resp = await apiClient.get('/api/telemetry/push/key');
    return resp.data;
  },

  async subscribePush(subscription: unknown): Promise<{ status: string }> {
    const resp = await apiClient.post('/api/telemetry/push/subscribe', { subscription });
    return resp.data;
  },

  async unsubscribePush(endpoint: string): Promise<{ status: string; removed: boolean }> {
    const resp = await apiClient.post('/api/telemetry/push/unsubscribe', { endpoint });
    return resp.data;
  },

  async updateWidgetSettings(widgetKey: string, updates: Partial<{
    visibility: WidgetVisibility;
    order_index: number;
    size: WidgetSize;
    is_pinned: boolean;
    sort_mode: DeviceSortMode | null;
    pinned_devices: string[];
    config: Record<string, unknown>;
    quick_assistant_enabled: boolean;
  }>): Promise<{ status: string; message?: string }> {
    const resp = await apiClient.put(`/api/widgets/settings/${encodeURIComponent(widgetKey)}`, updates);
    return resp.data;
  },

  /**
   * @param date  `today`, or an explicit YYYY-MM-DD.
   * @param scope Whose chores to fetch. Omitted keeps the server default: an
   *   admin sees the whole family frame, anyone else sees only their own. `me`
   *   narrows even an admin to their own login name.
   */
  async getSkylightChores(date?: string, scope?: string): Promise<{
    status: string;
    message?: string;
    chores?: Array<{
      id: string;
      title: string;
      completed: boolean;
      reward?: number;
      assignees?: string[];
      recurrence?: string;
      stars?: number;
      start?: string;
      start_time?: string | null;
      emoji_icon?: string | null;
    }>;
    assignee_meta?: Record<string, string>;
  }> {
    const params = new URLSearchParams();
    if (date) params.set('date', date);
    if (scope) params.set('scope', scope);
    const query = params.toString();
    const resp = await apiClient.get(`/api/integrations/skylight/chores${query ? `?${query}` : ''}`);
    return resp.data;
  },

  /** Parents: who is on the Skylight chore chart. */
  async getSkylightMembers(): Promise<SkylightMember[]> {
    const resp = await apiClient.get('/api/integrations/skylight/members');
    return skylightOk(resp.data).members ?? [];
  },

  /** Parents: add a chore (one day, or repeating) for one or more people. */
  async addSkylightChore(chore: NewChore): Promise<void> {
    skylightOk((await apiClient.post('/api/integrations/skylight/chores', chore)).data);
  },

  /** Parents: change a chore; `apply_to` one (that day) or all (every day of a repeating one). */
  async updateSkylightChore(choreId: string, change: Partial<NewChore> & { apply_to?: 'one' | 'all' }): Promise<void> {
    skylightOk((await apiClient.patch(`/api/integrations/skylight/chores/${encodeURIComponent(choreId)}`, change)).data);
  },

  /** Parents: remove a chore; `applyTo` one (that day) or all (every day of a repeating one). */
  async removeSkylightChore(choreId: string, applyTo?: 'one' | 'all'): Promise<void> {
    const resp = await apiClient.delete(`/api/integrations/skylight/chores/${encodeURIComponent(choreId)}`, {
      params: applyTo ? { apply_to: applyTo } : undefined,
    });
    skylightOk(resp.data);
  },

  async completeSkylightChore(choreId: string): Promise<{ status: string; message?: string }> {
    const resp = await apiClient.post(`/api/integrations/skylight/chores/${encodeURIComponent(choreId)}/complete`);
    return resp.data;
  },

  async uncompleteSkylightChore(choreId: string): Promise<{ status: string; message?: string }> {
    const resp = await apiClient.post(`/api/integrations/skylight/chores/${encodeURIComponent(choreId)}/uncomplete`);
    return resp.data;
  },

  async getSkylightRewards(): Promise<{
    status: string;
    message?: string;
    rewards?: Array<{
      id: string;
      name: string;
      star_cost: number;
      icon?: string;
      parent_approval?: boolean;
    }>;
  }> {
    const resp = await apiClient.get('/api/integrations/skylight/rewards');
    return resp.data;
  },

  async redeemSkylightReward(rewardId: string, username?: string): Promise<{ status: string; message?: string }> {
    const resp = await apiClient.post(`/api/integrations/skylight/rewards/${encodeURIComponent(rewardId)}/redeem`, {
      user_id: username,
    });
    return resp.data;
  },

  /**
   * Skylight Meals: whether the household account is connected (the cheap
   * credentials probe, no sign-in) and the planner's meal categories. A
   * `configured: false` answer is the Recipes page's "not connected" state.
   */
  async getSkylightMeals(): Promise<{
    status: string;
    configured?: boolean;
    categories?: Array<{ id: string; label: string; color?: string | null }>;
    message?: string;
  }> {
    const resp = await apiClient.get('/api/integrations/skylight/meals', { timeout: 30_000 });
    return resp.data;
  },

  /** Send one recipe to the Skylight Recipe Box (re-sending updates it). */
  async sendSkylightRecipe(body: {
    title: string;
    body?: string;
    description?: string;
    meal_category_id?: string;
    add_to_grocery_list?: boolean;
  }): Promise<{
    status: string;
    message?: string;
    recipe_id?: string | null;
    category_id?: string;
    grocery_list?: boolean;
  }> {
    const resp = await apiClient.post('/api/integrations/skylight/meals/recipe', body, { timeout: 60_000 });
    return resp.data;
  },

  /** Push the week's planned dinners to Skylight as dinner sittings. */
  async pushSkylightWeek(body: {
    days: Array<{ date: string; title: string; body?: string }>;
    add_to_grocery_list?: boolean;
  }): Promise<{
    status: string;
    message?: string;
    planned?: Array<{ date: string; title: string; recipe_id?: string | null; sitting_id?: string | null }>;
    failed?: Array<{ date?: string | null; title?: string | null; reason?: string }>;
  }> {
    const resp = await apiClient.post('/api/integrations/skylight/meals/plan', body, { timeout: 120_000 });
    return resp.data;
  },

  /** Mirror the shopping list onto the frame's default Skylight grocery list. */
  async mirrorSkylightList(body: {
    items: string[];
    replace?: boolean;
  }): Promise<{ status: string; message?: string; added?: number; removed?: number }> {
    const resp = await apiClient.post('/api/integrations/skylight/meals/grocery', body, { timeout: 60_000 });
    return resp.data;
  },

  async getDeviceStates(domains?: string[]): Promise<DeviceEntry[]> {
    const resp = await apiClient.post('/execute/entity/search', {
      query: '',
      domain: domains && domains.length > 0 ? domains.join(',') : null,
      area: null,
      state: null,
      limit: 500,
    });
    // The execution service answers a refused or failed read as a FAILURE body
    // with HTTP 200. Left alone, that rendered as "No favourite devices yet" -
    // a claim about the house when the truth was that we could not ask.
    if (resp.data?.status === 'FAILURE') {
      throw new Error(resp.data.message || 'Could not read your devices');
    }
    return (resp.data.result || []).map((e: { entity_id: string; friendly_name: string; state: string; domain: string; area_id?: string; device_class?: string | null; attributes?: Record<string, number | string | boolean | string[] | null>; last_changed?: string; last_updated?: string }) => {
      const ts = e.last_updated || e.last_changed;
      let lastActivated: number | undefined;
      if (ts) {
        const parsed = Date.parse(ts);
        if (!Number.isNaN(parsed)) lastActivated = parsed;
      }
      return {
        entity_id: e.entity_id,
        friendly_name: e.friendly_name,
        state: e.state,
        domain: e.domain,
        room: e.area_id || undefined,
        last_activated: lastActivated,
        // The search answers device_class beside the attributes; the safety checks read it there.
        attributes: e.device_class ? { ...(e.attributes || {}), device_class: e.device_class } : e.attributes || undefined,
      };
    });
  },

  async toggleDevice(entityId: string, action: 'on' | 'off'): Promise<{ status: string; message?: string }> {
    const domain = entityId.split('.')[0];
    const resp = await apiClient.post('/execute/ha_service', {
      domain,
      service: action === 'on' ? 'turn_on' : 'turn_off',
      entity_id: entityId,
      service_data: null,
    });
    // A refused command arrives as a FAILURE body with HTTP 200, so without
    // this the widget toasted "Command sent" for a lock it was not allowed to
    // touch. `Remote`'s transport call has always checked it; now these do too.
    if (resp.data?.status === 'FAILURE') {
      throw new Error(resp.data.message || 'The home hub refused that');
    }
    return resp.data;
  },

  /**
   * Call any Home Assistant service. `serviceData` maps to the service's
   * own fields (e.g. { temperature: 72 } for climate.set_temperature).
   */
  async callHaService(
    domain: string,
    service: string,
    entityId: string,
    serviceData?: Record<string, unknown> | null
  ): Promise<{ status: string; message?: string }> {
    const resp = await apiClient.post('/execute/ha_service', {
      domain,
      service,
      entity_id: entityId,
      service_data: serviceData ?? null,
    });
    if (resp.data?.status === 'FAILURE') {
      throw new Error(resp.data.message || 'The home hub refused that');
    }
    return resp.data;
  },

  // Companion devices: the signed-in user's own (phones register themselves
  // on login; watches and assistants are added with pairDevice).
  async getCompanionDevices(): Promise<CompanionDevice[]> {
    const resp = await apiClient.get('/api/user-panel/devices');
    return resp.data;
  },

  // A device's battery reports, oldest first (its owner's, or any for an admin).
  async getDeviceBattery(deviceKey: string, hours = 24): Promise<BatteryReading[]> {
    const resp = await apiClient.get(`/api/user-panel/devices/${encodeURIComponent(deviceKey)}/battery`, {
      params: { hours },
    });
    return resp.data;
  },

  // What one device has reported lately: its record, how many of each event
  // arrived and the most recent ones. Every event is from the no-opt-in
  // allowlist, so it is activity and small scalars, never content.
  async getDeviceActivity(deviceKey: string, hours = 24, limit = 50): Promise<DeviceActivity> {
    const resp = await apiClient.get(
      `/api/user-panel/devices/${encodeURIComponent(deviceKey)}/activity`,
      { params: { hours, limit } },
    );
    return resp.data;
  },

  // Per-device step history: {source: {day: steps}}. A source with nothing
  // recorded is absent rather than zero, so a device page can tell "never
  // reported" from "reported nothing". The owner is named rather than assumed,
  // because a device page may be looking at someone else's device; the server
  // applies the usual consent rule to whoever is asking.
  async getStepSources(days = 7, hourly = false, userId?: string): Promise<StepSources> {
    const resp = await apiClient.get('/api/geo/steps/sources', {
      params: { days, hourly: hourly ? 'true' : undefined, user_id: userId },
    });
    return resp.data;
  },

  // Admin: give a companion device to a user ('' unassigns it) or update its kind/label.
  async assignCompanionDevice(deviceKey: string, ownerUsername: string): Promise<CompanionDevice> {
    const resp = await apiClient.patch(`/api/user-panel/devices/${encodeURIComponent(deviceKey)}`, {
      owner_username: ownerUsername,
    });
    return resp.data;
  },

  async updateCompanionDevice(
    deviceKey: string,
    body: { owner_username?: string; kind?: string; label?: string },
  ): Promise<CompanionDevice> {
    const resp = await apiClient.patch(`/api/user-panel/devices/${encodeURIComponent(deviceKey)}`, body);
    return resp.data;
  },

  async pairDevice(body: PairDeviceRequest): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/api/devices/pair', body, { timeout: 60000 });
    return resp.data;
  },

  // Direct ESPHome native-API control (bypasses Home Assistant)
  async esphomeList(device: string): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/execute/esphome', {
      action: 'list',
      device,
    });
    return resp.data;
  },

  async esphomeConfigureJarvis(device: string, jarvisUrl?: string): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/execute/esphome', {
      action: 'configure_jarvis',
      device,
      params: jarvisUrl ? { jarvis_url: jarvisUrl } : null,
    });
    return resp.data;
  },

  /** Forget a device in Jarvis (admin). The device keeps running; its stored
   * address, key and owner are dropped so it can be paired again -- the escape
   * hatch after a USB reflash leaves the stored key stale. */
  async forgetEsphomeDevice(device: string): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/execute/esphome', { action: 'forget', device });
    return resp.data;
  },

  async esphomeCommand(device: string, entity: string, params?: Record<string, unknown>): Promise<ExecutionResponse> {
    const resp = await apiClient.post('/execute/esphome', {
      action: 'call',
      device,
      entity,
      params: params ?? null,
    });
    return resp.data;
  },

  async uploadEsphomeOta(
    device: string,
    file: File,
    password?: string,
  ): Promise<{
    status: string;
    message?: string;
    device: string;
    filename: string;
    bytes: number;
    sha256: string;
    method?: string;
  }> {
    try {
      const form = new FormData();
      form.append('file', file);
      if (password && password.trim()) {
        form.append('password', password.trim());
      }
      const resp = await apiClient.post(`/api/mdm/esphome/${encodeURIComponent(device)}/ota`, form, {
        headers: { 'Content-Type': 'multipart/form-data' },
        timeout: 120000,
      });
      return resp.data;
    } catch (error) {
      return rethrowWithServerDetail(error, 'Could not upload firmware OTA to ESPHome device');
    }
  },

  async getEsphomeDevices(): Promise<EsphomeDevice[]> {
    const settings = await api.getSettings();
    const raw = settings.find(s => s.key === 'esphome_devices')?.value ?? '[]';
    try {
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  },

  async saveEsphomeDevices(devices: EsphomeDevice[]): Promise<GlobalSetting> {
    return api.updateSetting('esphome_devices', JSON.stringify(devices));
  },

  async flashWorkspaceEsphome(
    workspaceId: string,
    payload: { device: string; path: string; password?: string; ota_port?: number },
  ): Promise<{ status: string; message: string; device: string; filename: string; detail?: Record<string, unknown> }> {
    try {
      const resp = await apiClient.post(`/api/workspaces/${encodeURIComponent(workspaceId)}/esphome/flash`, payload, {
        timeout: 120000,
      });
      return resp.data;
    } catch (error) {
      return rethrowWithServerDetail(error, 'Could not flash ESPHome device from workspace');
    }
  },

  async validateWorkspaceEsphome(
    workspaceId: string,
    path: string,
  ): Promise<ExecutionResponse> {
    try {
      const resp = await apiClient.post(`/api/workspaces/${encodeURIComponent(workspaceId)}/esphome/validate`, { path }, {
        timeout: 45000,
      });
      return resp.data;
    } catch (error) {
      return rethrowWithServerDetail(error, 'Could not validate ESPHome configuration');
    }
  },

  async getSystemHealth(): Promise<SystemHealthStatus> {
    const resp = await apiClient.get('/api/admin/services/health');
    return resp.data;
  },

  // Telemetry
  async getTelemetryData(entityId: string, hours?: number): Promise<TelemetryDataResponse> {
    const params = hours ? { hours } : {};
    const resp = await apiClient.get(`/api/telemetry/data/${entityId}`, { params });
    return resp.data;
  },

  async getTelemetrySummary(entityId: string): Promise<TelemetrySummary> {
    const resp = await apiClient.get(`/api/telemetry/summary/${entityId}`);
    return resp.data;
  },

  async triggerTelemetrySnapshot(entityId: string): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post(`/api/telemetry/snapshot/${entityId}`);
    return resp.data;
  },

  async getTelemetryInsights(entityId: string): Promise<TelemetryInsights> {
    const resp = await apiClient.get(`/api/telemetry/insights/${entityId}`);
    return resp.data;
  },

  async enrollTelemetry(entityId: string, config: Partial<TelemetryEnrollment>): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post(`/api/telemetry/enroll/${entityId}`, config);
    return resp.data;
  },

  async updateTelemetryEnrollment(entityId: string, config: Partial<TelemetryEnrollment>): Promise<{ status: string; message: string }> {
    const resp = await apiClient.put(`/api/telemetry/enroll/${entityId}`, config);
    return resp.data;
  },

  async unenrollTelemetry(entityId: string): Promise<{ status: string; message: string }> {
    const resp = await apiClient.delete(`/api/telemetry/enroll/${entityId}`);
    return resp.data;
  },

  // Models
  async getModels(): Promise<ModelsResponse> {
    const resp = await apiClient.get('/api/models');
    return resp.data;
  },

  async switchModel(modelName: string): Promise<ModelSwitchResponse> {
    const resp = await apiClient.post('/api/models/switch', { model_name: modelName });
    return resp.data;
  },

  async unloadModel(): Promise<ModelSwitchResponse> {
    const resp = await apiClient.post('/api/models/unload');
    return resp.data;
  },

  // Ollama-compatible endpoints
  async generate(request: GenerateRequest): Promise<GenerateResponse> {
    const resp = await apiClient.post('/api/generate', request);
    return resp.data;
  },

  async embed(request: EmbeddingsRequest): Promise<EmbeddingsResponse> {
    const resp = await apiClient.post('/api/embeddings', request);
    return resp.data;
  },

  async getTags(): Promise<TagsResponse> {
    const resp = await apiClient.get('/api/tags');
    return resp.data;
  },

  async showModel(request: ShowRequest): Promise<ModelInfo> {
    const resp = await apiClient.post('/api/show', request);
    return resp.data;
  },

  async getHistory(): Promise<Record<string, unknown>[]> {
    const resp = await apiClient.get('/api/history');
    return resp.data;
  },

  async deleteHistory(): Promise<{ status: string; message: string }> {
    const resp = await apiClient.delete('/api/history');
    return resp.data;
  },

  // Workspace files (POST-backed; backend routes are POST)
  async listWorkspaceFiles(workspaceId: string, relative_path = '.', recursive = false, max_depth = 3, more: { max_entries?: number; include_dirs?: boolean } = {}): Promise<WorkspaceFileListResponse> {
    const resp = await apiClient.post('/api/workspaces/files/list', { workspace_id: workspaceId, relative_path, recursive, max_depth, max_entries: 2000, ...more });
    return resp.data;
  },

  async readWorkspaceFile(workspaceId: string, relative_path: string, maxBytes = 200000): Promise<WorkspaceFileReadResponse> {
    const resp = await apiClient.post('/api/workspaces/files/read', { workspace_id: workspaceId, relative_path, max_bytes: maxBytes });
    return resp.data;
  },

  /**
   * `expectedSha` is the hash returned when the file was opened (or the literal
   * 'new' when it must not exist yet). The runtime answers 409 on a mismatch,
   * so a stale editor can never overwrite somebody else's changes by accident.
   */
  async writeWorkspaceFile(workspaceId: string, relative_path: string, content: string, expectedSha?: string): Promise<WorkspaceFileWriteResponse> {
    const resp = await apiClient.post('/api/workspaces/files/write', {
      workspace_id: workspaceId,
      relative_path,
      content,
      ...(expectedSha ? { expected_sha256: expectedSha } : {}),
    });
    return resp.data;
  },

  async deleteWorkspaceFile(workspaceId: string, relative_path: string): Promise<{ status: string; message?: string }> {
    const resp = await apiClient.post('/api/workspaces/files/delete', { workspace_id: workspaceId, relative_path });
    return resp.data;
  },

  async moveWorkspaceFile(workspaceId: string, relative_path: string, new_relative_path: string): Promise<{ status: string; message?: string }> {
    const resp = await apiClient.post('/api/workspaces/files/move', { workspace_id: workspaceId, relative_path, new_relative_path });
    return resp.data;
  },

  // Raw binary (e.g. images) served as a blob for in-browser preview.
  async fetchWorkspaceFileRaw(workspaceId: string, relative_path: string): Promise<Blob> {
    const resp = await apiClient.post('/api/workspaces/files/raw', { workspace_id: workspaceId, relative_path }, { responseType: 'blob' });
    return resp.data;
  },

  // Zip multiple workspace files (possibly across workspaces) into one archive.
  async zipWorkspaceFiles(entries: { workspace_id: string; relative_path: string }[]): Promise<Blob> {
    const resp = await apiClient.post('/api/workspaces/files/zip', { entries }, { responseType: 'blob' });
    return resp.data;
  },

  async writeWorkspaceFileBase64(workspaceId: string, relative_path: string, content_base64: string): Promise<{ status: string; message?: string }> {
    const resp = await apiClient.post('/api/workspaces/files/write', { workspace_id: workspaceId, relative_path, content_base64 });
    return resp.data;
  },

  // Stable Diffusion image tasks (proxied to the alpaca SD backend).
  async generateImage(payload: { prompt: string; model?: string; size?: string; n?: number }): Promise<{ status: string; data?: Array<{ url?: string; b64_json?: string }>; message?: string }> {
    const resp = await apiClient.post('/api/images/generate', payload);
    return resp.data;
  },

  // Edit a picture sent as a data: URL (Family drawings). The gateway starts
  // a job and this polls it, so a long edit never depends on one HTTP request
  // staying open across every proxy. Older gateways answer 404 for the job
  // route, in which case the original synchronous call is still available.
  async editImage(
    payload: { prompt: string; image: string; model?: string; purpose?: string },
    options: { signal?: AbortSignal } = {},
  ): Promise<ImageEditResult> {
    let started: ImageEditResult;
    try {
      const resp = await apiClient.post(
        '/api/images/edit/jobs',
        { ...payload, request_id: newImageEditRequestId() },
        { timeout: 30_000, signal: options.signal },
      );
      started = resp.data;
    } catch (error) {
      if (!isNotFound(error)) throw error;
      const resp = await apiClient.post('/api/images/edit', payload, {
        timeout: 1_200_000,
        signal: options.signal,
      });
      return resp.data;
    }
    if (!['PENDING', 'RUNNING'].includes(started.status) || !started.job_id) return started;
    return waitForImageEdit(fetchImageEditJob, started.job_id, options);
  },

  // Workspace-scoped AI image edit (execution service path). Uses a dedicated
  // long-timeout request: CPU-offloaded image editing takes minutes, and the
  // shared apiClient aborts at 15s.
  //
  // A face swap is a two-image edit: `image_path` is the photo to keep and
  // `face_image_path` is the donor face copied onto it. The server rejects a
  // swap prompt with no donor, so both images are required for a swap.
  async workspaceEditImage(workspaceId: string, payload: { prompt: string; image_path: string; face_image_path?: string; output_path?: string; model?: string; size?: string }): Promise<{ status: string; message?: string; detail?: { output_path?: string; face_swapped?: boolean; face_image_path?: string | null } }> {
    const { baseURL, headers } = directRequestConfig();
    const resp = await axios.post(`/api/workspaces/${workspaceId}/images/edit`, payload, {
      baseURL,
      headers,
      timeout: 640000,
    });
    return resp.data;
  },

  async listImageModels(): Promise<{ status: string; models?: string[]; message?: string }> {
    const resp = await apiClient.get('/api/images/models');
    return resp.data;
  },

  // Beloved Gallery AI clips: start an ephemeral video/GIF job and poll it,
  // mirroring the image-edit job flow. Photos are sent as data: URLs and never
  // stored by the gateway.
  async createVideoJob(
    payload: {
      mode: 'reference' | 'keyframes';
      prompt: string;
      ref_images?: string[];
      /** Single couple photo to animate directly, keeping its faces from frame one. */
      start_image?: string;
      keyframes?: string[];
      output_format?: 'video' | 'gif';
      duration_seconds?: number;
      frames?: number;
      /** Safe render dimensions chosen by the studio preflight. */
      size?: string;
      width?: number;
      height?: number;
      seed?: number;
      audio_prompt?: string;
      with_audio?: boolean;
      ephemeral?: boolean;
      model?: string;
      /** Up to two groups (one per spouse) of 1-4 saved face photos, as data URLs. */
      face_profiles?: string[][];
      /** Beloved finish setting; the gateway chooses matching live add-ons. */
      finish?: 'standard' | 'smooth' | 'tender';
      /** Render quality; Beloved defaults to the high-quality two-stage path. */
      quality?: 'draft' | 'high';
      /** Optional explicit live video add-ons, validated by the gateway/proxy. */
      lora?: string[];
    },
    options: { signal?: AbortSignal; onJobStarted?: (jobId: string) => void } = {},
  ): Promise<VideoJobResult> {
    const resp = await apiClient.post(
      '/api/videos/jobs',
      { ...payload, request_id: newVideoRequestId() },
      { timeout: 30_000, signal: options.signal },
    );
    const started: VideoJobResult = resp.data;
    if (started.job_id) options.onJobStarted?.(started.job_id);
    if (!['PENDING', 'RUNNING'].includes(started.status) || !started.job_id) return started;
    return waitForVideoJob(fetchVideoJob, started.job_id, options);
  },

  async fetchVideoJob(jobId: string): Promise<VideoJobResult> {
    return fetchVideoJob(jobId);
  },

  async suggestVideoPrompt(
    payload: {
      mode: 'reference' | 'keyframes';
      images: string[];
      current_prompt?: string;
      output_format?: 'video' | 'gif';
      with_audio?: boolean;
      /** How expressive the suggested scene should be. */
      romance_level?: 1 | 2 | 3 | 4 | 5 | 6;
      /** Beloved finish setting used to match available video add-ons. */
      finish?: 'standard' | 'smooth' | 'tender';
      /** Up to two groups (one per spouse) of 1-4 saved face photos, as data URLs. */
      face_profiles?: string[][];
      /** Whose story to tell: auto-detect from the opening photo, or force one/both. */
      scene_cast?: 'auto' | 'solo1' | 'solo2' | 'couple';
      /** Descriptions gathered at import time; reusing them skips the vision pass. */
      photo_descriptions?: string[];
      /** Formatted per-spouse face notes gathered at import time. */
      face_notes?: string[];
    },
    options: { signal?: AbortSignal } = {},
  ): Promise<{
    status: string;
    prompt?: string;
    suggested_duration?: number;
    duration_reason?: string;
    directions?: Array<{ label: string; prompt: string }>;
    audio_prompt?: string;
    lora?: string[];
    lora_details?: VideoLoraDetail[];
    warnings?: string[];
    message?: string;
    /** Who the suggested scene holds, when the suggester could tell. */
    scene_cast?: 'solo' | 'couple' | 'auto' | 'solo1' | 'solo2';
  }> {
    const resp = await apiClient.post('/api/videos/suggest-prompt', payload, {
      timeout: 240_000,
      signal: options.signal,
    });
    return resp.data;
  },

  /**
   * Who the opening photo actually shows: the saved spouses it matches.
   * Pure lookup - nothing is stored, and the photo never leaves the couple's
   * device except to be compared against their own saved face profiles.
   */
  async identifyVideoCast(
    payload: { image: string; face_profiles: string[][] },
    options: { signal?: AbortSignal } = {},
  ): Promise<{
    status: string;
    found?: Array<{ name: string; score: number }>;
    names?: string[];
    cast?: 'solo' | 'couple';
    message?: string;
  }> {
    const resp = await apiClient.post('/api/videos/identify-cast', payload, {
      timeout: 60_000,
      signal: options.signal,
    });
    return resp.data;
  },

  /**
   * Read the chosen photos the moment they are imported: what is happening in
   * each one and which saved spouses appear. Nothing is stored anywhere; the
   * descriptions ride in memory so a prompt request can skip the vision pass.
   */
  async analyzeVideoPhotos(
    payload: {
      images: string[];
      face_profiles?: string[][];
      keys?: Array<string | null>;
      store?: 'beloved' | 'memories';
    },
    options: { signal?: AbortSignal } = {},
  ): Promise<{
    status: string;
    store?: 'beloved' | 'memories';
    photos?: Array<{ index: number; description: string; names: string[]; key?: string; stored?: boolean }>;
    names?: string[];
    cast?: 'auto' | 'solo1' | 'solo2' | 'couple';
    face_notes?: string[];
    message?: string;
  }> {
    const resp = await apiClient.post('/api/videos/analyze-photos', payload, {
      timeout: 240_000,
      signal: options.signal,
    });
    return resp.data;
  },

  /** Search one photo-metadata store by plain words in the descriptions. */
  async searchPhotoMetadata(
    params: { store: 'beloved' | 'memories'; q: string; limit?: number },
    options: { signal?: AbortSignal } = {},
  ): Promise<{
    status: string;
    store?: string;
    results?: Array<{ key: string; description: string; at: number; names?: string[] }>;
    total?: number;
    message?: string;
  }> {
    const resp = await apiClient.get('/api/videos/photo-metadata/search', {
      params,
      timeout: 60_000,
      signal: options.signal,
    });
    return resp.data;
  },

  async listVideoModels(): Promise<{ status: string; models?: string[]; message?: string }> {
    const resp = await apiClient.get('/api/videos/models');
    return resp.data;
  },

  /** Every video add-on installed on the render host, for the studio picker. */
  async getVideoLoras(options: { signal?: AbortSignal } = {}): Promise<{
    status: string;
    loras?: Array<{ name: string; label?: string; about?: string }>;
    message?: string;
  }> {
    const resp = await apiClient.get('/api/videos/loras', {
      timeout: 60_000,
      signal: options.signal,
    });
    return resp.data;
  },

  /**
   * What the AI tools can actually do right now. `available: null` means the
   * backend cannot be judged without trying a real request, so the UI must show
   * that as unconfirmed rather than rounding it to yes or no.
   */
  async getAiCapabilities(): Promise<{ capabilities: AiCapability[] }> {
    const resp = await apiClient.get('/api/ai/capabilities');
    return resp.data;
  },

  // Workspace-scoped OCR via the execution service (same path Raven uses).
  // Long timeout: the vision LLM runs on CPU and can take a minute or two.
  async workspaceOcr(workspaceId: string, payload: { image_path: string; task?: string; model?: string }): Promise<{
    status: string;
    message?: string;
    detail?: { full_text?: string; headline?: string; subtext?: string; badge?: string };
  }> {
    const { baseURL, headers } = directRequestConfig();
    const resp = await axios.post(`/api/workspaces/${workspaceId}/ocr`, payload, {
      baseURL,
      headers,
      timeout: 640000,
    });
    return resp.data;
  },

  // Workspace git (tool panel)
  async workspaceGitStatus(workspaceId: string): Promise<GitStatusResponse> {
    const resp = await apiClient.post('/api/workspaces/git/status', { workspace_id: workspaceId });
    return resp.data;
  },
  async workspaceGitBranches(workspaceId: string): Promise<GitBranchesResponse> {
    const resp = await apiClient.post('/api/workspaces/git/branches', { workspace_id: workspaceId });
    return resp.data;
  },
  async workspaceGitCheckout(workspaceId: string, branch: string, create = false, fromRef?: string): Promise<GitCheckoutResponse> {
    const resp = await apiClient.post('/api/workspaces/git/checkout', { workspace_id: workspaceId, branch, create, from_ref: fromRef });
    return resp.data;
  },
  async workspaceGitDiff(workspaceId: string, ref = 'HEAD'): Promise<GitDiffResponse> {
    const resp = await apiClient.post('/api/workspaces/git/diff', { workspace_id: workspaceId, ref });
    return resp.data;
  },
  async workspaceGitAdd(workspaceId: string, pathspecs: string[] = []): Promise<GitStatusResponse> {
    const resp = await apiClient.post('/api/workspaces/git/add', { workspace_id: workspaceId, pathspecs });
    return resp.data;
  },
  async workspaceGitCommit(workspaceId: string, message: string, pathspecs: string[] = []): Promise<GitCommitResponse> {
    const resp = await apiClient.post('/api/workspaces/git/commit', { workspace_id: workspaceId, message, pathspecs });
    return resp.data;
  },
  async workspaceGitPush(workspaceId: string, remote?: string, branch?: string): Promise<GitPushResponse> {
    const resp = await apiClient.post('/api/workspaces/git/push', { workspace_id: workspaceId, remote, branch });
    return resp.data;
  },
  async workspaceGitLog(workspaceId: string, max_count = 20): Promise<GitLogResponse> {
    const resp = await apiClient.post('/api/workspaces/git/log', { workspace_id: workspaceId, max_count });
    return resp.data;
  },
  async workspaceGitFetch(workspaceId: string): Promise<GitPushResponse> {
    const resp = await apiClient.post('/api/workspaces/git/fetch', { workspace_id: workspaceId });
    return resp.data;
  },

  // Two-way (or one-way) sync between a workspace and its Nextcloud folder.
  // Omit direction for the workspace default: two-way for Nextcloud-backed
  // workspaces, push (backup) for git-only ones. A first sync of a large
  // folder can take minutes, so no client timeout.
  async syncWorkspace(workspaceId: string, opts: { direction?: WorkspaceSyncDirection; dry_run?: boolean } = {}): Promise<WorkspaceSyncResponse> {
    const resp = await apiClient.post('/api/workspaces/sync', { workspace_id: workspaceId, ...opts }, { timeout: 0 });
    return resp.data;
  },

  // Upload many files and/or folder trees in one multipart request. `paths`
  // are relative to `relative_path`; `dirs` are folders to create even when
  // empty. Callers batch large selections (see lib/workspaceUpload.ts).
  async uploadWorkspaceFiles(
    workspaceId: string,
    relative_path: string,
    items: { file: File; path: string }[],
    dirs: string[] = [],
    opts: { overwrite?: boolean; onUploadBytes?: (sent: number) => void } = {},
  ): Promise<WorkspaceUploadResponse> {
    const form = new FormData();
    form.append('workspace_id', workspaceId);
    form.append('relative_path', relative_path);
    form.append('overwrite', opts.overwrite === false ? 'false' : 'true');
    for (const d of dirs) form.append('dirs', d);
    for (const item of items) {
      form.append('files', item.file, item.file.name);
      form.append('paths', item.path);
    }
    const resp = await apiClient.post('/api/workspaces/files/upload', form, {
      // The instance default is JSON, which would make axios serialise the
      // FormData as JSON; multipart lets the browser add the boundary.
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 0,
      onUploadProgress: (e) => opts.onUploadBytes?.(e.loaded),
    });
    return resp.data;
  },

  // Workspace <-> Nextcloud/notes copy-on-import transfers.
  async sendNoteToWorkspace(payload: {
    workspace_id?: string;
    local_path?: string;
    title?: string;
    path?: string;
    storage?: string;
    dest_path?: string;
    overwrite_workspace?: boolean;
  }): Promise<{ status: string; message?: string; dest_path?: string }> {
    const resp = await apiClient.post('/api/communication/notes/send-to-workspace', payload);
    return resp.data;
  },

  async listNextcloud(workspaceId: string, path = '/'): Promise<{ status: string; path?: string; entries?: Array<{ name: string; path: string; is_dir: boolean; size?: number; modified?: string }> }> {
    const resp = await apiClient.post('/api/workspaces/nextcloud/list', { workspace_id: workspaceId, path });
    return resp.data;
  },

  async importFromNextcloud(payload: { workspace_id: string; remote_path: string; dest_path?: string; overwrite_workspace?: boolean }): Promise<{ status: string; message?: string; dest_path?: string; imported?: string[] }> {
    const resp = await apiClient.post('/api/workspaces/nextcloud/import', payload);
    return resp.data;
  },

  async exportToNextcloud(payload: { workspace_id: string; workspace_path: string; remote_path: string; overwrite?: boolean }): Promise<{ status: string; message?: string; remote_path?: string; uploaded?: string[]; exists?: boolean }> {
    const resp = await apiClient.post('/api/workspaces/nextcloud/export', payload);
    return resp.data;
  },

  async deleteNextcloudSource(payload: { workspace_id: string; remote_path?: string; workspace_path?: string; confirm: boolean }): Promise<{ status: string; message?: string; deleted?: string }> {
    const resp = await apiClient.post('/api/workspaces/nextcloud/delete-source', payload);
    return resp.data;
  },

  async getNextcloudOrigins(workspaceId: string, workspace_path?: string): Promise<{ status: string; origin?: unknown; origins?: Record<string, unknown> }> {
    const resp = await apiClient.post('/api/workspaces/nextcloud/origins', { workspace_id: workspaceId, workspace_path });
    return resp.data;
  },

  async importNoteToWorkspace(payload: { workspace_id: string; source_path?: string; dest_path?: string; content?: string; content_base64?: string; overwrite_workspace?: boolean }): Promise<{ status: string; message?: string; dest_path?: string }> {
    const resp = await apiClient.post('/api/workspaces/notes/import', payload);
    return resp.data;
  },

  // Missions for a workspace (edit-last-mission / inspect)
  async getWorkspaceMissions(workspaceId: string, limit = 50): Promise<RavenMission[]> {
    const resp = await apiClient.get(`/api/workspaces/${encodeURIComponent(workspaceId)}/raven/missions?limit=${limit}`);
    return resp.data;
  },

  // Admin volumes & service logs
  async getVolumes(): Promise<VolumesResponse> {
    const resp = await apiClient.get('/api/admin/volumes');
    return resp.data;
  },

  async getServiceLogs(serviceName: string, lines?: number): Promise<ServiceLogsResponse> {
    const params = lines ? { lines } : {};
    const resp = await apiClient.get(`/api/admin/services/${serviceName}/logs`, { params });
    return resp.data;
  },

  // RAG
  async getRagIndexedPaths(): Promise<RagIndexedPathsResponse> {
    const resp = await apiClient.get('/rag/indexed-paths');
    return resp.data;
  },

  async syncRagFiles(request: RagSyncFilesRequest): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post('/rag/sync/files', request);
    return resp.data;
  },

  // Execution service endpoints
  async workspaceLint(request: WorkspaceLintRequest): Promise<WorkspaceLintResponse> {
    const resp = await apiClient.post('/execute/workspace_lint', request);
    return resp.data;
  },

  async executeVolumes(request: VolumesExecuteRequest): Promise<{ status: string; message: string }> {
    const resp = await apiClient.post('/execute/volumes', request);
    return resp.data;
  },

  // Discovery
  async getDiscoveryProfile(entityId: string): Promise<DiscoveryProfileResponse> {
    const resp = await apiClient.get(`/discovery/profile/${entityId}`);
    return resp.data;
  },

  async networkScan(request: NetworkScanRequest): Promise<NetworkScanResponse> {
    const resp = await apiClient.post('/discovery/network_scan', request);
    return resp.data;
  },

  async pullServiceImage(serviceName: string): Promise<ImagePullResult> {
    const resp = await apiClient.post(`/api/admin/services/${serviceName}/pull`);
    return resp.data;
  },

  async getPullStatus(serviceName: string): Promise<PullStatus> {
    const resp = await apiClient.get(`/api/admin/services/${serviceName}/pull/status`);
    return resp.data;
  },

  async pullAndRestart(serviceName: string): Promise<PullAndRestartResult> {
    // Pull + recreate (which waits for the new container to be healthy) can take
    // minutes; the gateway allows 450s.
    const resp = await apiClient.post(`/api/admin/services/${serviceName}/pull-and-restart`, undefined, {
      timeout: 460000,
    });
    return resp.data;
  },

  async checkAllUpdates(): Promise<CheckUpdatesResponse> {
    // Registry digest checks can be slow (gateway allows 60s).
    const resp = await apiClient.get('/api/admin/services/updates', { timeout: 90000 });
    return resp.data;
  },

  async restartService(serviceName: string): Promise<{ status: string; message: string }> {
    // A restart onto a new image waits for the new container to be healthy (gateway allows 330s).
    const resp = await apiClient.post(`/api/admin/services/${serviceName}/restart`, undefined, { timeout: 340000 });
    return resp.data;
  },

  // Bible (reading app)
  //
  // No method here takes a username. The gateway always scopes reading state to
  // the caller, so a client that could name someone else would either leak
  // their position or be silently ignored -- neither is worth the API surface.
  // The one cross-user read, `getBibleActivitySummary`, is consent-gated
  // server-side and exists so the family view can ask.
  /** The cameras the caller may see (homehub through the gateway), with their live modes and recordings. */
  async getCameras(): Promise<CameraInfo[]> {
    const resp = await apiClient.get<{ cameras?: CameraInfo[] }>('/api/cameras');
    return resp.data.cameras ?? [];
  },

  /** One camera's recordings between two times (ISO), newest first; the hub allows at most 7 days. */
  async getCameraRecordings(entityId: string, start: string, end: string): Promise<CameraRecordings> {
    const resp = await apiClient.get(`/api/cameras/${encodeURIComponent(entityId)}/recordings`, {
      params: { start, end },
      timeout: 60_000,
    });
    return resp.data;
  },

  /** Which optional home integrations are on (HomeHub, Home Assistant); read once at the gateway's startup. */
  async getIntegrationsStatus(): Promise<IntegrationsStatus> {
    const resp = await apiClient.get('/api/integrations/status');
    return resp.data;
  },

  /** The household forecast and the caller's own weather heads-up (docs/WEATHER.md). */
  /** The caller's forecast (their own place, else home); `household` is always home. */
  async getWeather(household = false): Promise<WeatherResponse> {
    const resp = await apiClient.get('/api/weather', household ? { params: { household: true } } : undefined);
    return resp.data;
  },

  /** Admins: daily weather against energy use, the kWh-per-degree-day fit and the week's projection. */
  async getWeatherEnergy(days = 30): Promise<WeatherEnergyReport> {
    const resp = await apiClient.get('/api/weather/energy', { params: { days } });
    return resp.data;
  },

  /** The caller's own weather place and units (null = the household default the admin set). */
  async getMyWeather(): Promise<MyWeatherPrefs> {
    const resp = await apiClient.get('/api/users/me/weather');
    return myWeather(resp.data);
  },

  async setMyWeather(prefs: Partial<Omit<MyWeatherPrefs, 'live'>>): Promise<MyWeatherPrefs> {
    const resp = await apiClient.put('/api/users/me/weather', prefs);
    return myWeather(resp.data);
  },

  /** Admins: every tracked metric against the weather (fits, rainy vs dry days, insights). */
  async getWeatherCorrelations(days = 60): Promise<WeatherCorrelations> {
    const resp = await apiClient.get('/api/weather/correlations', { params: { days } });
    return resp.data;
  },

  /** Admins: what a hook, action or sensor metric may name (events, services, modes, metrics). */
  async getWeatherIntegrations(): Promise<WeatherIntegrations> {
    const resp = await apiClient.get('/api/weather/integrations');
    return resp.data;
  },

  /** Active official weather alerts for the home location. */
  async getWeatherAlerts(): Promise<{ items: WeatherAlert[]; unavailable?: boolean }> {
    const resp = await apiClient.get('/api/weather/alerts');
    return resp.data;
  },

  /** Admins: send one weather reminder rule to yourself now. */
  async testWeatherReminder(rule: WeatherReminder): Promise<{ sent: boolean; would_trigger: boolean; body: string }> {
    const resp = await apiClient.post('/api/weather/reminders/test', { rule });
    return resp.data;
  },

  async getBibleDaily(work?: string): Promise<BibleDailyResponse> {
    const resp = await apiClient.get('/api/bible/daily', { params: work ? { work } : undefined });
    return resp.data;
  },

  async getBibleVersions(): Promise<{ versions: BibleVersionInfo[]; message?: string }> {
    return withOfflineCopy('versions', async () => (await apiClient.get('/api/bible/versions')).data);
  },

  async getBibleBooks(version?: string): Promise<{ version: string; books: BibleBookInfo[] }> {
    return withOfflineCopy(`books:${version ?? ''}`, async () =>
      (await apiClient.get('/api/bible/books', { params: { version } })).data,
    );
  },

  /**
   * A passage, kept on the device as it is read so it still opens offline. Only
   * an unreachable server falls back to the device copy: an answer from the
   * server (a bad reference, a missing translation) is always shown as itself.
   */
  async getBiblePassage(ref: string, version?: string): Promise<OfflinePassage> {
    try {
      const resp = await apiClient.get('/api/bible/passages', { params: { ref, version } });
      rememberPassage(ref, version, resp.data);
      return resp.data;
    } catch (error) {
      const saved = isUnreachable(error) ? recallPassage(ref, version) : null;
      if (saved) return saved;
      throw error;
    }
  },

  async searchBible(
    q: string,
    options: {
      version?: string;
      book?: string;
      limit?: number;
      offset?: number;
      match?: BibleSearchMatch;
      sort?: BibleSearchSort;
    } = {},
  ): Promise<BibleSearchResult> {
    const resp = await apiClient.get('/api/bible/search', { params: { q, ...options } });
    return resp.data;
  },

  /** A question of the whole Bible; slow on purpose (a model answers), so no short timeout. */
  async askBibleSearch(
    question: string,
    options: { version?: string; scope?: string; depth?: BibleStudyDepth } = {},
  ): Promise<BibleSearchAnswer> {
    const resp = await apiClient.post('/api/bible/search/ask', { question, ...options }, { timeout: 300_000 });
    return resp.data;
  },

  async getBibleVerseOfDay(params: { day?: string; version?: string; scope?: 'all' | 'ot' | 'nt' } = {}): Promise<BibleVerseOfDay> {
    const resp = await apiClient.get('/api/bible/verse-of-day', { params });
    return resp.data;
  },

  /**
   * Jarvis's context note for the Verse of the Day. The first request for a
   * verse can take as long as a study answer; later ones are served from the
   * stored note. `refresh` asks for a new note.
   */
  async getBibleVerseContext(
    params: { day?: string; version?: string; scope?: 'all' | 'ot' | 'nt'; refresh?: boolean } = {},
  ): Promise<BibleVerseContext> {
    const resp = await apiClient.post('/api/bible/verse-of-day/context', params, { timeout: 320_000 });
    return resp.data.context;
  },

  async getBibleDevotional(params: { day?: string; work?: string } = {}): Promise<BibleDevotionalResponse> {
    const resp = await apiClient.get('/api/bible/devotional', { params });
    return resp.data;
  },

  async getBibleDevotionalSources(): Promise<{ sources: BibleDevotionalSourceInfo[] }> {
    const resp = await apiClient.get('/api/bible/devotional/sources');
    return resp.data;
  },

  async getBibleMarks(osis?: string): Promise<{ marks: BibleMark[] }> {
    const resp = await apiClient.get('/api/bible/marks', { params: { osis } });
    return resp.data;
  },

  async putBibleMark(payload: {
    ref: string;
    kind?: 'highlight' | 'bookmark' | 'note';
    color?: string;
    version_code?: string;
    note_path?: string;
    note_preview?: string;
  }): Promise<{ mark: BibleMark }> {
    const resp = await apiClient.put('/api/bible/marks', payload);
    return resp.data;
  },

  async deleteBibleMark(markId: number): Promise<{ deleted: number }> {
    const resp = await apiClient.delete(`/api/bible/marks/${markId}`);
    return resp.data;
  },

  async getBibleState(): Promise<BibleStateResponse> {
    return withOfflineCopy('state', async () => (await apiClient.get('/api/bible/state')).data);
  },

  async putBibleState(
    payload: Partial<BiblePosition> & Partial<BiblePreferences> & { verse_fraction?: number },
  ): Promise<BibleStateResponse> {
    const resp = await apiClient.put('/api/bible/state', payload);
    return resp.data;
  },

  async recordBibleEvent(kind: string, ref = '', value = 0): Promise<{ ok: boolean }> {
    const resp = await apiClient.post('/api/bible/events', { kind, ref, value });
    return resp.data;
  },

  async getBibleStats(days = 30): Promise<BibleStats> {
    const resp = await apiClient.get('/api/bible/stats', { params: { days } });
    return resp.data;
  },

  async getBibleStreaks(): Promise<BibleStreaks> {
    const resp = await apiClient.get('/api/bible/streaks');
    return resp.data;
  },

  async getBibleAchievements(): Promise<BibleAchievementsResponse> {
    const resp = await apiClient.get('/api/bible/achievements');
    return resp.data;
  },

  async getBibleGames(): Promise<{ modes: BibleGameInfo[]; today: string }> {
    const resp = await apiClient.get('/api/bible/games');
    return resp.data;
  },

  async getBibleGame(mode: BibleGameMode, opts: { seed?: string; version?: string } = {}): Promise<BibleGame> {
    const resp = await apiClient.get(`/api/bible/games/${mode}`, { params: opts });
    return resp.data;
  },

  async submitBibleGame(
    mode: BibleGameMode,
    body: { seed: string; version: string; answers: (string | null)[]; duration_ms: number },
  ): Promise<BibleGameResult> {
    const resp = await apiClient.post(`/api/bible/games/${mode}/attempt`, body);
    return resp.data;
  },

  async getBibleGameReview(attemptId: number): Promise<BibleGameReview> {
    const resp = await apiClient.get(`/api/bible/games/attempts/${attemptId}`);
    return resp.data;
  },

  async getBibleLeaderboard(): Promise<BibleLeaderboard> {
    const resp = await apiClient.get('/api/bible/games/leaderboard');
    return resp.data;
  },

  async getBibleMemory(): Promise<BibleMemoryOverview> {
    const resp = await apiClient.get('/api/bible/memorize');
    return resp.data;
  },

  async addBibleMemory(body: { ref?: string; set_id?: string }): Promise<BibleMemoryOverview> {
    const resp = await apiClient.post('/api/bible/memorize', body);
    return resp.data;
  },

  async removeBibleMemory(id: number): Promise<BibleMemoryOverview> {
    const resp = await apiClient.delete(`/api/bible/memorize/${id}`);
    return resp.data;
  },

  async getBibleMemoryDue(limit = 20): Promise<{ due: BibleMemoryVerse[]; count: number }> {
    const resp = await apiClient.get('/api/bible/memorize/due', { params: { limit } });
    return resp.data;
  },

  async recallBibleMemory(id: number, typed: string): Promise<BibleRecallResult> {
    const resp = await apiClient.post(`/api/bible/memorize/${id}/recall`, { typed });
    return resp.data;
  },

  async getBiblePlans(): Promise<{ catalogue: BiblePlanInfo[]; mine: BiblePlanEnrollment[] }> {
    const resp = await apiClient.get('/api/bible/plans');
    return resp.data;
  },

  async getBiblePlan(planId: string): Promise<BiblePlanDetail> {
    const resp = await apiClient.get(`/api/bible/plans/${planId}`);
    return resp.data;
  },

  async getBiblePlanFamily(
    planId: string,
  ): Promise<{ plan_id: string; members: { username: string; completed: number; percent: number; behind: number; finished: boolean }[] }> {
    const resp = await apiClient.get(`/api/bible/plans/${planId}/family`);
    return resp.data;
  },

  async startBiblePlan(planId: string): Promise<BiblePlanEnrollment> {
    const resp = await apiClient.post(`/api/bible/plans/${planId}/start`);
    return resp.data;
  },

  async completeBiblePlanDay(planId: string, day: number): Promise<BiblePlanEnrollment> {
    const resp = await apiClient.post(`/api/bible/plans/${planId}/days/${day}/complete`);
    return resp.data;
  },

  /** What the reader took from a plan day; kept and put into study memory. */
  async saveBiblePlanReflection(planId: string, day: number, text: string): Promise<{ day: number; text: string; remembered?: boolean }> {
    const resp = await apiClient.put(`/api/bible/plans/${planId}/days/${day}/reflection`, { text });
    return resp.data;
  },

  async getBiblePlanReflections(planId: string): Promise<{ reflections: Array<{ day: number; text: string; updated_at: string }> }> {
    const resp = await apiClient.get(`/api/bible/plans/${planId}/reflections`);
    return resp.data;
  },

  /** Promote one of the reader's verse notes into study memory. */
  async rememberBibleNote(markId: number, text: string, reference: string): Promise<{ remembered: boolean; id: string }> {
    const resp = await apiClient.post(`/api/bible/marks/${markId}/remember`, { text, reference });
    return resp.data;
  },

  async undoBiblePlanDay(planId: string, day: number): Promise<BiblePlanEnrollment> {
    const resp = await apiClient.delete(`/api/bible/plans/${planId}/days/${day}`);
    return resp.data;
  },

  async catchUpBiblePlan(planId: string): Promise<BiblePlanEnrollment> {
    const resp = await apiClient.post(`/api/bible/plans/${planId}/catch-up`);
    return resp.data;
  },

  async stopBiblePlan(planId: string): Promise<{ stopped: string }> {
    const resp = await apiClient.delete(`/api/bible/plans/${planId}`);
    return resp.data;
  },

  /** Create a reading group for a plan and invite people to do it together. */
  async createBiblePlanGroup(
    planId: string,
    payload: BiblePlanGroupCreatePayload,
  ): Promise<{ group: BiblePlanGroupBoard; invited: string[]; notified: number }> {
    const resp = await apiClient.post(`/api/bible/plans/${planId}/groups`, payload);
    return resp.data;
  },

  /** My reading groups: the ones I joined and the ones I was invited to. */
  async listBiblePlanGroups(): Promise<{ groups: BiblePlanGroupSummary[] }> {
    const resp = await apiClient.get('/api/bible/plans/groups');
    return resp.data;
  },

  /** The shared board for one reading group (invitees can look too). */
  async getBiblePlanGroup(groupId: number): Promise<BiblePlanGroupBoard> {
    const resp = await apiClient.get(`/api/bible/plans/groups/${groupId}`);
    return resp.data;
  },

  async joinBiblePlanGroup(groupId: number): Promise<{ group: BiblePlanGroupBoard }> {
    const resp = await apiClient.post(`/api/bible/plans/groups/${groupId}/join`);
    return resp.data;
  },

  async declineBiblePlanGroup(groupId: number): Promise<{ status: string }> {
    const resp = await apiClient.post(`/api/bible/plans/groups/${groupId}/decline`);
    return resp.data;
  },

  /** Leave the group; my reading plan and progress are kept. */
  async leaveBiblePlanGroup(groupId: number): Promise<{ status: string }> {
    const resp = await apiClient.post(`/api/bible/plans/groups/${groupId}/leave`);
    return resp.data;
  },

  /** End the group (creator only); everyone keeps their own plan. */
  async deleteBiblePlanGroup(groupId: number): Promise<{ status: string }> {
    const resp = await apiClient.delete(`/api/bible/plans/groups/${groupId}`);
    return resp.data;
  },

  /** Nudge the members who haven't read today. */
  async nudgeBiblePlanGroup(groupId: number, username?: string): Promise<{ nudged: string[]; skipped: { username: string; reason: string }[] }> {
    const resp = await apiClient.post(`/api/bible/plans/groups/${groupId}/nudge`, username ? { username } : {});
    return resp.data;
  },

  async getBibleActivitySummary(userId: string): Promise<BibleActivitySummary> {
    const resp = await apiClient.get('/api/bible/activity/summary', { params: { user_id: userId } });
    return resp.data;
  },

  async getBibleActivityFeed(limit = 20): Promise<BibleActivityFeed> {
    const resp = await apiClient.get('/api/bible/activity/feed', { params: { limit } });
    return resp.data;
  },

  /** Use a grace day to preserve the streak across one missed day. */
  async useBibleGraceDay(): Promise<{ ok: boolean; grace_day_date: string; message: string }> {
    const resp = await apiClient.post('/api/bible/streak/freeze');
    return resp.data;
  },

  /** Get an encouraging verse for someone returning after a break. */
  async getBibleWelcomeBackVerse(): Promise<{ reference: string; text: string; book: string; chapter: number; verse: number }> {
    const resp = await apiClient.get('/api/bible/encouragement/welcome-back');
    return resp.data;
  },

  /** Get the encouraging verse for a streak milestone. */
  async getBibleStreakMilestoneVerse(days: number): Promise<{ reference: string; text: string; book: string; chapter: number; verse: number }> {
    const resp = await apiClient.get(`/api/bible/encouragement/streak-milestone/${days}`);
    return resp.data;
  },

  /** Get a random encouraging verse for daily reminders. */
  async getBibleDailyEncouragement(): Promise<{ reference: string; text: string; book: string; chapter: number; verse: number }> {
    const resp = await apiClient.get('/api/bible/encouragement/daily');
    return resp.data;
  },

  /** A Blue Letter Bible link: the verse in `version` (KJV when BLB lacks it), or its interlinear tab. */
  async getBlbLink(ref: string, tool?: 'interlinear', version?: string): Promise<BibleBlbLink> {
    const resp = await apiClient.get('/api/bible/blb/link', { params: { ref, tool, version } });
    return resp.data;
  },

  /** The imported word-by-word interlinear for a passage (`available` false when none). */
  /** Whether a Strong's concordance is installed, so the reader can offer a word study. */
  async getBibleLexiconStatus(): Promise<BibleLexiconStatus> {
    const resp = await apiClient.get('/api/bible/lexicon/status');
    return resp.data;
  },

  async getBibleLexiconEntry(strongs: string, offset = 0, limit = 50): Promise<BibleLexiconEntry> {
    const resp = await apiClient.get(`/api/bible/lexicon/${encodeURIComponent(strongs)}`, { params: { offset, limit } });
    return resp.data;
  },

  async getBibleLexiconVerse(ref: string): Promise<BibleLexiconVerse> {
    const resp = await apiClient.get('/api/bible/lexicon/verse', { params: { ref } });
    return resp.data;
  },

  async searchBibleLexicon(q: string): Promise<{ query: string; results: BibleLexiconHit[] }> {
    const resp = await apiClient.get('/api/bible/lexicon/search', { params: { q } });
    return resp.data;
  },

  async getBibleInterlinear(ref: string): Promise<BibleInterlinear> {
    const resp = await apiClient.get('/api/bible/interlinear', { params: { ref } });
    return resp.data;
  },

  async getBibleEditions(version?: string): Promise<BibleEditionsResponse> {
    const resp = await apiClient.get('/api/bible/editions', {
      params: { version },
    });
    return resp.data;
  },

  async getBibleStudyNotes(
    ref: string,
    version?: string,
    opts: {
      edition?: string;
      kind?: BibleStudyNoteKind[];
      crossVersion?: boolean;
    } = {},
  ): Promise<BibleStudyNotesResponse> {
    const resp = await apiClient.get('/api/bible/study/notes', {
      params: {
        ref,
        version,
        edition: opts.edition,
        kind: opts.kind?.join(','),
        cross_version: opts.crossVersion ? true : undefined,
      },
    });
    return resp.data;
  },

  async getBibleVoices(): Promise<BibleVoicesResponse> {
    const resp = await apiClient.get('/api/bible/voices');
    return resp.data;
  },
  async getBibleNarration(ref: string, version?: string, voice?: string): Promise<BibleNarration> {
    const resp = await apiClient.get('/api/bible/narration', {
      params: { ref, version, voice },
      timeout: 320_000,
    });
    return resp.data;
  },

  /**
   * How a passage will be spoken: how many pieces, and which are already cached.
   *
   * Costs nothing to ask, and lets playback start on the first piece instead of
   * waiting for a whole chapter to be rendered.
   */
  async getBibleNarrationPlan(
    ref: string,
    version?: string,
    voice?: string,
  ): Promise<BibleNarrationPlan> {
    const resp = await apiClient.get('/api/bible/narration/plan', {
      params: { ref, version, voice },
      timeout: 320_000,
    });
    return resp.data;
  },

  /**
   * One piece of a passage's narration.
   *
   * The generous timeout is the engine's, not the network's: synthesis is
   * CPU-bound and the server may be busy, and a piece that is refused after
   * minutes is worse than one that arrives late.
   */
  async getBibleNarrationChunk(
    ref: string,
    index: number,
    version?: string,
    voice?: string,
  ): Promise<BibleNarrationChunk> {
    const resp = await apiClient.get('/api/bible/narration/chunk', {
      params: { ref, index, version, voice },
      timeout: 320_000,
    });
    return resp.data;
  },

  /**
   * Ask about the passage being read.
   *
   * The bible service picks the verses and study notes itself, so the question
   * cannot be asked about a passage other than the one named here. A cold model
   * load can take minutes, hence the long timeout: the reading routes abort at
   * 15s and this one must not.
   */


  async getBibleImports(): Promise<BibleImportsResponse> {
    const resp = await apiClient.get('/api/bible/admin/imports');
    return resp.data;
  },

  async getBibleProviderTranslations(
    code: string,
  ): Promise<{ provider: BibleImportProviderInfo; translations: BibleRemoteTranslation[]; count: number }> {
    const resp = await apiClient.get(`/api/bible/admin/providers/${code}/translations`);
    return resp.data;
  },

  async runBibleImport(payload: {
    code: string;
    kind: BibleImportKind;
    name?: string;
    sha256?: string;
    source_path?: string;
    edition?: string;
    edition_name?: string;
    publisher?: string;
    rights_holder?: string;
    import_notes?: boolean;
    provider?: string;
    provider_id?: string;
    /** A file in the Nextcloud book library; fetched and then imported. */
    library_path?: string;
    /** Fetch one book to prove the parsing, then install nothing. */
    dry_run?: boolean;
    /** Refuse this run if it would need more than this many new requests. */
    budget?: number;
  }): Promise<BibleImportRun> {
    const resp = await apiClient.post('/api/bible/admin/imports', payload);
    return resp.data;
  },

  async uploadBibleImport(form: FormData): Promise<BibleImportRun> {
    const resp = await apiClient.post('/api/bible/admin/imports/upload', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return resp.data;
  },

  /** Imported devotional and study books (admin). */
  async getBibleAdminBooks(): Promise<BibleImportedBooksResponse> {
    const resp = await apiClient.get('/api/bible/admin/books');
    return resp.data;
  },

  /** Browse Nextcloud Books or the Calibre shelf for PDF/EPUB books. */
  async browseBibleBooks(source: 'nextcloud' | 'calibre', path = ''): Promise<BibleBookListing> {
    const resp = await apiClient.get('/api/bible/admin/books/browse', {
      params: { source, path },
      timeout: 90_000,
    });
    return resp.data;
  },

  async importBibleBook(payload: {
    source: 'nextcloud' | 'calibre';
    path: string;
    title?: string;
    author?: string;
    kind: 'devotional' | 'study';
  }): Promise<{ status: string; book: BibleImportedBookDetail['book']; bytes?: number }> {
    const resp = await apiClient.post('/api/bible/admin/books/import', payload, { timeout: 180_000 });
    return resp.data;
  },

  async uploadBibleBook(form: FormData): Promise<{ status: string; book: BibleImportedBookDetail['book']; bytes?: number }> {
    const resp = await apiClient.post('/api/bible/admin/books/upload', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 180_000,
    });
    return resp.data;
  },

  async deleteBibleBook(bookId: number): Promise<{ status: string; id: number }> {
    const resp = await apiClient.delete(`/api/bible/admin/books/${bookId}`);
    return resp.data;
  },

  /** Books available to readers. */
  async getBibleImportedBooks(kind?: 'devotional' | 'study'): Promise<BibleImportedBooksResponse> {
    const resp = await apiClient.get('/api/bible/imported-books', { params: kind ? { kind } : undefined });
    return resp.data;
  },

  async getBibleImportedBook(bookId: number): Promise<BibleImportedBookDetail> {
    const resp = await apiClient.get(`/api/bible/imported-books/${bookId}`);
    return resp.data;
  },

  async getBibleImportedBookChapter(bookId: number, ordinal: number): Promise<BibleBookChapter> {
    const resp = await apiClient.get(`/api/bible/imported-books/${bookId}/chapters/${ordinal}`);
    return resp.data;
  },

  /** Where a saved place (a section id, or an ordinal saved before a reformat) is now. */
  async resolveBibleBookPlace(
    bookId: number,
    place: { section?: string; ordinal?: number; legacy?: boolean },
  ): Promise<{ book_id: number; ordinal: number; section_id: string; label: string }> {
    const resp = await apiClient.get(`/api/bible/imported-books/${bookId}/resolve`, { params: place });
    return resp.data;
  },

  /** An image from an imported book, as a blob (the request carries the session). */
  async getBibleBookAsset(bookId: number, key: string): Promise<Blob> {
    const resp = await apiClient.get(`/api/bible/imported-books/${bookId}/assets/${encodeURIComponent(key)}`, {
      responseType: 'blob',
    });
    return resp.data;
  },

  /** How a study section is read aloud: its pieces and the blocks each one speaks. */
  async getStudyNarrationPlan(bookId: number, ordinal: number, voice?: string): Promise<StudyNarrationPlan> {
    const resp = await apiClient.get(`/api/bible/imported-books/${bookId}/chapters/${ordinal}/narration/plan`, {
      params: voice ? { voice } : undefined,
    });
    return resp.data;
  },

  /** One spoken piece of a study section; the first play renders it, later plays are cached. */
  async getStudyNarrationChunk(
    bookId: number,
    ordinal: number,
    index: number,
    voice?: string,
  ): Promise<StudyNarrationChunk> {
    const resp = await apiClient.get(`/api/bible/imported-books/${bookId}/chapters/${ordinal}/narration/chunk`, {
      params: voice ? { index, voice } : { index },
      timeout: 200_000,
    });
    return resp.data;
  },

  /** What reformatting a book with the import normaliser would change. Writes nothing. */
  async previewBibleBookReformat(bookId: number, assist = false): Promise<StudyReformatPreview> {
    const resp = await apiClient.post(
      `/api/bible/admin/books/${bookId}/reformat/preview`,
      { assist },
      { timeout: 300_000 },
    );
    return resp.data;
  },

  /** Apply a previewed reformat; readers' places are mapped to the new sections. */
  async applyBibleBookReformat(
    bookId: number,
    token: string,
  ): Promise<{ status: string; book: BibleImportedBook; mapping: StudyReformatPreview['mapping'] }> {
    const resp = await apiClient.post(
      `/api/bible/admin/books/${bookId}/reformat/apply`,
      { token },
      { timeout: 300_000 },
    );
    return resp.data;
  },

  async askBibleBookQuestion(
    bookId: number,
    ordinal: number,
    question: string,
  ): Promise<{ answer: string; book_id: number; ordinal: number; question: string }> {
    const resp = await apiClient.post(
      `/api/bible/imported-books/${bookId}/chapters/${ordinal}/ask`,
      { question },
      { timeout: 300_000 },
    );
    return resp.data;
  },

  async getBibleDevotionalWorks(): Promise<{ works: BibleDevotionalWork[] }> {
    const resp = await apiClient.get('/api/bible/devotional/works');
    return resp.data;
  },

  /** Store how a devotional advances: a reading every day or one a week. */
  async setBibleDevotionalCadence(bookId: number, cadence: 'day' | 'week') {
    const res = await apiClient.post<{ book: BibleImportedBook }>(
      `/api/bible/devotional/book/${bookId}/cadence`,
      { cadence },
      { timeout: 60_000 },
    );
    return res.data;
  },

  async getBibleDevotionalBook(
    bookId: number,
    day?: string,
  ): Promise<{ day: string; entry: Record<string, unknown> }> {
    const resp = await apiClient.get(`/api/bible/devotional/book/${bookId}`, {
      params: day ? { day } : undefined,
    });
    return resp.data;
  },

  async listBibleStudySessions(): Promise<{ sessions: BibleStudySession[]; count: number }> {
    const resp = await apiClient.get('/api/bible/study/sessions');
    return resp.data;
  },

  async searchBibleStudyMemory(query: string): Promise<BibleStudyMemoryResponse> {
    const resp = await apiClient.get('/api/bible/study/sessions/search', {
      params: { q: query },
    });
    return resp.data;
  },

  async createBibleStudySession(payload: {
    reference: string;
    version?: string;
    edition?: string;
    title?: string;
  }): Promise<{ session: BibleStudySession }> {
    const resp = await apiClient.post('/api/bible/study/sessions', payload);
    return resp.data;
  },

  async getBibleStudySession(sessionId: number): Promise<{ session: BibleStudySession }> {
    const resp = await apiClient.get(`/api/bible/study/sessions/${sessionId}`);
    return resp.data;
  },

  async addBibleStudyTurn(
    sessionId: number,
    payload: { question: string; answer: string; references: string[] },
  ): Promise<{ turn: Record<string, unknown> }> {
    const resp = await apiClient.post(`/api/bible/study/sessions/${sessionId}/turn`, payload);
    return resp.data;
  },

  async deleteBibleStudySession(sessionId: number): Promise<{ status: string; id: number }> {
    const resp = await apiClient.delete(`/api/bible/study/sessions/${sessionId}`);
    return resp.data;
  },

  /** Which books have an imported interlinear (admin). */
  async getBibleInterlinearCoverage(): Promise<BibleInterlinearCoverage> {
    const resp = await apiClient.get('/api/bible/admin/interlinear');
    return resp.data;
  },

  /** Import a STEPBible TAGNT/TAHOT tagged text (admin). */
  async uploadBibleInterlinear(file: File): Promise<BibleInterlinearImport> {
    const form = new FormData();
    form.append('file', file, file.name);
    const resp = await apiClient.post('/api/bible/admin/interlinear/upload', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 600_000,
    });
    return resp.data;
  },

  /** What installing this translation online would cost, before any of it is spent. */
  async getBibleProviderEstimate(
    code: string,
    translationId: string,
  ): Promise<BibleProviderEstimate> {
    const resp = await apiClient.get(`/api/bible/admin/providers/${code}/estimate`, {
      params: { translation_id: translationId },
    });
    return resp.data;
  },

  /**
   * List one folder of the Nextcloud book library.
   *
   * A POST because the folder is operator input: WebDAV names carry slashes and
   * can carry semicolons, so a query string is the wrong place for one.
   */
  /** Books tagged "Bible" in the Calibre library, with what each would install as. */
  async getTaggedBibles(): Promise<{ books: TaggedBible[]; count: number; auto_sync_hours: number }> {
    const resp = await apiClient.get('/api/bible/admin/library/tagged', { timeout: 120_000 });
    return resp.data;
  },

  /** Install (or reinstall) one tagged Bible; `code` names the translation when the title does not. */
  /** Books tagged Concordance or Strong's in Calibre, and which one is installed. */
  async getConcordances(): Promise<BibleConcordances> {
    const resp = await apiClient.get('/api/bible/admin/library/concordances', { timeout: 120_000 });
    return resp.data;
  },

  /** Start reading one tagged concordance into the lexicon; it runs in the background. */
  async installConcordance(id: number): Promise<{ state: string; title: string }> {
    const resp = await apiClient.post(`/api/bible/admin/library/concordances/${id}/install`);
    return resp.data;
  },

  async installTaggedBible(id: number, code?: string): Promise<BibleImportRun> {
    const resp = await apiClient.post(`/api/bible/admin/library/tagged/${id}/install`, { code: code ?? '' }, { timeout: 900_000 });
    return resp.data;
  },

  async getBibleLibrary(path?: string): Promise<BibleLibraryListing> {
    const resp = await apiClient.post('/api/bible/admin/library', { path: path ?? '' });
    return resp.data;
  },

  /** A music suggestion for the signed-in member, derived from their listening. */
  async getMusicRecommendation(): Promise<{ status: string; recommendation: { lane: string; artist: string; style: string; reason: string; matched_on: string; kind: string } | null }> {
    const resp = await apiClient.get('/api/recommendations/music');
    return resp.data;
  },

  /** A video/creator suggestion for the signed-in member, derived from their watching. */
  async getVideoRecommendation(): Promise<{ status: string; recommendation: { theme: string; creator: string | null; style: string; reason: string; matched_on: string; kind: string; redeemed: boolean; redirect_to?: string } | null }> {
    const resp = await apiClient.get('/api/recommendations/video');
    return resp.data;
  },

  /** A podcast suggestion for the signed-in member, derived from their listening. */
  async getPodcastRecommendation(): Promise<{ status: string; recommendation: { theme: string; show: string | null; host: string | null; style: string; reason: string; matched_on: string; kind: string; redeemed: boolean; redirect_to?: string } | null }> {
    const resp = await apiClient.get('/api/recommendations/podcast');
    return resp.data;
  },

  /** A book suggestion for the signed-in member, derived from their reading. */
  async getGameRecommendation(): Promise<{ status: string; recommendation: { theme: string; game: string | null; style: string; reason: string; matched_on: string; kind: string; redeemed: boolean; redirect_to?: string } | null }> {
    const resp = await apiClient.get('/api/recommendations/game');
    return resp.data;
  },

  async getActivityRecommendation(): Promise<{ status: string; recommendation: { theme: string; activity: string; style: string; reason: string; matched_on: string; kind: string } | null }> {
    const resp = await apiClient.get('/api/recommendations/activity');
    return resp.data;
  },

  async getBookRecommendation(): Promise<{ status: string; recommendation: { theme: string; title: string | null; author: string | null; style: string; reason: string; matched_on: string; kind: string; redeemed: boolean; redirect_to?: string } | null }> {
    const resp = await apiClient.get('/api/recommendations/book');
    return resp.data;
  },
};

/** The server's `detail` in an error that came back as bytes (a download's error), or ''. */
function arrayBufferDetail(data: ArrayBuffer): string {
  try {
    return String((JSON.parse(new TextDecoder().decode(data)) as { detail?: unknown }).detail ?? '');
  } catch {
    return '';
  }
}

/** The restore routes, as lib/privateChatBackupFile.ts restoreBackup wants them. */
export const privateChatRestoreClient: RestoreClient = {
  begin: (registry, merge) => api.beginPrivateChatRestore(registry, merge),
  have: (token) => api.privateChatRestoreHave(token),
  putBlob: (token, id, data) => api.restorePrivateChatBlob(token, id, data),
  records: (token, batch) => api.restorePrivateChatRecords(token, batch),
  finish: (token) => api.finishPrivateChatRestore(token),
};

// Unlocking a private chat anywhere makes its backup key if it has none (lib/privateChatBackupKey.ts).
configureBackupKeys({ getChat: (token) => api.getPrivateChat(token), putBackupKey: (token, body) => api.putPrivateChatBackupKey(token, body) });

/** Notice category to on/off; a category that is absent is on. */
/** One waiting place reminder, as geo keeps it (docs/NOTES.md, Reminders (place)). */
export interface PlaceReminder {
  id: string;
  zone: string;
  zone_name: string;
  on: 'arrive' | 'leave';
  title: string;
  url: string | null;
  created_at: number;
}

export type NotificationPreferences = Record<string, boolean>;

/** One app on one phone using Jarvis for push (GET /api/push/up). */
export interface PushAppRegistration {
  /** Android package name, e.g. com.nextcloud.talk2. */
  app: string;
  token?: string;
  topic?: string;
  endpoint?: string;
  device_id?: string;
  created_at?: string;
}

function booleanMap(value: unknown): NotificationPreferences {
  const out: NotificationPreferences = {};
  if (!value || typeof value !== 'object') return out;
  for (const [key, on] of Object.entries(value as Record<string, unknown>)) {
    if (typeof on === 'boolean') out[key] = on;
  }
  return out;
}

function stringList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.filter((v): v is string => typeof v === 'string');
}

export interface NotificationPreferencesState {
  /** Every category's on/off state (docs/PUSH.md); absent means on. */
  preferences: NotificationPreferences;
  /** The categories a minor may not switch off (their parents' call). Empty for grown-ups. */
  locked: string[];
}

export function preferencesState(value: unknown): NotificationPreferencesState {
  const obj = (value && typeof value === 'object' ? value : {}) as Record<string, unknown>;
  return {
    preferences: booleanMap(obj.preferences ?? obj),
    locked: stringList(obj.locked),
  };
}

export interface RavenLearningItem {
  id: string;
  content: string;
  metadata: Record<string, unknown>;
  created_at: number;
  usage_count: number;
  last_used_at: string | null;
  // Structured, honest lesson fields (true source of truth).
  rule: string;
  root_cause: string;
  outcome: string; // 'success' | 'partial' | 'failure'
  confidence: number;
  applied_count: number;
  supersedes: string[];
}

export interface RavenLearningsResponse {
  status: string;
  count: number;
  items: RavenLearningItem[];
}
