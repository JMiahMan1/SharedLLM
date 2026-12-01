/**
 * Wire types for the unified media endpoints (docs/MEDIA_OVERHAUL.md Section 7.5).
 *
 * These mirror the Pydantic models in `services/gateway/media_models.py`.
 * The JSON Schemas are generated from those models into
 * `./__generated__/schemas.json` and validated against fixtures by
 * `schemaContract.test.ts`; keep both in sync when a field changes.
 */

/** Per-service failure notes for a partial response (Section 4.5). */
export interface MediaErrorInfo {
  ma: string | null
  abs: string | null
}

/** A normalized playable item from either Music Assistant or ABS. */
export interface MediaItem {
  uri: string
  name: string
  media_type: string
  artist: string
  /** The first artist's MA URI ('' when unknown), for "Go to artist". */
  artist_uri: string
  album: string
  /** The album's MA URI ('' when unknown), for "Go to album". */
  album_uri: string
  image: string
  duration: number | null
  version: string
  favorite: boolean | null
}

/** An Audiobookshelf library (the `audiobooks` library tab). */
export interface MediaLibrary {
  id: string
  name: string
  media_type: string
}

/** One call for Listen Now (GET /api/media/home). */
export interface MediaHomeResponse {
  recent: MediaItem[]
  continue: MediaItem[]
  playlists: MediaItem[]
  favorites: MediaItem[]
  radio: MediaItem[]
  errors: MediaErrorInfo
}

/** Unified search results (GET /api/media/search). */
export interface MediaSearchResponse {
  top: MediaItem | null
  tracks: MediaItem[]
  artists: MediaItem[]
  albums: MediaItem[]
  playlists: MediaItem[]
  audiobooks: MediaItem[]
  podcasts: MediaItem[]
  authors: MediaItem[]
  errors: MediaErrorInfo
}

/** A track, chapter, album or episode under a media item detail. */
export interface MediaItemChild {
  uri: string
  name: string
  media_type: string
  artist: string
  artist_uri: string
  album: string
  album_uri: string
  image: string
  duration: number | null
  start?: number | null
  index: number | null
}

/** Album/artist/playlist/book/podcast detail with children (GET /api/media/item). */
export interface MediaItemDetail {
  uri: string
  name: string
  media_type: string
  artist: string
  album: string
  image: string
  duration: number | null
  description: string
  children: MediaItemChild[]
  /** Audiobookshelf books: the listener's own saved position in seconds
   *  (from their ABS account); null when not started or finished. */
  resume_position?: number | null
  /** Their progress through the book, 0..1 (1 when finished). */
  progress?: number | null
  is_finished?: boolean | null
  errors: MediaErrorInfo
}

/** A paginated library tab (GET /api/media/library/{tab}). */
export interface MediaLibraryResponse {
  tab: string
  items: MediaItem[]
  libraries: MediaLibrary[]
  offset: number
  limit: number
  errors: MediaErrorInfo
}

/** Favorite items (GET /api/media/favorites). */
export interface MediaFavoritesResponse {
  items: MediaItem[]
  errors: MediaErrorInfo
}

/** Playback progress push (POST /api/media/abs/progress). */
export interface AbsProgressRequest {
  item_id: string
  episode_id?: string | null
  current_time: number
  duration: number
  is_finished?: boolean
}

/** Result of a progress push. */
export interface AbsProgressResponse {
  status: string
  item_id: string
  episode_id?: string | null
  message: string
}

/** Every model name present in `__generated__/schemas.json`. */
export type MediaSchemaName =
  | 'MediaErrorInfo'
  | 'MediaItem'
  | 'MediaLibrary'
  | 'MediaHomeResponse'
  | 'MediaSearchResponse'
  | 'MediaItemChild'
  | 'MediaItemDetail'
  | 'MediaLibraryResponse'
  | 'MediaFavoritesResponse'
  | 'AbsProgressRequest'
  | 'AbsProgressResponse'

/* Playback domain (Section 6.3). The web player's own state stays in
   `useMAWebPlayer`; these describe every other output in the house. */

/** Where playback goes: '' is this device, `ma:<id>` a Music Assistant player
 *  Home Assistant does not expose, anything else a Home Assistant entity id. */
