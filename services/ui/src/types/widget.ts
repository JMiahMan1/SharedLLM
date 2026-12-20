export type WidgetKey =
  | 'energy_insights'
  | 'ambient_timer'
  | 'quick_notes'
  | 'active_media'
  | 'chores_progress'
  | 'upcoming_events'
  | 'quick_assistant'
  | 'device_control'
  | 'workspaces'
  | 'health_activity'
  | 'health_today'
  | 'garden_today'
  | 'climate'
  | 'presence'
  | 'bible_daily'
  | 'recommendations'
  | 'weather'
  | 'note'
  | 'picture';

export type WidgetVisibility = 'visible' | 'hidden' | 'removed';
export type WidgetSize = 'small' | 'medium' | 'wide' | 'tall';
export type DeviceSortMode = 'most_used' | 'by_time' | 'favorites' | 'off';

export interface UserWidgetSettings {
  widget_key: string;
  visibility: WidgetVisibility;
  order_index: number;
  size: WidgetSize;
  is_pinned: boolean;
  sort_mode: DeviceSortMode | null;
  pinned_devices: string[];
  config: Record<string, unknown>;
  updated_at: number;
}

export interface WidgetDef {
  key: WidgetKey;
  label: string;
  icon: React.ComponentType<{ size?: number }>;
  minSize: WidgetSize;
  defaultSize: WidgetSize;
  mountConditions?: (capabilities: CapabilityPayload) => boolean;
  requiresQuickAssistantEnabled?: boolean;
  /**
   * A management widget: hidden from normal users entirely, not merely
   * disabled. Resolved by `isWidgetVisible` in the widget store, which is the
   * one place both the dashboard and the settings catalog read from.
   */
  adminOnly?: boolean;
}

export interface CapabilityPayload {
  has_energy_data?: boolean;
  has_active_media?: boolean;
  has_chore_system?: boolean;
  has_skylight?: boolean;
  has_lights?: boolean;
  has_tvs?: boolean;
  has_timer?: boolean;
  has_notes?: boolean;
  has_events?: boolean;
  has_quick_assistant?: boolean;
  has_assignable_devices?: boolean;
  /** A home hub is connected: HomeHub or Home Assistant (`GET /api/integrations/status`). */
  has_home_hub?: boolean;
  /** The HomeHub integration specifically is on. */
  has_homehub?: boolean;
}

export interface WidgetInstance {
  def: WidgetDef;
  userSettings: UserWidgetSettings;
  isActive: boolean;
}

export interface DeviceEntry {
  entity_id: string;
  friendly_name: string;
  domain: string;
  state: string;
  room?: string;
  last_activated?: number;
  attributes?: Record<string, number | string | boolean | string[] | null>;
}

export interface CalendarEvent {
  /** Skylight event id or Nextcloud UID: what edit and delete act on. */
  id?: string;
  summary: string;
  start_time: string;
  end_time?: string;
  location?: string;
  integration?: string;
  calendar?: string;
  all_day?: boolean;
  /** A repeating Nextcloud event: an edit or delete applies to every repeat. */
  recurring?: boolean;
  /** Server-side capability metadata: whether the caller may edit/delete this
   *  event, and why not if not. Enforced server-side; the UI reflects it. */
  can_edit?: boolean;
  can_delete?: boolean;
  read_only_reason?: string;
}

/** A calendar owner (person). Events whose `calendar` is in `accounts` are
 *  colored/labeled by this person. Lets users assign accounts to people and
 *  merge duplicates (e.g. robinrivera85 + robin). Stored in calendar settings. */
export interface CalendarPerson {
  id: string;
  name: string;
  color: string;
  accounts: string[];
}

export interface ChoreItem {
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
}

export interface WidgetContextMenuProps {
  widgetKey: WidgetKey;
  userSettings: UserWidgetSettings;
  def: WidgetDef;
  onToggleVisibility: (widgetKey: WidgetKey, visible: boolean) => void;
  onTogglePin: (widgetKey: WidgetKey) => void;
  onResize: (widgetKey: WidgetKey, size: WidgetSize) => void;
  onReorder: (widgetKey: WidgetKey, newIndex: number) => void;
  /** Position of this widget within the currently visible board. */
  currentIndex: number;
  totalWidgets: number;
  onRemove: (widgetKey: WidgetKey) => void;
  className?: string;
}

export interface DeviceControlGroup {
  title: string;
  devices: DeviceEntry[];
}

export interface IWidgetProps {
  settingsButton: React.ReactNode;
  userSettings: UserWidgetSettings;
  onTogglePin: () => void;
}

export interface IActiveMediaWidgetProps extends IWidgetProps {
  onMediaStop?: () => void;
}

/**
 * Climate widget layout.
 * - `auto`  : one device renders as the dial, two or more render as tiles.
 * - `dial`  : always the Nest-style dial, focused on one device at a time.
 * - `tiles` : always the multi-room tile grid.
 */
export type ClimateLayout = 'auto' | 'dial' | 'tiles';

export interface ClimateConfig {
  /** climate.* entity ids shown by this widget, in display order. */
  devices?: string[];
  layout?: ClimateLayout;
}

/** The note widget (Home Assistant's markdown card): markdown, drawn without raw HTML. */
export interface NoteConfig {
  title?: string;
  markdown?: string;
}

/** The picture widget (Home Assistant's picture card): an https link or a small uploaded image. */
export interface PictureConfig {
  /** `https://...`, or `data:image/...;base64,...` for an upload. */
  src?: string;
  caption?: string;
  alt?: string;
}