export type OutputId = string

export const THIS_DEVICE: OutputId = ''

export type OutputKind = 'web' | 'ma' | 'ha'

export function outputKind(id: OutputId): OutputKind {
  if (!id) return 'web'
  return id.startsWith('ma:') ? 'ma' : 'ha'
}

export type PlaybackStatus = 'idle' | 'playing' | 'paused' | 'buffering'

export type RepeatMode = 'off' | 'all' | 'one'

/** What a remote output is playing. */
export interface NowPlayingItem {
  uri: string
  title: string
  artist: string
  album: string
  image: string
  durationSec: number
  isLive?: boolean
}

/** A remote output as the store knows it: fed by the status poll, Music
 *  Assistant's player list and the media event stream. */
export interface RemotePlayer {
  id: OutputId
  kind: Exclude<OutputKind, 'web'>
  name: string
  available: boolean
  status: PlaybackStatus
  item: NowPlayingItem | null
  /** Position at `positionUpdatedAt` (ms epoch); see `livePosition`. */
  positionSec: number
  positionUpdatedAt: number
  /** 0-100, or null when the device does not report one. */
  volume: number | null
  muted: boolean
  shuffle: boolean | null
  repeat: RepeatMode | null
  groupMembers: string[]
  iconKind: 'tv' | 'speaker'
  maPlayerId: string | null
  appName: string | null
  /** Bumped on every queue change, so queue views know to refetch. */
  queueVersion: number
}

/* Requests the media screens make (moved from components/media/types.ts). */

/** What a screen asks to play. Audiobookshelf items are resolved to a Music
 *  Assistant URI (or an ABS session, for Home Assistant speakers) at play
 *  time; everything else is already a Music Assistant URI. */
export type PlayRequest =
  | { kind: 'uri'; uri: string; title: string }
  | { kind: 'abs'; id: string; title: string; /** The book's length, when known (for progress). */ durationSec?: number | null; /** Where this listener left off (s), from their own ABS progress; undefined means look it up. */ resumeSec?: number | null }

/** Where a queued item goes: right after the current one, or at the end. */
export type QueueOption = 'next' | 'add'

/** One entry in the device picker. `id` is '' for this device's web player,
 *  `ma:<player_id>` for a Music Assistant-only player, else an HA entity id. */
export interface DeviceOption {
  id: string
  name: string
  detail: string
  online: boolean
}

/** A player row from POST /execute/media/status (`detail.all_players`). */
export interface MediaStatus {
  entity_id?: string
  friendly_name?: string
  state?: string
  media_title?: string
  media_artist?: string
  media_album?: string
  volume_level?: number | null
  is_volume_muted?: boolean
  position?: number
  duration?: number
  entity_picture?: string
  media_content_id?: string
  media_type?: string
  ma_player_id?: string | null
  icon_kind?: string | null
  app_name?: string | null
  /** Players grouped with this one (HA entity ids or MA player ids). */
  group_members?: string[]
  /** When `position` was read (ISO), so the clock can run on from it. */
  media_position_updated_at?: string | null
  shuffle?: boolean | null
  repeat?: string | null
}

/** One podcast show in Audiobookshelf, and why it may look quiet. */
export interface AbsPodcastShow {
  library_id: string
  library_name: string
  id: string
  title: string
  author: string
  cover_path: string
  episodes: number
  newest_episode_at: string | null
  newest_episode_title: string | null
  last_checked_at: string | null
  days_since_episode: number | null
  days_since_check: number | null
  auto_download: boolean
  has_feed: boolean
  needs_feed: boolean
  never_checked: boolean
  stale_check: boolean
  behind: boolean
  /** Episodes its feed lists that Audiobookshelf has not taken. Null when the
   *  feed was not read (the show is keeping up, or has no feed address). */
  feed_newer: number | null
  feed_newest_at: string | null
  error?: string
}

/** GET /api/media/audiobookshelf/podcasts */
export interface AbsPodcastsResponse {
  status: string
  libraries: Array<{ id: string; name: string }>
  shows: AbsPodcastShow[]
  behind_days?: number | null
  stale_check_days?: number | null
  notice?: string
}
