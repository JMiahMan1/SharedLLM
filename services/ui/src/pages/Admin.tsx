import { useEffect, useMemo, useRef, useState } from 'react';
import PasswordField from '../components/ui/PasswordField';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  Cpu,
  Edit3,
  KeyRound,
  RefreshCcw,
  Save,
  Search,
  Settings2,
  Shield,
  Trash2,
  UserPlus,
  Database,
  Cloud,
  Globe,
  ShieldAlert,
  Code2,
  BarChart3,
  HardDrive,
  Layers,
  Lightbulb,
  Play,
  Plus,
  Activity,
  Radio,
  Megaphone,
  Phone,
  Server,
  Power,
  ArrowUpCircle,
  PowerOff,
  RefreshCw,
  Users,
  UsersRound,
  Sparkles,
  BookMarked,
  Wifi,
  Archive,
  Gauge,
} from 'lucide-react';
import toast from 'react-hot-toast';
import { ExportSheet } from '../components/settings/AccountExportPanel';
import SecretInput from '../components/ui/SecretInput';
import SystemValueHint from '../components/ui/SystemValueHint';
import AccountAuditPanel from '../components/admin/AccountAuditPanel';
import HealthOverviewPanel from '../components/admin/HealthOverviewPanel';
import { INTEGRATIONS, canReveal, credentialPayload, inUse, missingFields, prefill, validateIntegrations, type Defaults } from '../lib/credentialForm';
import { api } from '../services/api';
import { errorText } from '../lib/errorText';
import type {
  DeviceAssignment,
  DiscoveredUser,
  GlobalSetting,
  LogEntry,
  FaultEntry,
  PullStatus,
  UserProfile,
  RagStats,
} from '../services/api';
import Modal from '../components/ui/Modal';
import { SharedCredentialsCard } from '../components/admin/SharedCredentialsCard';
import { EntityProtectionPanel } from '../components/admin/EntityProtectionPanel';
import { RolesPanel } from '../components/admin/RolesPanel';
import { HubDevicesPanel } from '../components/admin/HubDevicesPanel';
import { VoiceRecognitionPanel } from '../components/admin/VoiceRecognitionPanel';
import { WhisperModePanel } from '../components/admin/WhisperModePanel';
import FamilyPanel from '../components/settings/FamilyPanel';
import { HomeAlertsPanel } from '../components/admin/HomeAlertsPanel';
import { WeatherRemindersPanel } from '../components/admin/WeatherRemindersPanel';
import { WeatherIntegrationsPanel } from '../components/admin/WeatherIntegrationsPanel';
import MailcowConnectionCard from '../components/admin/MailcowConnectionCard';
import MailcowOverviewCard from '../components/admin/MailcowOverviewCard';
import HelpTooltip from '../components/ui/HelpTooltip';
import ServiceAccessSetup from '../components/admin/ServiceAccessSetup';
import EntitySearchDropdown from '../components/ui/EntitySearchDropdown';
import EntityMultiSelect from '../components/ui/EntityMultiSelect';
import LLMSettings from '../components/settings/LLMSettings';
import BluetoothDiagnostics from '../components/wander/BluetoothDiagnostics';
import HardwarePanel from '../components/settings/HardwarePanel';
import HubNotConnected from '../components/admin/HubNotConnected';
import LightGroupsPanel from '../components/devices/LightGroupsPanel';
import { LIGHT_GROUPS_KEY, getLightGroups } from '../lib/lightGroups';
import { useIntegrations } from '../hooks/useIntegrations';
import CompanionDevicesPanel from '../components/settings/CompanionDevicesPanel';
import RavenOpsPanel from '../components/settings/RavenOpsPanel';
import DnsManagementPanel from '../components/settings/DnsManagementPanel';
import TelemetryAdminPanel from '../components/settings/TelemetryAdminPanel';
import StarBalance from '../components/wander/StarBalance';
import BibleAdminPanel from '../components/admin/BibleAdminPanel';
import AdminPeople from '../components/admin/AdminPeople';
import NetworkPanel from '../components/admin/NetworkPanel';
import { FirmwarePanel } from '../components/admin/FirmwarePanel';
import SystemStoragePanel from '../components/admin/SystemStoragePanel';
import { DeviceAccessPage } from '../components/admin/DeviceAccessPage';
import { confirmDialog } from '../components/ui/confirmDialog';
import SignInResetPanel, { HouseholdBadge, TestAccountBadge, UserSignInResetButton } from '../components/admin/SignInResetPanel';

type AdminTab = 'people' | 'users' | 'device-access' | 'groups' | 'hardware' | 'firmware' | 'telemetry' | 'storage' | 'network' | 'intercom' | 'raven' | 'settings' | 'database' | 'health' | 'services' | 'bible';

const tabs: { id: AdminTab; label: string; icon: React.ElementType; path: string }[] = [
  { id: 'users', label: 'Users & Devices', icon: Shield, path: '/admin/users' },
  { id: 'device-access', label: 'Device Access', icon: Users, path: '/admin/device-access' },
  { id: 'people', label: 'People', icon: UsersRound, path: '/admin/people' },
  { id: 'groups', label: 'Device Groups', icon: Layers, path: '/admin/groups' },
  { id: 'hardware', label: 'Hardware', icon: Cpu, path: '/admin/hardware' },
  { id: 'firmware', label: 'Firmware', icon: ArrowUpCircle, path: '/admin/firmware' },
  { id: 'telemetry', label: 'Telemetry', icon: Activity, path: '/admin/monitor' },
  { id: 'storage', label: 'Storage', icon: HardDrive, path: '/admin/storage' },
  { id: 'network', label: 'Network', icon: Wifi, path: '/admin/network' },
  { id: 'intercom', label: 'Intercom', icon: Phone, path: '/admin/intercom' },
  { id: 'raven', label: 'Raven Ops', icon: ShieldAlert, path: '/admin/ops' },
  { id: 'settings', label: 'LLM & Settings', icon: Code2, path: '/admin/integrations' },
  { id: 'database', label: 'Database & Audit', icon: BarChart3, path: '/admin/database' },
  { id: 'health', label: 'Audit & Health', icon: Gauge, path: '/admin/health' },
  { id: 'services', label: 'System Services', icon: Server, path: '/admin/services' },
  { id: 'bible', label: 'Bible', icon: BookMarked, path: '/admin/bible' },
];

/** Tabs that work on the home hub's devices: left out of the tab bar while no hub is connected. */
const HUB_TABS: ReadonlySet<AdminTab> = new Set<AdminTab>(['groups', 'telemetry', 'device-access']);
/** Intercom parts that send to the hub's speakers and TVs. */
const HUB_INTERCOM_TABS = new Set(['broadcast', 'announce']);

const adminTabFromPathname = (pathname: string): AdminTab => {
  if (pathname.startsWith('/admin/ops')) return 'raven';
  if (pathname.startsWith('/admin/groups')) return 'groups';
  if (pathname.startsWith('/admin/hardware')) return 'hardware';
  if (pathname.startsWith('/admin/firmware')) return 'firmware';
  if (pathname.startsWith('/admin/monitor')) return 'telemetry';
  if (pathname.startsWith('/admin/storage')) return 'storage';
  if (pathname.startsWith('/admin/network')) return 'network';
  if (pathname.startsWith('/admin/integrations')) return 'settings';
  if (pathname.startsWith('/admin/sounds')) return 'database';
  if (pathname.startsWith('/admin/database')) return 'database';
  if (pathname.startsWith('/admin/intercom')) return 'intercom';
  if (pathname.startsWith('/admin/users')) return 'users';
  if (pathname.startsWith('/admin/device-access')) return 'device-access';
  if (pathname.startsWith('/admin/services')) return 'services';
  if (pathname.startsWith('/admin/health')) return 'health';
  if (pathname.startsWith('/admin/bible')) return 'bible';
  if (pathname.startsWith('/admin/people')) return 'people';
  return 'users';
};

type UserFormState = {
  username: string;
  full_name: string;
  is_admin: boolean;
  account_scope: 'family' | 'external';
  allowed_apps: string[];
  password: string;
  ha_url: string;
  ha_token: string;
  nextcloud_url: string;
  nextcloud_user: string;
  nextcloud_pass: string;
  github_url: string;
  github_user: string;
  github_token: string;
  gitlab_url: string;
  gitlab_user: string;
  gitlab_token: string;
  audiobookshelf_url: string;
  audiobookshelf_user: string;
  audiobookshelf_pass: string;
  audiobookshelf_api_key: string;
  mass_url: string;
  mass_token: string;
  malwarebazaar_key: string;
  google_books_key: string;
};

const EXTERNAL_APP_OPTIONS: { id: string; label: string }[] = [
  { id: 'games', label: 'Games' },
];

const emptyUserForm: UserFormState = {
  username: '',
  full_name: '',
  is_admin: false,
  account_scope: 'family',
  allowed_apps: [],
  password: '',
  ha_url: '',
  ha_token: '',
  nextcloud_url: '',
  nextcloud_user: '',
  nextcloud_pass: '',
  github_url: '',
  github_user: '',
  github_token: '',
  gitlab_url: '',
  gitlab_user: '',
  gitlab_token: '',
  audiobookshelf_url: '',
  audiobookshelf_user: '',
  audiobookshelf_pass: '',
  audiobookshelf_api_key: '',
  mass_url: '',
  mass_token: '',
  malwarebazaar_key: '',
  google_books_key: '',
};

const toUserForm = (user?: UserProfile | null): UserFormState => ({
  username: user?.username ?? '',
  full_name: user?.full_name ?? '',
  is_admin: Boolean(user?.is_admin),
  account_scope: user?.account_scope === 'external' ? 'external' : 'family',
  allowed_apps: Array.isArray(user?.allowed_apps) ? [...user!.allowed_apps!] : [],
  password: '',
  ha_url: String(user?.ha_url ?? ''),
  ha_token: '',
  nextcloud_url: String(user?.nextcloud_url ?? ''),
  nextcloud_user: String(user?.nextcloud_user ?? ''),
  nextcloud_pass: '',
  github_url: String(user?.github_url ?? ''),
  github_user: String(user?.github_user ?? ''),
  github_token: '',
  gitlab_url: String(user?.gitlab_url ?? ''),
  gitlab_user: String(user?.gitlab_user ?? ''),
  gitlab_token: '',
  audiobookshelf_url: String(user?.audiobookshelf_url ?? ''),
  audiobookshelf_user: String(user?.audiobookshelf_user ?? ''),
  audiobookshelf_pass: '',
  audiobookshelf_api_key: String(user?.audiobookshelf_api_key ?? ''),
  mass_url: String(user?.mass_url ?? ''),
  mass_token: '',
  malwarebazaar_key: '',
  google_books_key: '',
});

const NO_SERVICE_DEFAULTS = { urls: {} as Record<string, string | null>, source: {} as Record<string, string> };

/** Every integration field the dialog edits, from the shared integration list. */
const CREDENTIAL_KEYS = INTEGRATIONS.flatMap((i) => i.fields.map((f) => f.key));

/** The logins the household account can hold (services/identity/household_account.py). */
const HOUSEHOLD_INTEGRATIONS = new Set(['home_assistant', 'nextcloud', 'audiobookshelf', 'music_assistant']);

const normalizeServiceKey = (name: string): string =>
  name.replace(/^sharedllm_/, '').replace(/_1$/, '').replace(/-/g, '_');

// How a fault group is shown: what still needs somebody stands out.
const FAULT_STATES: Record<FaultEntry['state'], { label: string; className: string }> = {
  new: { label: 'New', className: 'border-red-400/40 bg-red-500/15 text-red-300' },
  known: { label: 'Known', className: 'border-amber-400/40 bg-amber-500/15 text-amber-300' },
  solved: { label: 'Solved', className: 'border-slate-500/40 bg-slate-500/15 text-slate-300' },
};
const FAULTS_SHOWN = 5;
const FAULT_TIME: Intl.DateTimeFormatOptions = { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' };
type FaultAction = { state: FaultEntry['state']; label: string };
const FAULT_SOLVED: FaultAction = { state: 'solved', label: 'Solved' };
const FAULT_OPEN: FaultAction = { state: 'new', label: 'Open again' };
const FAULT_ACTIONS: Record<FaultEntry['state'], FaultAction[]> = {
  new: [{ state: 'known', label: 'Known, stay quiet' }, FAULT_SOLVED],
  known: [FAULT_SOLVED, FAULT_OPEN],
  solved: [FAULT_OPEN],
};

const Admin = () => {
  const queryClient = useQueryClient();
  const { anyHub, homehub } = useIntegrations();
  const location = useLocation();
  const navigate = useNavigate();
  const activeTab = adminTabFromPathname(location.pathname);
  // On a phone most tabs sit off-screen in the scrolling strip; bring the open one into view.
  const activeTabRef = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    activeTabRef.current?.scrollIntoView?.({ block: 'nearest', inline: 'center' });
  }, [activeTab]);
  const [isUserModalOpen, setIsUserModalOpen] = useState(false);
  const [editingUser, setEditingUser] = useState<UserProfile | null>(null);
  const [userForm, setUserForm] = useState<UserFormState>(emptyUserForm);
  const [clearIntegrations, setClearIntegrations] = useState<string[]>([]);
  const [prefilled, setPrefilled] = useState<Defaults>({});
  const { data: serviceDefaults = NO_SERVICE_DEFAULTS } = useQuery({
    queryKey: ['service-defaults'],
    queryFn: () => api.getServiceDefaults(),
    staleTime: 300_000,
  });
  const [deviceId, setDeviceId] = useState('');
  const [deviceUsername, setDeviceUsername] = useState('');
  const [settingsDrafts, setSettingsDrafts] = useState<Record<string, string>>({});
  const [newSettingKey, setNewSettingKey] = useState('');
  const [newSettingValue, setNewSettingValue] = useState('');
  const [discoveryFilter, setDiscoveryFilter] = useState('');
  const [passwordModalUser, setPasswordModalUser] = useState<string | null>(null);
  const [sharesUser, setSharesUser] = useState<string | null>(null);
  const [exportUser, setExportUser] = useState<{ username: string; name: string } | null>(null);
  const [newPassword, setNewPassword] = useState('');
  const [inspectingCollection, setInspectingCollection] = useState<string | null>(null);
  const [inspectLimit, setInspectLimit] = useState(50);
  const [showAudit, setShowAudit] = useState(false);
  const [groupTab, setGroupTab] = useState<'media' | 'lights' | 'patterns'>('media');
  const [newGroupName, setNewGroupName] = useState('');
  const [newGroupMembers, setNewGroupMembers] = useState('');
  const [newPatternName, setNewPatternName] = useState('');
  const [newPatternSteps, setNewPatternSteps] = useState('');
  const [executePatternName, setExecutePatternName] = useState('');
  const [executeTargetCluster, setExecuteTargetCluster] = useState('');
  const [intercomTab, setIntercomTab] = useState<'sessions' | 'broadcast' | 'announce' | 'config'>('sessions');
  const [broadcastMessage, setBroadcastMessage] = useState('');
  const [broadcastTargets, setBroadcastTargets] = useState('');
  const [announceMessage, setAnnounceMessage] = useState('');
  const [announceTargets, setAnnounceTargets] = useState('');
  const [intercomSessionTarget, setIntercomSessionTarget] = useState('');
  const [intercomSessionType, setIntercomSessionType] = useState<'twoway' | 'broadcast' | 'announcement'>('twoway');
  const [activePullService, setActivePullService] = useState<string | null>(null);
  const [updatingService, setUpdatingService] = useState<string | null>(null);
  const [restartingService, setRestartingService] = useState<string | null>(null);
  const [downloadedUpdates, setDownloadedUpdates] = useState<Record<string, boolean>>({});
  const refreshTimersRef = useRef<number[]>([]);
  const [starUser, setStarUser] = useState('');

  useEffect(() => {
    const timers = refreshTimersRef.current;
    return () => {
      for (const id of timers) {
        window.clearTimeout(id);
      }
      timers.length = 0;
    };
  }, []);

  const scheduleHealthRefresh = () => {
    queryClient.invalidateQueries({ queryKey: ['system-health'] });
    queryClient.invalidateQueries({ queryKey: ['service-updates'] });
    for (const delayMs of [3500, 9000]) {
      const id = window.setTimeout(() => {
        queryClient.invalidateQueries({ queryKey: ['system-health'] });
        queryClient.invalidateQueries({ queryKey: ['service-updates'] });
      }, delayMs);
      refreshTimersRef.current.push(id);
    }
  };

  // A failed read used to render a header with nothing under it, which reads
  // the same as a household with no accounts.
  const {
    data: users = [],
    isLoading: usersLoading,
    isError: usersError,
    error: usersErrorObj,
    refetch: refetchUsers,
  } = useQuery<UserProfile[]>({
    // Test accounts too: an admin has to see (and tell apart) every account.
    queryKey: ['users', 'include-test-accounts'],
    queryFn: () => api.getUsers({ includeTestAccounts: true }),
  });

  const { data: discoveryData, refetch: refetchDiscoveredUsers, isFetching: isDiscovering } = useQuery<{ users: DiscoveredUser[]; warnings: string[]; errors: string[] }>({
    queryKey: ['discovered-users'],
    queryFn: () => api.discoverUsers(),
    enabled: activeTab === 'users',
  });
  const discoveredUsers = useMemo(() => discoveryData?.users ?? [], [discoveryData]);
  const discoveryWarnings = discoveryData?.warnings ?? [];
  const discoveryErrors = discoveryData?.errors ?? [];

  const { data: roleCatalog } = useQuery({
    queryKey: ['roles'],
    queryFn: () => api.getRoles(),
    enabled: activeTab === 'users',
  });
  const roleNames = (user: UserProfile) =>
    (roleCatalog?.roles ?? []).filter((r) => user.role_ids?.includes(r.id)).map((r) => r.name).join(' | ');

  const { data: devices = [] } = useQuery<DeviceAssignment[]>({
    queryKey: ['devices'],
    queryFn: () => api.getDevices(),
    enabled: activeTab === 'users',
  });

  const { data: settings = [] } = useQuery<GlobalSetting[]>({
    queryKey: ['settings'],
    queryFn: () => api.getSettings(),
    enabled: activeTab === 'database',
  });

  const { data: logs = [] } = useQuery<LogEntry[]>({
    // The audit stream is a separate read: account and admin events only,
    // kept for 90 days instead of the ordinary log's 30.
    queryKey: ['admin-logs', showAudit],
    queryFn: () => api.getLogs(12, undefined, showAudit ? 'audit' : undefined),
    refetchInterval: 10000,
    enabled: activeTab === 'database',
  });

  // Fault groups: the same problem counted across the last 30 days, with a
  // state an admin can change (known = no more notices, solved = handled).
  const [allFaults, setAllFaults] = useState(false);
  const faultsQuery = useQuery<FaultEntry[]>({
    queryKey: ['admin-faults'],
    queryFn: () => api.getFaults(),
    refetchInterval: 30000,
    enabled: activeTab === 'database',
  });
  const faults = faultsQuery.data ?? [];

  const faultStateMutation = useMutation({
    mutationFn: ({ fingerprint, action }: { fingerprint: string; action: FaultEntry['state'] }) =>
      api.setFaultState(fingerprint, action),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['admin-faults'] }),
    onError: (error: unknown) => toast.error(errorText(error)),
  });
  
  const { data: ragStats } = useQuery<RagStats>({
    queryKey: ['rag-stats'],
    queryFn: () => api.getRagStats(),
    enabled: activeTab === 'database',
  });

  const { data: collectionDocs, isFetching: isFetchingDocs } = useQuery({
    queryKey: ['collection-docs', inspectingCollection, inspectLimit],
    queryFn: () => inspectingCollection ? api.getCollectionDocs(inspectingCollection, inspectLimit) : null,
    enabled: !!inspectingCollection,
  });

  const { data: systemHealth, isFetching: isFetchingHealth, isError: healthError, error: healthErrorData } = useQuery({
    queryKey: ['system-health'],
    queryFn: () => api.getSystemHealth(),
    refetchInterval: 10000,
    enabled: activeTab === 'services',
  });

  const { data: updatesData } = useQuery({
    queryKey: ['service-updates'],
    queryFn: () => api.checkAllUpdates(),
    refetchInterval: 60000,
    refetchOnWindowFocus: true,
    enabled: activeTab === 'services',
  });

  const { data: pullStatusData } = useQuery<PullStatus>({
    queryKey: ['pull-status', activePullService],
    queryFn: () => (activePullService ? api.getPullStatus(activePullService) : Promise.resolve({ status: 'idle' } as PullStatus)),
    enabled: !!activePullService,
    refetchInterval: 2000,
    refetchIntervalInBackground: true,
    staleTime: 0,
  });

  useEffect(() => {
    if (pullStatusData && activePullService) {
      if (pullStatusData.status === 'completed' || pullStatusData.status === 'failed') {
        const wasActive = activePullService;
        // eslint-disable-next-line react-hooks/set-state-in-effect -- clearing active pull is required to stop polling
        setActivePullService(null);
        queryClient.invalidateQueries({ queryKey: ['service-updates'] });
        queryClient.invalidateQueries({ queryKey: ['system-health'] });
        if (pullStatusData.status === 'completed') {
          if (pullStatusData.updated) {
            setDownloadedUpdates((prev) => ({ ...prev, [wasActive]: true }));
            toast.success(`${wasActive}: new image downloaded. Click Apply Update to restart.`);
          } else {
            toast.success(`${wasActive}: Image is up to date.`);
          }
        } else {
          toast.error(`${wasActive}: Pull failed: ${pullStatusData.error || pullStatusData.progress}`);
        }
      }
    }
  }, [pullStatusData, activePullService, queryClient]);

  const pullImageMutation = useMutation({
    mutationFn: (serviceName: string) => api.pullServiceImage(serviceName),
    onSuccess: (data, variables) => {
      queryClient.invalidateQueries({ queryKey: ['system-health'] });
      queryClient.invalidateQueries({ queryKey: ['service-updates'] });
      if (data.status === 'pulling') {
        setActivePullService(variables);
        toast.success('Pull started in background');
      } else {
        toast.success(data.message || 'Image pull completed');
      }
    },
    onError: (error: unknown) => toast.error(errorText(error, 'Image pull failed')),
  });

  const pullAndRestartMutation = useMutation({
    mutationFn: (serviceName: string) => api.pullAndRestart(serviceName),
    onMutate: (serviceName) => {
      setUpdatingService(serviceName);
    },
    onSuccess: (data, serviceName) => {
      setDownloadedUpdates((prev) => {
        if (!prev[serviceName]) return prev;
        const next = { ...prev };
        delete next[serviceName];
        return next;
      });
      scheduleHealthRefresh();
      toast.success(data.message);
    },
    onError: (error: unknown) => toast.error(errorText(error, 'Pull and restart failed')),
    onSettled: () => {
      setUpdatingService(null);
    },
  });

  const restartServiceMutation = useMutation({
    mutationFn: (serviceName: string) => api.restartService(serviceName),
    onMutate: (serviceName) => {
      setRestartingService(serviceName);
    },
    onSuccess: (data, serviceName) => {
      setDownloadedUpdates((prev) => {
        if (!prev[serviceName]) return prev;
        const next = { ...prev };
        delete next[serviceName];
        return next;
      });
      scheduleHealthRefresh();
      toast.success(data?.message || 'Service restart initiated');
    },
    onError: (error: unknown) => toast.error(errorText(error, 'Restart failed')),
    onSettled: () => {
      setRestartingService(null);
    },
  });

  const saveUserMutation = useMutation({
    mutationFn: async (form: UserFormState) => {
      // Only what was typed: a blank field keeps what is saved, and removing a
      // login is asked for by name (see lib/credentialForm).
      const clear = INTEGRATIONS.filter((i) => clearIntegrations.includes(i.id)).flatMap((i) => i.fields.map((f) => f.key));
      const accountScope = form.account_scope === 'external' ? 'external' : 'family';
      const payload: Record<string, unknown> = {
        username: form.username.trim().toLowerCase(),
        full_name: form.full_name,
        is_admin: accountScope === 'external' ? false : form.is_admin,
        account_scope: accountScope,
        allowed_apps: accountScope === 'external' ? form.allowed_apps : [],
        password: form.password || undefined,
      };
      // External accounts must not carry household credentials; skip them entirely.
      if (accountScope !== 'external') {
        Object.assign(payload, credentialPayload(form as unknown as Record<string, unknown>, CREDENTIAL_KEYS, editingUser ? clear : [], {
          saved: new Set(editingUser?.saved_credentials ?? []),
          prefilled,
        }));
      } else if (editingUser) {
        // When converting to external, clear any saved household credentials.
        const saved = new Set(editingUser.saved_credentials ?? []);
        const toClear = CREDENTIAL_KEYS.filter((k) => saved.has(k));
        if (toClear.length) payload.clear_fields = toClear;
      }

      if (editingUser) {
        return api.updateUser(editingUser.username, payload as unknown as Partial<UserProfile>);
      }
      return api.createUser(payload as unknown as Partial<UserProfile> & { username: string });
    },
    onSuccess: () => {
      setClearIntegrations([]);
      queryClient.invalidateQueries({ queryKey: ['users'] });
      setEditingUser(null);
      setUserForm(emptyUserForm);
      setIsUserModalOpen(false);
      toast.success('User saved');
    },
    // The server's own words: a refused abuse.ch key says why it was not saved.
    onError: (error: unknown) => toast.error(errorText(error, 'Failed to save user')),
  });

  const deleteUserMutation = useMutation({
    mutationFn: (username: string) => api.deleteUser(username),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['users'] });
      toast.success('User deleted');
    },
    onError: (error: Error) => toast.error(error.message || 'Failed to delete user'),
  });

  const importUserMutation = useMutation<
    DiscoveredUser & { temporaryPassword?: string },
    Error,
    DiscoveredUser
  >({
    mutationFn: async (user: DiscoveredUser) => {
      // Importing used to create the account with no password, so it could not
      // sign in and said nothing about why. Mint a temporary one and show it:
      // the person can change it in Settings.
      const temporary = `jarvis-${Math.random().toString(36).slice(2, 10)}`;
      const email = user.email?.trim();
      const isMailcow = user.source.toLowerCase().includes('mailcow');
      const mailbox = (user.mailcow_address || user.mail_address || '').trim();
      await api.createUser({
        username: user.username,
        full_name: user.display_name || user.username,
        password: temporary,
        is_admin: false,
        // Keep the discovered address as the account's canonical email so
        // Mailcow's OIDC email claim matches the mailbox out of the box.
        ...(email ? { email } : {}),
        // A Mailcow mailbox's full address is the mail login, and discovery
        // already matched it to the right person.
        ...(isMailcow ? { mail_user: mailbox || user.username } : {}),
        ...(isMailcow && mailbox ? { mailcow_address: mailbox } : {}),
      });
      return { ...user, temporaryPassword: temporary };
    },
    onSuccess: async (user: DiscoveredUser & { temporaryPassword?: string }) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['users'] }),
        queryClient.invalidateQueries({ queryKey: ['discovered-users'] }),
      ]);
      toast.success(
        user.temporaryPassword
          ? `Imported ${user.username}. Temporary password: ${user.temporaryPassword}`
          : 'Discovered user imported',
        { duration: 15000 },
      );

      // Nextcloud is the one service that needs no password from anyone: the
      // admin mints an app password for the new account. Failures are said out
      // loud rather than leaving the user silently half-onboarded.
      if (user.source.toLowerCase().includes('nextcloud')) {
        try {
          const res = await api.setUpServiceToken(user.username, 'nextcloud');
          if (res.success) toast.success(res.message || 'Nextcloud access set up');
          else toast.error(res.detail || 'Nextcloud access could not be set up automatically');
        } catch (error) {
          toast.error(error instanceof Error ? error.message : 'Nextcloud access could not be set up automatically');
        }
      }
    },
    onError: (error: Error) => toast.error(error.message || 'Failed to import user'),
  });

  const syncDiscoveryMutation = useMutation({
    mutationFn: () => api.syncDiscovery(),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ['devices'] });
      toast.success(`Discovery synced ${data.entities_count} entities`);
    },
    onError: (error: Error) => toast.error(error.message || 'Discovery sync failed'),
  });

  const assignDeviceMutation = useMutation({
    mutationFn: (payload: { username: string; device_id: string }) => api.updateDeviceAssignment(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['devices'] });
      setDeviceId('');
      toast.success('Device shared');
    },
    onError: (error: Error) => toast.error(error.message || 'Device assignment failed'),
  });

  const removeDeviceMutation = useMutation({
    mutationFn: (target: { device_id: string; username: string }) => api.deleteDeviceAssignment(target.device_id, target.username),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['devices'] });
      toast.success('Device assignment removed');
    },
    onError: (error: Error) => toast.error(error.message || 'Failed to remove assignment'),
  });

  const saveSettingMutation = useMutation({
    mutationFn: ({ key, value }: { key: string; value: string }) => api.updateSetting(key, value),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['settings'] });
      toast.success('Setting saved');
    },
    onError: (error: Error) => toast.error(error.message || 'Failed to save setting'),
  });
  
  const setPasswordMutation = useMutation({
    mutationFn: ({ username, password }: { username: string; password: string }) => api.adminSetPassword(username, password),
    onSuccess: () => {
      setPasswordModalUser(null);
      setNewPassword('');
      toast.success('Password updated successfully');
    },
    onError: (error: Error) => toast.error(error.message || 'Failed to update password'),
  });

  const importNcMutation = useMutation({
    mutationFn: () => api.importNextcloudUsers(),
    onSuccess: (data: { message?: string }) => {
      queryClient.invalidateQueries({ queryKey: ['users'] });
      toast.success(data.message || 'Users imported from Nextcloud');
    },
    onError: (error: Error) => toast.error(error.message || 'Nextcloud import failed'),
  });

  interface GroupItem { name: string; member_entity_ids?: string[]; steps?: unknown[] }
  interface IntercomSessionItem { session_id: string; caller_user_id: string; target_user_id?: string; target_room?: string; session_type: string; status: string }

  const { data: mediaGroups = [] } = useQuery<GroupItem[]>({
    queryKey: ['media-groups'],
    queryFn: () => api.getMediaGroups(),
    enabled: activeTab === 'groups' && anyHub,
  });

  // Light clusters became the hub's light groups (Devices > Light groups); the pattern target lists them.
  const { data: lightGroups } = useQuery({
    queryKey: LIGHT_GROUPS_KEY,
    queryFn: getLightGroups,
    enabled: activeTab === 'groups' && homehub,
    retry: false,
  });
  const lightGroupNames = (lightGroups?.groups ?? []).map((g) => g.name);

  const { data: lightPatterns = [] } = useQuery<GroupItem[]>({
    queryKey: ['light-patterns'],
    queryFn: () => api.getLightPatterns(),
    enabled: activeTab === 'groups' && anyHub,
  });

  const createMediaGroupMutation = useMutation({
    mutationFn: (data: { name: string; member_entity_ids: string[] }) => api.createMediaGroup(data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['media-groups'] });
      setNewGroupName('');
      setNewGroupMembers('');
      toast.success('Media group created');
    },
    onError: (error: Error) => toast.error(error.message || 'Failed to create media group'),
  });

  const deleteMediaGroupMutation = useMutation({
    mutationFn: (name: string) => api.deleteMediaGroup(name),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['media-groups'] });
      toast.success('Media group deleted');
    },
    onError: (error: Error) => toast.error(error.message || 'Failed to delete media group'),
  });

  interface PatternStep { brightness?: number; color_temp?: number; rgb_color?: number[]; transition?: number; delay?: number }
  const createLightPatternMutation = useMutation({
    mutationFn: (data: { name: string; steps: PatternStep[] }) => api.createLightPattern(data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['light-patterns'] });
      setNewPatternName('');
      setNewPatternSteps('');
      toast.success('Light pattern created');
    },
    onError: (error: Error) => toast.error(error.message || 'Failed to create light pattern'),
  });

  const deleteLightPatternMutation = useMutation({
    mutationFn: (name: string) => api.deleteLightPattern(name),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['light-patterns'] });
      toast.success('Light pattern deleted');
    },
    onError: (error: Error) => toast.error(error.message || 'Failed to delete light pattern'),
  });

  const executePatternMutation = useMutation({
    mutationFn: (data: { pattern_name: string; target_cluster?: string }) => api.executeLightPattern(data),
    onSuccess: () => {
      toast.success('Pattern execution started');
    },
    onError: (error: Error) => toast.error(error.message || 'Failed to execute pattern'),
  });

  const { data: intercomSessions = [] } = useQuery<IntercomSessionItem[]>({
    queryKey: ['intercom-sessions'],
    queryFn: () => api.getIntercomSessions(),
    enabled: activeTab === 'intercom',
  });

  interface IntercomConfig { default_tts_engine?: string; default_voice?: string; default_volume?: number; enable_espresense_routing?: boolean }
  const { data: intercomConfig } = useQuery<IntercomConfig>({
    queryKey: ['intercom-config'],
    queryFn: () => api.getIntercomConfig(),
    enabled: activeTab === 'intercom',
  });

  const startIntercomMutation = useMutation({
    mutationFn: (data: { target_user_id?: string; target_room?: string; target_entity_ids?: string[]; session_type?: string }) =>
      api.startIntercomSession(data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['intercom-sessions'] });
      toast.success('Intercom session started');
    },
    onError: (error: Error) => toast.error(error.message || 'Failed to start intercom'),
  });

  const endIntercomMutation = useMutation({
    mutationFn: (session_id: string) => api.endIntercomSession(session_id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['intercom-sessions'] });
      toast.success('Intercom session ended');
    },
    onError: (error: Error) => toast.error(error.message || 'Failed to end intercom'),
  });

  const broadcastMutation = useMutation({
    mutationFn: (data: { message: string; target_entity_ids: string[] }) => api.intercomBroadcast(data),
    onSuccess: () => {
      setBroadcastMessage('');
      setBroadcastTargets('');
      toast.success('Broadcast sent');
    },
    onError: (error: Error) => toast.error(error.message || 'Failed to send broadcast'),
  });

  const announceMutation = useMutation({
    mutationFn: (data: { message: string; target_devices: string[] }) => api.intercomAnnounce(data),
    onSuccess: () => {
      setAnnounceMessage('');
      setAnnounceTargets('');
      toast.success('Announcement sent');
    },
    onError: (error: Error) => toast.error(error.message || 'Failed to send announcement'),
  });

  const filteredDiscoveredUsers = useMemo(() => {
    return discoveredUsers.filter((user) => {
      const haystack = `${user.username} ${user.display_name ?? ''} ${user.source}`.toLowerCase();
      return haystack.includes(discoveryFilter.toLowerCase());
    });
  }, [discoveredUsers, discoveryFilter]);

  const openCreateUser = () => {
    setEditingUser(null);
    setClearIntegrations([]);
    const start = prefill(emptyUserForm, serviceDefaults.urls);
    setUserForm(start.values);
    setPrefilled(start.prefilled);
    setIsUserModalOpen(true);
  };

  const openEditUser = (user: UserProfile) => {
    setClearIntegrations([]);
    setEditingUser(user);
    // Blank addresses start from the household's; the Nextcloud username from theirs.
    const start = prefill(toUserForm(user), serviceDefaults.urls, user.username);
    setUserForm(start.values);
    setPrefilled(start.prefilled);
    setIsUserModalOpen(true);
  };

  return (
    <div className="space-y-6 break-words pb-12" data-testid="admin-page">
      <header className="flex flex-col gap-4 xl:flex-row xl:items-center xl:justify-between">
        <div>
          <h2 className="text-3xl sm:text-4xl font-black tracking-tighter text-white uppercase">System Matrix</h2>
          <p className="mt-2 text-slate-400">Admin-only controls for users, Raven, settings, and database.</p>
        </div>
        <div className="flex flex-wrap gap-3">
          {/* Discovery reads the home hub's devices: nothing to sync without one. */}
          {anyHub && (
          <button
            onClick={() => syncDiscoveryMutation.mutate()}
            disabled={syncDiscoveryMutation.isPending}
            className="glass-button min-h-11 px-4 text-xs font-black uppercase tracking-widest"
          >
            <RefreshCcw size={14} className={syncDiscoveryMutation.isPending ? 'animate-spin' : ''} />
            Sync Device Discovery
          </button>
          )}
          <button
            onClick={openCreateUser}
            className="glass-button min-h-11 px-4 bg-indigo-600/30 border-indigo-500/30 text-xs font-black uppercase tracking-widest text-indigo-300"
          >
            <UserPlus size={14} />
            Create User
          </button>
        </div>
      </header>

      {/* Tab Navigation. Wraps rather than scrolling sideways: twelve tabs on
          one line meant the last few were off-screen with no sign they were
          there. On a phone sixteen tabs filled the whole screen before the
          section itself, so there it is one choice box. */}
      <label className="block sm:hidden">
        <span className="mb-1 block text-xs font-semibold text-slate-400">Section</span>
        <select
          value={activeTab}
          onChange={(e) => {
            const chosen = tabs.find((tab) => tab.id === e.target.value);
            if (chosen) navigate(chosen.path);
          }}
          className="glass-input min-h-12 w-full text-base font-semibold"
          data-testid="admin-section-select"
        >
          {tabs.filter((tab) => anyHub || !HUB_TABS.has(tab.id)).map((tab) => (
            <option key={tab.id} value={tab.id}>{tab.label}</option>
          ))}
        </select>
      </label>
      <div className="hidden flex-wrap gap-2 border-b border-white/10 pb-2 sm:flex" role="tablist" aria-label="Admin sections">
        {tabs.filter((tab) => anyHub || !HUB_TABS.has(tab.id)).map((tab) => {
          const Icon = tab.icon;
          return (
            <button
              key={tab.id}
              ref={activeTab === tab.id ? activeTabRef : undefined}
              onClick={() => navigate(tab.path)}
              role="tab"
              aria-selected={activeTab === tab.id}
              className={`flex min-h-11 items-center gap-2 px-4 rounded-lg text-xs font-black uppercase tracking-widest transition whitespace-nowrap ${
                activeTab === tab.id
                  ? 'bg-purple-600/30 text-white border border-purple-500/30'
                  : 'text-slate-400 hover:text-white hover:bg-white/5'
              }`}
            >
              <Icon size={14} />
              {tab.label}
            </button>
          );
        })}
      </div>

      {/* Tab Content */}
      {activeTab === 'users' && (
        <div className="space-y-8">
          <div className="grid grid-cols-1 gap-6 xl:gap-8 xl:grid-cols-[minmax(0,1.2fr)_minmax(0,0.8fr)]">
            <section className="glass-panel p-4 sm:p-6 min-w-0 overflow-hidden">
              <div className="mb-6 flex items-center justify-between">
                <div>
                  <h3 className="flex items-center gap-3 text-xl font-bold text-white">
                    <Shield size={20} className="text-indigo-400" />
                    User Management
                  </h3>
                  <p className="mt-1 text-sm text-slate-400">Create, edit, and remove real identities used by the backend.</p>
                </div>
                <HelpTooltip docName="api_reference.md" sectionTitle="## Authentication" label="Users" />
              </div>

              <div className="space-y-3">
                {usersError && (
                  <div className="glass-card border border-amber-500/20 bg-amber-500/10 p-4">
                    <p className="text-sm text-amber-200">
                      {errorText(usersErrorObj, 'Could not read the accounts.')}
                    </p>
                    <button
                      type="button"
                      onClick={() => void refetchUsers()}
                      className="mt-2 text-xs font-semibold text-amber-300 underline hover:text-amber-200"
                    >
                      Try again
                    </button>
                  </div>
                )}
                {!usersError && !usersLoading && users.length === 0 && (
                  <p className="glass-card p-4 text-sm text-slate-400">There are no accounts yet.</p>
                )}
                {users.map((user) => (
                  <div key={user.username} className="glass-card flex flex-col sm:flex-row sm:items-center sm:justify-between p-4 gap-3 sm:gap-4 overflow-hidden">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                        <p className="min-w-0 break-words font-semibold text-white">{user.full_name || user.username}</p>
                        <span className={`rounded-full px-2 py-0.5 text-xs font-black uppercase tracking-widest ${
                          user.is_admin ? 'bg-indigo-500/10 text-indigo-300' : 'bg-white/5 text-slate-400'
                        }`}>
                          {user.is_admin ? 'Admin' : roleNames(user) || 'User'}
                        </span>
                        {user.account_scope === 'external' && (
                          <span
                            className="rounded-full bg-cyan-500/10 px-2 py-0.5 text-xs font-black uppercase tracking-widest text-cyan-300"
                            title={`External account${Array.isArray(user.allowed_apps) && user.allowed_apps.length ? `: ${user.allowed_apps.join(', ')}` : ' (no apps allowed)'}`}
                          >
                            External
                          </span>
                        )}
                        {user.has_password === false && !user.is_household && (
                          // An account with no password is listed and appears all
                          // over the family pages, but nobody can sign in with it.
                          // Saying so beats a mystery "invalid username or password".
                          <span
                            className="rounded-full bg-amber-500/10 px-2 py-0.5 text-xs font-black uppercase tracking-widest text-amber-300"
                            title="This account has no password yet, so nobody can sign in with it. Use Set password."
                          >
                            No password
                          </span>
                        )}
                        {user.has_default_password === true && (
                          // The seeded administrator password is the one
                          // credential a stranger can guess, and a login page is
                          // reachable from anywhere. The log line says so; this
                          // is where somebody will actually see it.
                          <span
                            className="rounded-full bg-red-500/10 px-2 py-0.5 text-xs font-black uppercase tracking-widest text-red-300"
                            title="This account still uses the seeded administrator password. Change it now with Set password."
                          >
                            Seeded password
                          </span>
                        )}
                        {user.is_test_account === true && <TestAccountBadge />}
                        {user.is_household === true && <HouseholdBadge />}
                      </div>
                      <p className="mt-1 break-words text-xs text-slate-400">@{user.username}</p>
                      <p className="mt-2 text-xs text-slate-500 [overflow-wrap:anywhere]">
                        HA: {user.ha_url || 'Not configured'} | Nextcloud: {user.nextcloud_url || 'Not configured'}
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2 shrink-0">
                      <button
                        onClick={() => openEditUser(user)}
                        className="rounded-xl p-2 min-h-11 min-w-11 pointer-coarse:min-h-11 flex items-center justify-center text-slate-400 transition hover:bg-white/5 hover:text-white"
                        aria-label={`Edit ${user.username}`}
                      >
                        <Edit3 size={16} />
                      </button>
                      {!user.is_household && (
                        <button
                          onClick={() => setPasswordModalUser(user.username)}
                          className="rounded-xl p-2 min-h-11 min-w-11 pointer-coarse:min-h-11 flex items-center justify-center text-slate-400 transition hover:bg-indigo-500/10 hover:text-indigo-300"
                          aria-label={`Change password for ${user.username}`}
                        >
                          <KeyRound size={16} />
                        </button>
                      )}
                      <button
                        onClick={() => setExportUser({ username: user.username, name: user.full_name || user.username })}
                        className="rounded-xl p-2 min-h-11 min-w-11 pointer-coarse:min-h-11 flex items-center justify-center text-slate-400 transition hover:bg-purple-500/10 hover:text-purple-300"
                        aria-label={`Export ${user.username}'s data`}
                        title="Export this person's data (encrypted)"
                        data-testid={`admin-export-${user.username}`}
                      >
                        <Archive size={16} />
                      </button>
                      {!user.is_household && (
                        <button
                          onClick={() => setSharesUser(user.username)}
                          className="rounded-xl p-2 min-h-11 min-w-11 pointer-coarse:min-h-11 flex items-center justify-center text-slate-400 transition hover:bg-purple-500/10 hover:text-purple-300"
                          aria-label={`Shared service access for ${user.username}`}
                        >
                          <Users size={16} />
                        </button>
                      )}
                      {!user.is_household && <UserSignInResetButton username={user.username} name={user.full_name || user.username} />}
                      {!user.is_system_default && !user.is_household && (
                        <button
                          onClick={async () => {
                            if (await confirmDialog({
                              title: 'Delete this account?',
                              body: `Delete ${user.full_name || user.username}? Their account and saved logins are removed.`,
                              confirmLabel: 'Delete',
                              danger: true,
                            })) {
                              deleteUserMutation.mutate(user.username);
                            }
                          }}
                          className="rounded-xl p-2 min-h-11 min-w-11 pointer-coarse:min-h-11 flex items-center justify-center text-slate-400 transition hover:bg-red-500/10 hover:text-red-300"
                          aria-label={`Delete ${user.username}`}
                        >
                          <Trash2 size={16} />
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </section>

            <section className="glass-panel p-4 sm:p-6 min-w-0 overflow-hidden">
              <div className="mb-6 flex items-center justify-between">
                <div>
                  <h3 className="flex items-center gap-3 text-xl font-bold text-white">
                    <Search size={20} className="text-emerald-400" />
                    Discovery Import
                  </h3>
                  <p className="mt-1 text-sm text-slate-400">Live Home Assistant and Nextcloud discovery results.</p>
                </div>
                <div className="flex gap-2">
                  <button 
                    onClick={() => importNcMutation.mutate()}
                    disabled={importNcMutation.isPending}
                    className="rounded-xl p-2 min-h-11 min-w-11 pointer-coarse:min-h-11 flex items-center justify-center text-slate-400 transition hover:bg-white/5 hover:text-white"
                    title="Sync users from Nextcloud OCS"
                    aria-label="Import users from Nextcloud"
                  >
                    <Cloud size={16} className={importNcMutation.isPending ? 'animate-pulse' : ''} />
                  </button>
                  <button
                    onClick={() => refetchDiscoveredUsers()}
                    className="rounded-xl p-2 min-h-11 min-w-11 pointer-coarse:min-h-11 flex items-center justify-center text-slate-400 transition hover:bg-white/5 hover:text-white"
                    aria-label="Refresh discovered users"
                  >
                    <RefreshCcw size={16} className={isDiscovering ? 'animate-spin' : ''} />
                  </button>
                </div>
              </div>

              <input
                type="text"
                value={discoveryFilter}
                onChange={(event) => setDiscoveryFilter(event.target.value)}
                aria-label="Filter discovered users"
                placeholder="Filter discovered users"
                className="glass-input text-base mb-4 w-full"
              />

              {discoveryWarnings.length > 0 && (
                <div className="mb-4 rounded-xl border border-amber-500/20 bg-amber-500/10 px-4 py-3">
                  <p className="text-sm font-semibold text-amber-300">Discovery Warnings</p>
                  <ul className="mt-1 space-y-1">
                    {discoveryWarnings.map((w, i) => (
                      <li key={i} className="text-xs text-amber-200/80">- {w}</li>
                    ))}
                  </ul>
                </div>
              )}

              {discoveryErrors.length > 0 && (
                <div className="mb-4 rounded-xl border border-red-500/20 bg-red-500/10 px-4 py-3">
                  <p className="text-sm font-semibold text-red-300">Discovery Errors</p>
                  <ul className="mt-1 space-y-1">
                    {discoveryErrors.map((e, i) => (
                      <li key={i} className="text-xs text-red-200/80">- {e}</li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="space-y-3">
                {filteredDiscoveredUsers.map((user) => (
                  <div key={`${user.source}-${user.username}`} className="glass-card flex flex-col sm:flex-row sm:items-center sm:justify-between p-4 gap-3">
                    <div className="min-w-0 flex-1">
                      <p className="font-semibold text-white min-w-0 break-words [overflow-wrap:anywhere]">{user.display_name || user.username}</p>
                      <p className="text-xs text-slate-400 min-w-0 break-words [overflow-wrap:anywhere]">@{user.username}</p>
                      {user.email && <p className="text-xs text-slate-500 min-w-0 break-words [overflow-wrap:anywhere]">{user.email}</p>}
                      <p className="mt-1 text-xs uppercase tracking-widest text-slate-500">{user.source}</p>
                      <ServiceAccessSetup
                        username={user.username}
                        services={user.source.split(' + ')}
                      />
                    </div>
                    <button
                      onClick={() => importUserMutation.mutate(user)}
                      disabled={importUserMutation.isPending}
                      className="glass-button min-h-11 px-3 text-xs font-black uppercase tracking-widest shrink-0 disabled:opacity-50"
                    >
                      Import
                    </button>
                  </div>
                ))}
                {!filteredDiscoveredUsers.length && (
                  <p className="rounded-2xl border border-white/5 bg-white/5 px-4 py-6 text-center text-sm text-slate-500">
                    No undiscovered users matched the current filter.
                  </p>
                )}
              </div>
            </section>
          </div>

          <SignInResetPanel />

          <RolesPanel users={users} />

          <FamilyPanel />

          <section className="glass-panel p-4 sm:p-6 min-w-0 overflow-hidden" data-testid="admin-stars">
            <div className="mb-6 flex items-center justify-between gap-4 flex-wrap">
              <div>
                <h3 className="flex items-center gap-3 text-xl font-bold text-white">
                  <Sparkles size={20} className="text-amber-300" />
                  Bonus Stars
                </h3>
                <p className="mt-1 text-sm text-slate-400">
                  Stars are recorded in the ledger first, then mirrored to that
                  person&rsquo;s Skylight account, so a Skylight outage cannot lose
                  the award, and a failed mirror is reported rather than hidden.
                </p>
              </div>
              <select
                value={starUser}
                onChange={(event) => setStarUser(event.target.value)}
                aria-label="Star recipient"
                className="glass-input text-base px-3 py-2 min-h-11 pointer-coarse:min-h-11"
              >
                <option value="">Choose a person...</option>
                {users.map((user) => (
                  <option key={user.username} value={user.username}>
                    {user.full_name || user.username} (@{user.username})
                  </option>
                ))}
              </select>
            </div>

            {starUser ? (
              <StarBalance userId={starUser} admin />
            ) : (
              <p className="rounded-2xl border border-white/5 bg-white/5 px-4 py-6 text-center text-sm text-slate-500">
                Pick who the stars are for. Nothing is granted until someone is chosen.
              </p>
            )}
          </section>

          <section className="glass-panel p-4 sm:p-6 min-w-0 overflow-hidden">
            <h3 className="flex items-center gap-3 text-xl font-bold text-white">Companion devices</h3>
            <p className="mt-1 mb-4 text-sm text-slate-400">Phones register themselves when their owner signs in; watches and assistants are linked to whoever adds them (a watch with the code on its screen).</p>
            <CompanionDevicesPanel scope="all" />
          </section>

          <HubDevicesPanel users={users} />

          <VoiceRecognitionPanel />

          {/* Whisper mode is HomeHub's own setting: shown only with HomeHub connected. */}
          {homehub && <WhisperModePanel />}

          {/* Device assignments, Entity Protection and Home alerts work on the home
              hub's devices: with no hub they say so instead of failing. */}
          {anyHub ? (
            <section className="glass-panel p-4 sm:p-6 min-w-0 overflow-hidden">
              <div className="mb-6 flex items-center justify-between">
                <div>
                  <h3 className="flex items-center gap-3 text-xl font-bold text-white">
                    <Cpu size={20} className="text-orange-300" />
                    Device Assignments
                  </h3>
                  <p className="mt-1 text-sm text-slate-400">Who can use each device. A device can be shared: add it once per person.</p>
                </div>
                <HelpTooltip docName="ENTITY_PROTECTION.md" sectionTitle="## The rule" label="Device Assignments" />
              </div>

              <div className="mb-4 grid gap-3 grid-cols-1 sm:grid-cols-2 lg:grid-cols-[minmax(0,1fr)_220px_auto]">
                <EntitySearchDropdown
                  value={deviceId}
                  onChange={setDeviceId}
                  placeholder="Find an entity"
                  testId="entity-search"
                />
                <select
                  value={deviceUsername}
                  aria-label="Device User"
                  onChange={(event) => setDeviceUsername(event.target.value)}
                  className="glass-input text-base bg-black/30"
                >
                  <option value="">Select user</option>
                  {users.map((user) => (
                    <option key={user.username} value={user.username}>
                      {user.username}
                    </option>
                  ))}
                </select>
                <button
                  onClick={() => {
                    if (!deviceId.trim() || !deviceUsername) {
                      toast.error('Choose a user and a device ID');
                      return;
                    }
                    assignDeviceMutation.mutate({ username: deviceUsername, device_id: deviceId.trim() });
                  }}
                  disabled={assignDeviceMutation.isPending}
                  className="glass-button px-4 py-3 text-xs font-black uppercase tracking-widest disabled:opacity-50"
                >
                  <Save size={14} />
                  Add person
                </button>
              </div>

              <div className="max-h-[28rem] space-y-3 overflow-y-auto pr-2">
                {devices.map((device) => (
                  <div key={device.id} className="glass-card flex flex-col sm:flex-row sm:items-center sm:justify-between p-4 gap-3">
                    <div className="min-w-0 flex-1">
                      <p className="font-mono text-sm text-white min-w-0 break-words [overflow-wrap:anywhere]">{device.device_id}</p>
                      <p className="mt-1 break-all text-xs text-slate-400">@{device.username}</p>
                    </div>
                    <button
                      onClick={async () => {
                        if (await confirmDialog({
                          title: 'Remove this device?',
                          body: `Remove @${device.username} from ${device.device_id}?`,
                          confirmLabel: 'Remove',
                          danger: true,
                        })) {
                          removeDeviceMutation.mutate({ device_id: device.device_id, username: device.username });
                        }
                      }}
                      className="rounded-xl p-2 min-h-11 min-w-11 pointer-coarse:min-h-11 flex items-center justify-center text-slate-400 transition hover:bg-red-500/10 hover:text-red-300"
                      aria-label={`Remove @${device.username} from ${device.device_id}`}
                    >
                      <Trash2 size={16} />
                    </button>
                  </div>
                ))}
              </div>
            </section>
          ) : <HubNotConnected title="Device assignments, protection and home alerts" />}

          {anyHub && <EntityProtectionPanel users={users} />}

          {anyHub && <HomeAlertsPanel users={users} />}

          <WeatherRemindersPanel users={users} />

          <WeatherIntegrationsPanel />

          {/* This phone's Bluetooth (car detection, Nearby & offline), for checking a real device: the Android app only. */}
          <BluetoothDiagnostics />
        </div>
      )}

      {!anyHub && HUB_TABS.has(activeTab) && (
        <HubNotConnected
          title={
            activeTab === 'groups' ? 'Device Groups'
            : activeTab === 'device-access' ? 'Device Access'
            : 'Telemetry'
          }
        />
      )}

      {activeTab === 'groups' && anyHub && (
        <div className="space-y-6">
          <div className="flex gap-2 border-b border-white/10 pb-2 overflow-x-auto">
            {(['media', 'lights', 'patterns'] as const).map((tab) => (
              <button
                key={tab}
                onClick={() => setGroupTab(tab)}
                className={`flex min-h-11 items-center gap-2 px-4 rounded-lg text-xs font-black uppercase tracking-widest transition whitespace-nowrap ${
                  groupTab === tab
                    ? 'bg-emerald-600/30 text-white border border-emerald-500/30'
                    : 'text-slate-400 hover:text-white hover:bg-white/5'
                }`}
              >
                {tab === 'media' ? <Cpu size={14} /> : tab === 'lights' ? <Lightbulb size={14} /> : <Play size={14} />}
                {tab === 'media' ? 'Media Groups' : tab === 'lights' ? 'Light Groups' : 'Light Patterns'}
              </button>
            ))}
          </div>

          {groupTab === 'media' && (
            <div className="space-y-6">
              <section className="glass-panel p-4 sm:p-6">
                <h3 className="mb-4 flex items-center gap-3 text-xl font-bold text-white">
                  <Plus size={20} className="text-emerald-400" />
                  Create Media Group
                </h3>
                <div className="grid gap-3 grid-cols-1 sm:grid-cols-[minmax(0,1fr)_minmax(0,2fr)_auto]">
                  <input
                    type="text"
                    value={newGroupName}
                    onChange={(e) => setNewGroupName(e.target.value)}
                    aria-label="Media group name"
                    placeholder="Group name"
                    className="glass-input text-base"
                  />
                  <EntityMultiSelect
                    values={newGroupMembers.split(',').map((s) => s.trim()).filter(Boolean)}
                    onChange={(vals) => setNewGroupMembers(vals.join(', '))}
                    placeholder="Find a player"
                    domainFilter="media_player"
                  />
                  <button
                    onClick={() => {
                      if (!newGroupName.trim() || !newGroupMembers.trim()) {
                        toast.error('Enter a name and member entity IDs');
                        return;
                      }
                      createMediaGroupMutation.mutate({
                        name: newGroupName.trim(),
                        member_entity_ids: newGroupMembers.split(',').map((s) => s.trim()).filter(Boolean),
                      });
                    }}
                    disabled={createMediaGroupMutation.isPending}
                    className="glass-button px-4 py-3 text-xs font-black uppercase tracking-widest"
                  >
                    <Save size={14} />
                    Create
                  </button>
                </div>
              </section>

              <section className="glass-panel p-4 sm:p-6">
                <h3 className="mb-4 flex items-center gap-3 text-xl font-bold text-white">
                  <Cpu size={20} className="text-orange-300" />
                  Media Groups
                </h3>
                <div className="space-y-3">
                  {mediaGroups.map((group) => (
                    <div key={group.name} className="glass-card flex flex-col sm:flex-row sm:items-center sm:justify-between p-4 gap-3">
                      <div className="min-w-0 flex-1">
                        <p className="break-words font-semibold text-white">{group.name}</p>
                        <p className="mt-1 text-xs text-slate-400 min-w-0 break-words [overflow-wrap:anywhere]">
                          {group.member_entity_ids?.join(', ') || 'No members'}
                        </p>
                      </div>
                      <button
                        onClick={async () => {
                          if (await confirmDialog({
                            title: 'Delete this media group?',
                            body: `Delete ${group.name}? Its members are forgotten.`,
                            confirmLabel: 'Delete',
                            danger: true,
                          })) {
                            deleteMediaGroupMutation.mutate(group.name);
                          }
                        }}
                        className="rounded-xl p-2 min-h-11 min-w-11 pointer-coarse:min-h-11 flex items-center justify-center text-slate-400 transition hover:bg-red-500/10 hover:text-red-300"
                        aria-label={`Delete ${group.name}`}
                      >
                        <Trash2 size={16} />
                      </button>
                    </div>
                  ))}
                  {!mediaGroups.length && (
                    <p className="rounded-2xl border border-white/5 bg-white/5 px-4 py-6 text-center text-sm text-slate-500">
                      No media groups configured.
                    </p>
                  )}
                </div>
              </section>
            </div>
          )}

          {groupTab === 'lights' && (
            <div className="space-y-4">
              {homehub ? <LightGroupsPanel /> : (
                <p className="glass-panel p-4 text-sm text-slate-400">
                  Light groups live in HomeHub. Connect HomeHub to group lights.
                </p>
              )}
            </div>
          )}

          {groupTab === 'patterns' && (
            <div className="space-y-6">
              <section className="glass-panel p-4 sm:p-6">
                <h3 className="mb-4 flex items-center gap-3 text-xl font-bold text-white">
                  <Plus size={20} className="text-purple-400" />
                  Create Light Pattern
                </h3>
                <div className="space-y-3">
                  <input
                    type="text"
                    value={newPatternName}
                    onChange={(e) => setNewPatternName(e.target.value)}
                    aria-label="Light pattern name"
                    placeholder="Pattern name (e.g., Movie Night)"
                    className="glass-input text-base w-full"
                  />
                  <textarea
                    value={newPatternSteps}
                    onChange={(e) => setNewPatternSteps(e.target.value)}
                    aria-label="Light pattern steps (JSON)"
                    placeholder='JSON steps: [{"brightness": 255, "color_temp": 300, "transition": 5}, {"brightness": 50, "delay": 30}]'
                    className="glass-input text-base w-full min-h-[100px] font-mono"
                  />
                  <button
                    onClick={() => {
                      if (!newPatternName.trim() || !newPatternSteps.trim()) {
                        toast.error('Enter a name and pattern steps (JSON)');
                        return;
                      }
                      try {
                        const steps = JSON.parse(newPatternSteps);
                        if (!Array.isArray(steps)) {
                          toast.error('Steps must be a JSON array');
                          return;
                        }
                        createLightPatternMutation.mutate({
                          name: newPatternName.trim(),
                          steps,
                        });
                      } catch {
                        toast.error('Invalid JSON in steps');
                      }
                    }}
                    disabled={createLightPatternMutation.isPending}
                    className="glass-button px-4 py-3 text-xs font-black uppercase tracking-widest"
                  >
                    <Save size={14} />
                    Create Pattern
                  </button>
                </div>
              </section>

              <section className="glass-panel p-4 sm:p-6">
                <h3 className="mb-4 flex items-center gap-3 text-xl font-bold text-white">
                  <Play size={20} className="text-cyan-400" />
                  Execute Pattern
                </h3>
                <div className="grid gap-3 grid-cols-1 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto]">
                  <select
                    value={executePatternName}
                    onChange={(e) => setExecutePatternName(e.target.value)}
                    aria-label="Light pattern"
                    className="glass-input text-base bg-black/30"
                  >
                    <option value="">Select pattern</option>
                    {lightPatterns.map((p) => (
                      <option key={p.name} value={p.name}>{p.name}</option>
                    ))}
                  </select>
                  <select
                    value={executeTargetCluster}
                    onChange={(e) => setExecuteTargetCluster(e.target.value)}
                    aria-label="Target light group"
                    className="glass-input text-base bg-black/30"
                  >
                    <option value="">Light group (optional)</option>
                    {lightGroupNames.map((name) => (
                      <option key={name} value={name}>{name}</option>
                    ))}
                  </select>
                  <button
                    onClick={() => {
                      if (!executePatternName) {
                        toast.error('Select a pattern to execute');
                        return;
                      }
                      executePatternMutation.mutate({
                        pattern_name: executePatternName,
                        target_cluster: executeTargetCluster || undefined,
                      });
                    }}
                    disabled={executePatternMutation.isPending}
                    className="glass-button px-4 py-3 bg-cyan-600/30 border-cyan-500/30 text-xs font-black uppercase tracking-widest text-cyan-300"
                  >
                    <Play size={14} />
                    Execute
                  </button>
                </div>
              </section>

              <section className="glass-panel p-4 sm:p-6">
                <h3 className="mb-4 flex items-center gap-3 text-xl font-bold text-white">
                  <Lightbulb size={20} className="text-purple-300" />
                  Light Patterns
                </h3>
                <div className="space-y-3">
                  {lightPatterns.map((pattern) => (
                    <div key={pattern.name} className="glass-card flex flex-col sm:flex-row sm:items-center sm:justify-between p-4 gap-3">
                      <div className="min-w-0 flex-1">
                        <p className="font-semibold text-white">{pattern.name}</p>
                        <p className="mt-1 text-xs text-slate-400">
                          {pattern.steps?.length || 0} step(s)
                        </p>
                      </div>
                      <button
                        onClick={async () => {
                          if (await confirmDialog({
                            title: 'Delete this light pattern?',
                            body: `Delete ${pattern.name}? Its steps are gone.`,
                            confirmLabel: 'Delete',
                            danger: true,
                          })) {
                            deleteLightPatternMutation.mutate(pattern.name);
                          }
                        }}
                        className="rounded-xl p-2 min-h-11 min-w-11 pointer-coarse:min-h-11 flex items-center justify-center text-slate-400 transition hover:bg-red-500/10 hover:text-red-300"
                        aria-label={`Delete ${pattern.name}`}
                      >
                        <Trash2 size={16} />
                      </button>
                    </div>
                  ))}
                  {!lightPatterns.length && (
                    <p className="rounded-2xl border border-white/5 bg-white/5 px-4 py-6 text-center text-sm text-slate-500">
                      No light patterns configured. System defaults will be seeded on first use.
                    </p>
                  )}
                </div>
              </section>
            </div>
          )}
        </div>
      )}

      {activeTab === 'telemetry' && anyHub && <TelemetryAdminPanel />}
      {activeTab === 'storage' && <SystemStoragePanel />}
      {activeTab === 'network' && <NetworkPanel />}

      {activeTab === 'intercom' && (
        <div className="space-y-6">
          <div className="flex gap-2 border-b border-white/10 pb-2 overflow-x-auto">
            {(['sessions', 'broadcast', 'announce', 'config'] as const).filter((tab) => anyHub || !HUB_INTERCOM_TABS.has(tab)).map((tab) => (
              <button
                key={tab}
                onClick={() => setIntercomTab(tab)}
                className={`flex min-h-11 items-center gap-2 px-4 rounded-lg text-xs font-black uppercase tracking-widest transition whitespace-nowrap ${
                  intercomTab === tab
                    ? 'bg-violet-600/30 text-white border border-violet-500/30'
                    : 'text-slate-400 hover:text-white hover:bg-white/5'
                }`}
              >
                {tab === 'sessions' ? <Phone size={14} /> : tab === 'broadcast' ? <Radio size={14} /> : tab === 'announce' ? <Megaphone size={14} /> : <Settings2 size={14} />}
                {tab === 'sessions' ? 'Sessions' : tab === 'broadcast' ? 'Broadcast' : tab === 'announce' ? 'Announce' : 'Config'}
              </button>
            ))}
          </div>

          {intercomTab === 'sessions' && (
            <div className="space-y-6">
              <section className="glass-panel p-4 sm:p-6">
                <h3 className="mb-4 flex items-center gap-3 text-xl font-bold text-white">
                  <Phone size={20} className="text-violet-400" />
                  Start Intercom Session
                </h3>
                <div className="mb-4 grid gap-3 grid-cols-1 sm:grid-cols-[minmax(0,1fr)_160px_auto]">
                  <input
                    type="text"
                    value={intercomSessionTarget}
                    onChange={(e) => setIntercomSessionTarget(e.target.value)}
                    aria-label="Intercom target"
                    placeholder="Person or room"
                    className="glass-input text-base"
                  />
                  <select
                    value={intercomSessionType}
                    onChange={(e) => setIntercomSessionType(e.target.value as 'twoway' | 'broadcast' | 'announcement')}
                    aria-label="Intercom session type"
                    className="glass-input text-base bg-black/30"
                  >
                    <option value="twoway">Two-Way</option>
                    <option value="broadcast">Broadcast</option>
                    <option value="announcement">Announcement</option>
                  </select>
                  <button
                    onClick={() => {
                      if (!intercomSessionTarget.trim()) {
                        toast.error('Enter a target user or room');
                        return;
                      }
                      startIntercomMutation.mutate({
                        target_user_id: intercomSessionType === 'twoway' ? intercomSessionTarget.trim() : undefined,
                        target_room: intercomSessionType !== 'twoway' ? intercomSessionTarget.trim() : undefined,
                        session_type: intercomSessionType,
                      });
                    }}
                    disabled={startIntercomMutation.isPending}
                    className="glass-button px-4 py-3 text-xs font-black uppercase tracking-widest"
                  >
                    <Phone size={14} />
                    Start
                  </button>
                </div>
              </section>

              <section className="glass-panel p-4 sm:p-6">
                <h3 className="mb-4 flex items-center gap-3 text-xl font-bold text-white">
                  <Phone size={20} className="text-violet-400" />
                  Active Intercom Sessions
                </h3>
                <div className="space-y-3">
                  {intercomSessions.filter((s: IntercomSessionItem) => s.status === 'active').map((session: IntercomSessionItem) => (
                    <div key={session.session_id} className="glass-card flex flex-col sm:flex-row sm:items-center sm:justify-between p-4 gap-3">
                      <div className="min-w-0 flex-1">
                        <p className="font-semibold text-white">Session: {session.session_id}</p>
                        <p className="mt-1 text-xs text-slate-400">
                          Caller: {session.caller_user_id} | Target: {session.target_user_id || session.target_room || 'All'} | Type: {session.session_type}
                        </p>
                      </div>
                      <button
                        onClick={() => endIntercomMutation.mutate(session.session_id)}
                        className="rounded-xl p-2 min-h-11 min-w-11 pointer-coarse:min-h-11 flex items-center justify-center text-slate-400 transition hover:bg-red-500/10 hover:text-red-300"
                        aria-label={`End session ${session.session_id}`}
                      >
                        <Trash2 size={16} />
                      </button>
                    </div>
                  ))}
                  {!intercomSessions.filter((s: IntercomSessionItem) => s.status === 'active').length && (
                    <p className="rounded-2xl border border-white/5 bg-white/5 px-4 py-6 text-center text-sm text-slate-500">
                      No active intercom sessions.
                    </p>
                  )}
                </div>
              </section>
            </div>
          )}

          {intercomTab === 'broadcast' && anyHub && (
            <section className="glass-panel p-4 sm:p-6">
              <h3 className="mb-4 flex items-center gap-3 text-xl font-bold text-white">
                <Radio size={20} className="text-amber-400" />
                Broadcast Message
              </h3>
              <div className="space-y-3">
                <textarea
                  value={broadcastMessage}
                  onChange={(e) => setBroadcastMessage(e.target.value)}
                  aria-label="Broadcast message"
                  placeholder="Message to broadcast..."
                  className="glass-input text-base w-full min-h-[80px]"
                />
                <EntityMultiSelect
                  values={broadcastTargets.split(',').map((s) => s.trim()).filter(Boolean)}
                  onChange={(vals) => setBroadcastTargets(vals.join(', '))}
                  placeholder="Search and add target entities..."
                />
                <button
                  onClick={() => {
                    if (!broadcastMessage.trim()) {
                      toast.error('Enter a message to broadcast');
                      return;
                    }
                    broadcastMutation.mutate({
                      message: broadcastMessage.trim(),
                      target_entity_ids: broadcastTargets.split(',').map((s) => s.trim()).filter(Boolean),
                    });
                  }}
                  disabled={broadcastMutation.isPending}
                  className="glass-button px-4 py-3 bg-amber-600/30 border-amber-500/30 text-xs font-black uppercase tracking-widest text-amber-300"
                >
                  <Radio size={14} />
                  Broadcast
                </button>
              </div>
            </section>
          )}

          {intercomTab === 'announce' && anyHub && (
            <section className="glass-panel p-4 sm:p-6">
              <h3 className="mb-4 flex items-center gap-3 text-xl font-bold text-white">
                <Megaphone size={20} className="text-cyan-400" />
                TV / Speaker Announcement
              </h3>
              <div className="space-y-3">
                <textarea
                  value={announceMessage}
                  onChange={(e) => setAnnounceMessage(e.target.value)}
                  aria-label="Announcement message"
                  placeholder="Announcement message..."
                  className="glass-input text-base w-full min-h-[80px]"
                />
                <EntityMultiSelect
                  values={announceTargets.split(',').map((s) => s.trim()).filter(Boolean)}
                  onChange={(vals) => setAnnounceTargets(vals.join(', '))}
                  placeholder="Search and add target devices..."
                  domainFilter="media_player"
                />
                <button
                  onClick={() => {
                    if (!announceMessage.trim()) {
                      toast.error('Enter an announcement message');
                      return;
                    }
                    announceMutation.mutate({
                      message: announceMessage.trim(),
                      target_devices: announceTargets.split(',').map((s) => s.trim()).filter(Boolean),
                    });
                  }}
                  disabled={announceMutation.isPending}
                  className="glass-button px-4 py-3 bg-cyan-600/30 border-cyan-500/30 text-xs font-black uppercase tracking-widest text-cyan-300"
                >
                  <Megaphone size={14} />
                  Announce
                </button>
              </div>
            </section>
          )}

          {intercomTab === 'config' && (
            <section className="glass-panel p-4 sm:p-6">
              <h3 className="mb-4 flex items-center gap-3 text-xl font-bold text-white">
                <Settings2 size={20} className="text-slate-400" />
                Intercom Configuration
              </h3>
              {intercomConfig ? (
                <div className="space-y-3">
                  <div className="glass-card p-4">
                    <p className="text-xs text-slate-400">Default TTS Engine</p>
                    <p className="font-mono text-sm text-white">{intercomConfig.default_tts_engine || 'Not set'}</p>
                  </div>
                  <div className="glass-card p-4">
                    <p className="text-xs text-slate-400">Default Voice</p>
                    <p className="font-mono text-sm text-white">{intercomConfig.default_voice || 'Not set'}</p>
                  </div>
                  <div className="glass-card p-4">
                    <p className="text-xs text-slate-400">Default Volume</p>
                    <p className="font-mono text-sm text-white">{intercomConfig.default_volume ?? 'Not set'}</p>
                  </div>
                  <div className="glass-card p-4">
                    <p className="text-xs text-slate-400">ESPresense Routing</p>
                    <p className="font-mono text-sm text-white">{intercomConfig.enable_espresense_routing !== false ? 'Enabled' : 'Disabled'}</p>
                  </div>
                </div>
              ) : (
                <p className="text-sm text-slate-500">Loading configuration...</p>
              )}
            </section>
          )}
        </div>
      )}

      {activeTab === 'raven' && (
        <section className="glass-panel p-4 sm:p-8 border-red-500/20">
          <RavenOpsPanel />
        </section>
      )}

      {activeTab === 'firmware' && <FirmwarePanel />}

      {activeTab === 'hardware' && (
        <section className="glass-panel p-4 sm:p-8 border-emerald-500/20 space-y-6">
          <div className="flex items-center gap-3">
            <Cpu size={24} className="text-emerald-400" />
            <div>
              <h3 className="text-xl font-bold text-white">Hardware Registry</h3>
              <p className="text-xs text-slate-500 mt-0.5">
                Unified hardware management: the home hub first, direct ESPHome fallback.
              </p>
            </div>
          </div>
          <HardwarePanel />
        </section>
      )}

      {activeTab === 'people' && <AdminPeople />}

      {activeTab === 'device-access' && anyHub && (
        <div className="space-y-6">
          {/* Device-first access overview; the hub devices panel below keeps voice
              satellite ownership separate, and shares the ['hub-devices'] query
              cache so the two panels never double-fetch. */}
          <DeviceAccessPage users={users} />
          <HubDevicesPanel users={users} />
          <EntityProtectionPanel users={users} />
        </div>
      )}

      {activeTab === 'bible' && (
        <section className="space-y-6">
          <div className="glass-panel p-4 sm:p-6">
            <BibleAdminPanel />
          </div>
        </section>
      )}

      {activeTab === 'settings' && (
        <section className="glass-panel p-4 sm:p-8 border-purple-500/20 space-y-8">
          <div className="glass-panel p-4 sm:p-6 border border-white/10">
            <h3 className="flex items-center gap-3 text-xl font-bold text-white mb-6">
              <Globe size={20} className="text-blue-400" />
              DNS Management
            </h3>
            <DnsManagementPanel />
          </div>
          <div className="glass-panel p-4 sm:p-6 border border-white/10">
            <h3 className="flex items-center gap-3 text-xl font-bold text-white mb-6">
              <Code2 size={20} className="text-purple-400" />
              LLM Configuration
            </h3>
            <LLMSettings />
          </div>
          <MailcowConnectionCard />
          <MailcowOverviewCard />
        </section>
      )}

      {activeTab === 'database' && (
        <div className="space-y-8">
          <AccountAuditPanel users={users.map((u) => u.username)} />

          <div className="glass-panel p-4 sm:p-6">
            <div className="mb-6 flex items-center justify-between">
              <div>
                <h3 className="flex items-center gap-3 text-xl font-bold text-white">
                  <Settings2 size={20} className="text-cyan-300" />
                  Global Settings
                </h3>
                <p className="mt-1 text-sm text-slate-400">Seeded system settings with live writeback.</p>
              </div>
              <HelpTooltip docName="CONFIG.md" sectionTitle="## Runtime settings" label="Settings" />
            </div>

            <div className="space-y-3">
              {settings
                .filter((s) => !['assistant_model', 'coding_model', 'librarian_model'].includes(s.key))
                .map((setting) => (
                <div key={setting.key} className="glass-card p-4 min-w-0">
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <label htmlFor={`admin-setting-${setting.key}`} className="font-mono text-sm text-white break-all">{setting.key}</label>
                    <button
                      onClick={() => saveSettingMutation.mutate({
                        key: setting.key,
                        value: settingsDrafts[setting.key] ?? setting.value,
                      })}
                      className="min-h-11 px-2 shrink-0 text-xs font-black uppercase tracking-widest text-cyan-300"
                    >
                      Save
                    </button>
                  </div>
                  <input
                    id={`admin-setting-${setting.key}`}
                    type="text"
                    value={settingsDrafts[setting.key] ?? setting.value}
                    onChange={(event) => setSettingsDrafts((current) => ({ ...current, [setting.key]: event.target.value }))}
                    className="glass-input text-base w-full"
                  />
                  {setting.description && (
                    <p className="mt-2 break-words text-xs text-slate-500">{setting.description}</p>
                  )}
                </div>
              ))}
            </div>

            <div className="mt-6 grid gap-3 grid-cols-1 sm:grid-cols-2 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto]">
              <input
                type="text"
                value={newSettingKey}
                onChange={(event) => setNewSettingKey(event.target.value)}
                aria-label="Setting key"
                placeholder="new_setting_key"
                className="glass-input text-base"
              />
              <input
                type="text"
                value={newSettingValue}
                onChange={(event) => setNewSettingValue(event.target.value)}
                aria-label="Setting value"
                placeholder="value"
                className="glass-input text-base"
              />
              <button
                onClick={() => {
                  if (!newSettingKey.trim()) {
                    toast.error('Enter a setting key');
                    return;
                  }
                  saveSettingMutation.mutate({ key: newSettingKey.trim(), value: newSettingValue });
                  setNewSettingKey('');
                  setNewSettingValue('');
                }}
                disabled={saveSettingMutation.isPending}
                className="glass-button px-4 py-3 text-xs font-black uppercase tracking-widest disabled:opacity-50"
              >
                <KeyRound size={14} />
                Add
              </button>
            </div>
          </div>

          <div className="glass-panel p-4 sm:p-6">
            <h3 className="mb-6 text-xl font-bold text-white flex items-center gap-3">
              <Database size={20} className="text-purple-400" />
              Advanced Database Insights
            </h3>
            
            <div className="space-y-4">
                {ragStats?.status === "ERROR" && (
                  <div className="p-4 rounded-2xl bg-red-500/10 border border-red-500/20 text-xs text-red-400">
                    <p className="font-bold mb-1 uppercase tracking-widest">Database Sync Error</p>
                    <p>{ragStats.message || "Failed to fetch database statistics."}</p>
                  </div>
                )}
                {ragStats?.breakdown && Object.entries(ragStats.breakdown).map(([name, stats]) => (
                  <button
                    key={name}
                    onClick={() => setInspectingCollection(name)}
                    className="w-full text-left glass-card p-4 transition hover:bg-white/5 active:scale-[0.98]"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-x-2 mb-3">
                       <p className="min-w-0 break-words font-bold text-white uppercase [overflow-wrap:anywhere] tracking-tighter">{name.replace('_', ' ')}</p>
                       <span className="shrink-0 text-xs font-black uppercase tracking-widest text-indigo-300">View Data &rarr;</span>
                    </div>
                    <div className="grid grid-cols-[repeat(auto-fit,minmax(7.5em,1fr))] gap-3">
                       <div className="bg-white/5 rounded-xl p-3 border border-white/5">
                          <p className="text-xs font-black uppercase tracking-tight text-slate-500 mb-1">Chunks</p>
                          <p className="text-xl font-bold text-white">{stats.chunks.toLocaleString()}</p>
                       </div>
                       <div className="bg-white/5 rounded-xl p-3 border border-white/5">
                          <p className="text-xs font-black uppercase tracking-tight text-slate-500 mb-1">Documents</p>
                          <p className="text-xl font-bold text-white">{stats.documents.toLocaleString()}</p>
                       </div>
                    </div>
                  </button>
                ))}

               <div className="p-4 rounded-2xl bg-indigo-500/5 border border-indigo-500/10 text-xs text-slate-400">
                  <p>
                    <strong className="text-indigo-300">Note:</strong> Home Assistant entities are indexed as 1 document per entity. 
                    If you have many smart devices, your document count will reflect the total number of unique entities discovered.
                  </p>
               </div>
            </div>
          </div>

          <div className="glass-panel p-4 sm:p-6" data-testid="admin-faults">
            <div className="mb-6">
              <h3 className="text-xl font-bold text-white flex items-center gap-3">
                <Activity size={20} className="text-rose-300" />
                Faults
              </h3>
              <p className="mt-1 text-sm text-slate-400">
                What went wrong in the last 30 days, each problem once. You get a notice when an error keeps
                coming back for half an hour or more.
              </p>
            </div>
            {faultsQuery.isError ? (
              <p className="py-8 text-center text-sm text-red-300">The list could not be loaded. It tries again by itself.</p>
            ) : faultsQuery.isLoading ? (
              <p className="py-8 text-center text-sm text-slate-400">Loading the list</p>
            ) : faults.length === 0 ? (
              <p className="py-8 text-center text-sm text-slate-400">No faults in the last 30 days.</p>
            ) : (
              <>
                <ul className="space-y-3">
                  {(allFaults ? faults : faults.slice(0, FAULTS_SHOWN)).map((fault) => (
                    <li key={fault.fingerprint} className="glass-card p-4">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <p className="min-w-0 break-words text-sm font-semibold text-white">{fault.service}</p>
                        <span className={`shrink-0 rounded-full border px-2.5 py-0.5 text-xs font-semibold ${FAULT_STATES[fault.state].className}`}>
                          {FAULT_STATES[fault.state].label}
                        </span>
                      </div>
                      <p className="mt-1.5 text-sm text-slate-200 [overflow-wrap:anywhere]">{fault.message}</p>
                      <p className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-400">
                        <span>{fault.count_today} today, {fault.count_total} in all</span>
                        <span>Last: {new Date(fault.last_seen * 1000).toLocaleString([], FAULT_TIME)}</span>
                        <span>First: {new Date(fault.first_seen * 1000).toLocaleString([], FAULT_TIME)}</span>
                      </p>
                      <div className="mt-3 flex flex-wrap gap-2">
                        {FAULT_ACTIONS[fault.state].map((a) => (
                          <button
                            key={a.state}
                            type="button"
                            aria-label={`${a.label}: ${fault.service}, ${fault.message}`}
                            disabled={faultStateMutation.isPending}
                            onClick={() => faultStateMutation.mutate({ fingerprint: fault.fingerprint, action: a.state })}
                            className="glass-button min-h-11 rounded-xl px-4 text-sm font-semibold disabled:opacity-40"
                          >
                            {a.label}
                          </button>
                        ))}
                      </div>
                    </li>
                  ))}
                </ul>
                {faults.length > FAULTS_SHOWN && (
                  <button
                    type="button"
                    onClick={() => setAllFaults((v) => !v)}
                    className="glass-button mt-4 min-h-11 w-full rounded-xl px-4 text-sm font-semibold"
                  >
                    {allFaults ? 'Show fewer' : `Show all ${faults.length}`}
                  </button>
                )}
              </>
            )}
          </div>

          <div className="glass-panel p-4 sm:p-6">
            <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
              <div>
                <h3 className="text-xl font-bold text-white flex items-center gap-3">
                  <Database size={20} className="text-orange-300" />
                  {showAudit ? 'Audit Stream' : 'Audit Trail'}
                </h3>
                <p className="mt-1 text-sm text-slate-400">
                  {showAudit
                    ? 'Account and admin events only, kept for 90 days. Device history stays in HomeHub.'
                    : 'Live service log events, refreshed every 10 seconds.'}
                </p>
              </div>
              <div className="flex shrink-0 gap-2" role="group" aria-label="Log stream">
                <button
                  type="button"
                  onClick={() => setShowAudit(false)}
                  aria-pressed={!showAudit}
                  className={`min-h-11 rounded-xl px-4 text-xs font-black uppercase tracking-widest ${!showAudit ? 'bg-orange-500/20 text-orange-200 border border-orange-400/30' : 'glass-button'}`}
                >
                  All logs
                </button>
                <button
                  type="button"
                  onClick={() => setShowAudit(true)}
                  aria-pressed={showAudit}
                  className={`min-h-11 rounded-xl px-4 text-xs font-black uppercase tracking-widest ${showAudit ? 'bg-orange-500/20 text-orange-200 border border-orange-400/30' : 'glass-button'}`}
                >
                  Audit
                </button>
              </div>
            </div>
            <div className="space-y-3 max-h-[28rem] overflow-y-auto pr-1">
              {logs.length === 0 ? (
                <p className="text-center py-8 text-slate-500 text-sm italic">No log events yet. Services may still be starting.</p>
              ) : logs.map((log, index) => (
                <div key={`${log.timestamp}-${index}`} className="glass-card p-4 overflow-hidden">
                  <div className="flex items-center justify-between gap-4">
                    <p className="font-semibold text-white text-sm min-w-0 break-words [overflow-wrap:anywhere]">{log.service}</p>
                    <span className={`text-xs font-black uppercase tracking-widest shrink-0 ${
                      log.level === 'ERROR' ? 'text-red-400' :
                      log.level === 'WARNING' || log.level === 'WARN' ? 'text-yellow-400' :
                      log.level === 'INFO' ? 'text-emerald-400' : 'text-slate-400'
                    }`}>{log.level}</span>
                  </div>
                  <p className="mt-1.5 text-sm text-slate-300 break-words">{log.message}</p>
                  <p className="mt-1.5 text-xs text-slate-500">{new Date(log.timestamp).toLocaleString()}</p>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {activeTab === 'health' && <HealthOverviewPanel />}

      {activeTab === 'services' && (
        <section className="space-y-6">
          <div className="glass-panel p-4 sm:p-6">
            <div className="mb-6 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
              <div>
                <h3 className="flex items-center gap-3 text-xl font-bold text-white">
                  <Server size={20} className="text-emerald-400" />
                  System Services Health
                </h3>
                <p className="mt-1 text-sm text-slate-400">Docker container status, image updates, and uptime metrics.</p>
              </div>
              <button
                onClick={() => {
                  queryClient.invalidateQueries({ queryKey: ['system-health'] });
                  queryClient.invalidateQueries({ queryKey: ['service-updates'] });
                }}
                disabled={isFetchingHealth}
                className="glass-button min-h-11 px-4 text-xs font-black uppercase tracking-widest self-start"
              >
                <RefreshCcw size={14} className={isFetchingHealth ? 'animate-spin' : ''} />
                Refresh
              </button>
            </div>

            {isFetchingHealth && !systemHealth ? (
              <div className="flex h-48 items-center justify-center">
                <RefreshCcw className="animate-spin text-emerald-400" size={32} />
              </div>
            ) : healthError ? (
              <div className="flex flex-col items-center justify-center gap-3 py-12">
                <ShieldAlert size={32} className="text-red-400" />
                <p className="text-sm font-semibold text-red-400">Failed to load system health</p>
                {healthErrorData && (
                  <p className="max-w-md text-center text-xs text-slate-500">
                    {(healthErrorData as { response?: { status?: number; data?: { detail?: string } } })?.response?.status === 403
                      ? 'Admin access required. Please verify your account has admin privileges.'
                      : (healthErrorData as { response?: { data?: { detail?: string } } })?.response?.data?.detail || 'Control plane may be unreachable.'}
                  </p>
                )}
                <button
                  onClick={() => queryClient.invalidateQueries({ queryKey: ['system-health'] })}
                  className="mt-2 glass-button px-4 py-2 text-xs font-black uppercase tracking-widest"
                >
                  <RefreshCcw size={12} className="inline mr-1" /> Retry
                </button>
              </div>
            ) : systemHealth ? (
              <>
                <div className="mb-6 grid grid-cols-2 gap-4 sm:grid-cols-3">
                  <div className="rounded-2xl border border-emerald-500/20 bg-emerald-500/5 p-4">
                    <p className="text-xs font-black uppercase tracking-widest text-emerald-600">Running</p>
                    <p className="mt-1 text-2xl font-bold text-emerald-400">{systemHealth.running}</p>
                  </div>
                  <div className="rounded-2xl border border-slate-500/20 bg-slate-500/5 p-4">
                    <p className="text-xs font-black uppercase tracking-widest text-slate-500">Stopped</p>
                    <p className="mt-1 text-2xl font-bold text-slate-400">{systemHealth.stopped}</p>
                  </div>
                  <div className="rounded-2xl border border-orange-500/20 bg-orange-500/5 p-4">
                    <p className="text-xs font-black uppercase tracking-widest text-orange-600">Updates</p>
                    <p className="mt-1 text-2xl font-bold text-orange-400">{!updatesData || updatesData.check_error ? 'No data' : updatesData.updates_available}</p>
                  </div>
                </div>

                <div className="mb-6 rounded-2xl border border-indigo-500/20 bg-indigo-500/5 p-4">
                  <div className="flex items-center justify-between gap-3">
                    <div className="min-w-0">
                      <p className="text-xs font-black uppercase tracking-widest text-indigo-400">Control Plane</p>
                      <p className="mt-1 text-sm text-white font-mono">{systemHealth.control_plane.git_sha}</p>
                    </div>
                    <div className="text-right">
                      <p className="text-xs font-black uppercase tracking-widest text-indigo-400">Uptime</p>
                      <p className="mt-1 text-lg font-bold text-white">{systemHealth.control_plane.uptime}</p>
                    </div>
                  </div>
                </div>

                <div className="space-y-3">
                   {systemHealth.services.map((service) => {
                   const serviceKey = normalizeServiceKey(service.name);
                   const updateInfo = updatesData?.services.find(
                     s => s.container_name === service.name || normalizeServiceKey(s.service) === serviceKey
                   );
                   const hasUpdate = !!updateInfo?.has_update;
                   const checkError = updateInfo?.check_error;
                   // When the registry check fails we cannot prove "up to date";
                   // still offer one-click pull & restart after a CI push.
                   const canForceUpdate = !hasUpdate && !!checkError && checkError !== 'no_image_tag';
                   const isPulling = activePullService === service.name || activePullService === serviceKey;
                   const isUpdating = updatingService === service.name;
                   const isRestarting = restartingService === service.name;
                   const hasDownloadedUpdate = !!downloadedUpdates[service.name];
                   const showPullAndRestart = (hasUpdate || canForceUpdate) && !isPulling;
                   const pullStatus = isPulling ? pullStatusData : null;

                   return (
                     <div key={service.name} className={`glass-card p-4 min-w-0 ${hasUpdate || hasDownloadedUpdate ? 'border-orange-500/30' : ''}`}>
                       <div className="flex items-start justify-between gap-3">
                         <div className="flex items-center gap-3 min-w-0">
                           <div className={`rounded-full p-2 ${
                             service.status === 'running' ? 'bg-emerald-500/10' :
                             service.health_status === 'unhealthy' ? 'bg-red-500/10' :
                             'bg-slate-500/10'
                           }`}>
                             {service.status === 'running' ? (
                               <Power size={16} className="text-emerald-400" />
                             ) : service.health_status === 'unhealthy' ? (
                               <ShieldAlert size={16} className="text-red-400" />
                             ) : (
                               <PowerOff size={16} className="text-slate-400" />
                             )}
                           </div>
                           <div className="min-w-0">
                             <div className="flex flex-wrap items-center gap-2">
                               <p className="min-w-0 break-all font-semibold text-white capitalize">{serviceKey.replace(/_/g, ' ')}</p>
                               {hasDownloadedUpdate && !isUpdating && !isRestarting && (
                                 <span className="flex items-center gap-1 rounded-full bg-emerald-500/10 px-2 py-0.5 text-xs font-black uppercase tracking-widest text-emerald-400">
                                   <ArrowUpCircle size={10} /> Ready to Apply
                                 </span>
                               )}
                               {hasUpdate && !hasDownloadedUpdate && !isPulling && !isUpdating && (
                                 <span className="flex items-center gap-1 rounded-full bg-orange-500/10 px-2 py-0.5 text-xs font-black uppercase tracking-widest text-orange-400">
                                   <ArrowUpCircle size={10} /> Update Available
                                 </span>
                               )}
                               {(isPulling || isUpdating) && (
                                 <span className="flex items-center gap-1 rounded-full bg-cyan-500/10 px-2 py-0.5 text-xs font-black uppercase tracking-widest text-cyan-400">
                                   <RefreshCw size={10} className="animate-spin" /> {isUpdating ? 'Updating' : 'Pulling'}
                                 </span>
                               )}
                               {!hasUpdate && !hasDownloadedUpdate && !isPulling && checkError && checkError !== 'no_image_tag' && (
                                 <span
                                   className="flex items-center gap-1 rounded-full bg-slate-500/10 px-2 py-0.5 text-xs font-black uppercase tracking-widest text-slate-500"
                                   title={checkError === 'registry_unreachable' ? 'The image registry could not be reached.' : `Update check failed: ${checkError}`}
                                 >
                                   Check Failed
                                 </span>
                               )}
                               {!hasUpdate && !isPulling && checkError === 'no_image_tag' && (
                                 <span
                                   className="flex items-center gap-1 rounded-full bg-amber-500/10 px-2 py-0.5 text-xs font-black uppercase tracking-widest text-amber-400"
                                   title="Container image has no tag. Pull is unavailable. Rebuild the image with a tag and recreate the container."
                                 >
                                   No Image Tag
                                 </span>
                               )}
                             </div>
                             <p className="text-xs font-mono text-slate-500 break-all">{service.image}</p>
                             {isPulling && pullStatus?.progress && (
                               <p className="mt-1 max-w-full text-xs font-mono text-slate-400 min-w-0 break-words [overflow-wrap:anywhere]">
                                 {pullStatus.progress}
                               </p>
                             )}
                           </div>
                         </div>
                         <div className="flex items-center gap-2 shrink-0">
                           <span className={`rounded-full px-2 py-1 text-xs font-black uppercase tracking-widest ${
                             service.status === 'running' ? 'bg-emerald-500/10 text-emerald-400' :
                             service.health_status === 'unhealthy' ? 'bg-red-500/10 text-red-400' :
                             'bg-slate-500/10 text-slate-400'
                           }`}>
                             {service.status}
                           </span>
                         </div>
                       </div>
                       <div className="mt-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 border-t border-white/5 pt-3 text-xs text-slate-500">
                         <div className="flex flex-wrap gap-x-4 gap-y-1">
                           <span>Uptime: {service.uptime || 'N/A'}</span>
                           {(service.restart_count ?? 0) > 0 && (
                             <span>Restarts: {service.restart_count ?? 0}</span>
                           )}
                           {service.started_at && (
                             <span>Started: {new Date(service.started_at).toLocaleString()}</span>
                           )}
                         </div>
                         <div className="flex flex-wrap gap-2 sm:shrink-0">
                           <>
                             <button
                               onClick={async () => {
                                 const verb = hasDownloadedUpdate ? 'Apply update and restart' : 'Restart';
                                 if (await confirmDialog({ title: `${verb} this service?`, body: `${verb} ${serviceKey}? It is unavailable for a few seconds${serviceKey === 'gateway' || serviceKey === 'caddy' ? ', and this app with it' : ''}.`, confirmLabel: hasDownloadedUpdate ? 'Apply Update' : 'Restart', danger: true })) {
                                   restartServiceMutation.mutate(service.name);
                                 }
                               }}
                               disabled={isRestarting || isUpdating}
                               className={`glass-button min-h-11 px-3 text-xs font-black uppercase tracking-widest ${hasDownloadedUpdate ? 'border-emerald-500/50 text-emerald-400' : ''}`}
                             >
                               <RefreshCw size={12} className={isRestarting ? 'animate-spin' : ''} /> {isRestarting ? 'Restarting...' : hasDownloadedUpdate ? 'Apply Update' : 'Restart'}
                             </button>
                             {showPullAndRestart && (
                               <button
                                 onClick={async () => {
                                   if (await confirmDialog({ title: 'Update and restart?', body: `Download the latest ${serviceKey} image and recreate it?`, confirmLabel: 'Update & Restart', danger: true })) {
                                     pullAndRestartMutation.mutate(service.name);
                                   }
                                 }}
                                 disabled={isUpdating || isRestarting || pullAndRestartMutation.isPending}
                                 className={`glass-button min-h-11 px-3 text-xs font-black uppercase tracking-widest ${hasUpdate ? 'border-orange-500/50 text-orange-400' : 'border-indigo-500/50 text-indigo-400'}`}
                               >
                                 <ArrowUpCircle size={12} className={isUpdating ? 'animate-spin' : ''} /> {isUpdating ? 'Updating...' : 'Update & Restart'}
                               </button>
                             )}
                             {!showPullAndRestart && (
                               isPulling ? (
                                 <button
                                   disabled
                                   className="glass-button min-h-11 px-3 text-xs font-black uppercase tracking-widest text-cyan-400"
                                 >
                                   <RefreshCw size={12} className="animate-spin" /> Pulling...
                                 </button>
                               ) : (
                                 <button
                                   onClick={() => pullImageMutation.mutate(service.name)}
                                   disabled={pullImageMutation.isPending || pullImageMutation.isPaused || isUpdating || checkError === 'no_image_tag'}
                                   className={`glass-button min-h-11 px-3 text-xs font-black uppercase tracking-widest ${checkError === 'no_image_tag' ? 'opacity-50 cursor-not-allowed' : ''}`}
                                   title={checkError === 'no_image_tag' ? 'Cannot pull: container image has no tag. Rebuild with a tag and recreate.' : undefined}
                                 >
                                   <Cloud size={12} /> Pull
                                 </button>
                               )
                             )}
                           </>
                         </div>
                       </div>
                     </div>
                   );
                 })}
                </div>
              </>
            ) : (
              <div className="flex h-48 items-center justify-center text-slate-500">
                <p>Unable to fetch system health. Control plane may be unreachable.</p>
              </div>
            )}
          </div>
        </section>
      )}

      <Modal
        isOpen={isUserModalOpen}
        onClose={() => {
          setEditingUser(null);
          setUserForm(emptyUserForm);
          setIsUserModalOpen(false);
        }}
        title={editingUser ? `Edit @${editingUser.username}` : 'Create User'}
      >
        <div className="space-y-6">
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <label className="space-y-2">
              <span className="text-xs font-black uppercase tracking-widest text-slate-500">Username</span>
              <input
                type="text"
                value={userForm.username}
                aria-label="Username"
                disabled={Boolean(editingUser)}
                onChange={(event) => setUserForm((current) => ({ ...current, username: event.target.value }))}
                className="glass-input text-base w-full disabled:opacity-50"
              />
            </label>
            <label className="space-y-2">
              <span className="text-xs font-black uppercase tracking-widest text-slate-500">Display Name</span>
              <input
                type="text"
                value={userForm.full_name}
                aria-label="Display Name"
                onChange={(event) => setUserForm((current) => ({ ...current, full_name: event.target.value }))}
                className="glass-input text-base w-full"
              />
            </label>
          </div>

          {!editingUser && (
            <div className="space-y-2">
              <label htmlFor="admin-create-user-password" className="block text-xs font-black uppercase tracking-widest text-slate-500">
                Password <span className="text-red-400">*</span>
              </label>
              <PasswordField
                id="admin-create-user-password"
                value={userForm.password}
                aria-label="Password"
                onChange={(event) => setUserForm((current) => ({ ...current, password: event.target.value }))}
                className="glass-input text-base min-h-11 w-full"
                placeholder="Required for new users"
              />
              <p className="text-xs text-slate-500">New users must have a password to log in.</p>
            </div>
          )}

          {editingUser?.is_household ? (
            <p className="rounded-2xl border border-white/10 bg-white/5 p-4 text-sm text-slate-300">
              Speakers and wall displays act as this account when they do not recognise who is asking. It cannot be
              signed in to and is never an admin. The logins below are copies of the default user&apos;s and follow them;
              one you change or clear here stays as you set it. What it may do is set in Roles &gt; Household.
            </p>
          ) : (
          <div className="space-y-3 rounded-2xl border border-white/10 bg-white/5 p-4">
            <div className="space-y-2">
              <span className="text-xs font-black uppercase tracking-widest text-slate-500">Account Type</span>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                {([
                  { value: 'family' as const, label: 'Family / Household', hint: 'Full household account.' },
                  { value: 'external' as const, label: 'External (Outside Family)', hint: 'Limited to allowed apps only.' },
                ]).map((opt) => (
                  <label
                    key={opt.value}
                    className={`flex min-h-11 cursor-pointer items-start gap-3 rounded-xl border px-3 py-2 transition ${
                      userForm.account_scope === opt.value
                        ? 'border-indigo-500/40 bg-indigo-500/10 text-white'
                        : 'border-white/10 bg-black/10 text-slate-300 hover:bg-white/5'
                    }`}
                  >
                    <input
                      type="radio"
                      name="account_scope"
                      value={opt.value}
                      checked={userForm.account_scope === opt.value}
                      onChange={() => setUserForm((current) => ({
                        ...current,
                        account_scope: opt.value,
                        // External accounts cannot be admins; family keeps current choice.
                        is_admin: opt.value === 'external' ? false : current.is_admin,
                        allowed_apps: opt.value === 'external' ? current.allowed_apps : [],
                      }))}
                      className="mt-1 h-4 w-4 shrink-0"
                    />
                    <span className="min-w-0">
                      <span className="block text-sm font-medium">{opt.label}</span>
                      <span className="block text-xs text-slate-400">{opt.hint}</span>
                    </span>
                  </label>
                ))}
              </div>
            </div>

            {userForm.account_scope === 'external' && (
              <div className="space-y-2">
                <span className="text-xs font-black uppercase tracking-widest text-slate-500">Allowed Apps</span>
                <p className="text-xs text-slate-400">External accounts can only access the apps you select.</p>
                <div className="flex flex-wrap gap-2">
                  {EXTERNAL_APP_OPTIONS.map((app) => {
                    const checked = userForm.allowed_apps.includes(app.id);
                    return (
                      <label
                        key={app.id}
                        className={`flex min-h-11 min-w-11 cursor-pointer items-center gap-2 rounded-xl border px-3 py-2 text-sm transition ${
                          checked
                            ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-200'
                            : 'border-white/10 bg-black/10 text-slate-300 hover:bg-white/5'
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={(e) => setUserForm((current) => {
                            const next = new Set(current.allowed_apps);
                            if (e.target.checked) next.add(app.id); else next.delete(app.id);
                            return { ...current, allowed_apps: [...next] };
                          })}
                          className="h-4 w-4 shrink-0"
                        />
                        <span>{app.label}</span>
                      </label>
                    );
                  })}
                </div>
              </div>
            )}

            <label className={`flex min-h-11 items-center gap-3 rounded-xl border border-white/5 bg-black/10 px-3 py-2 ${userForm.account_scope === 'external' ? 'opacity-50' : ''}`}>
              <input
                type="checkbox"
                checked={userForm.is_admin}
                disabled={userForm.account_scope === 'external'}
                onChange={(event) => setUserForm((current) => ({ ...current, is_admin: event.target.checked }))}
                className="h-4 w-4 shrink-0"
              />
              <span className="text-sm text-slate-300">
                Grant admin privileges
                {userForm.account_scope === 'external' && (
                  <span className="ml-2 text-xs text-slate-500">(not available for external accounts)</span>
                )}
              </span>
            </label>
          </div>
          )}

          {userForm.account_scope === 'external' ? (
            <div className="rounded-2xl border border-cyan-500/20 bg-cyan-500/5 p-4">
              <p className="text-sm font-medium text-cyan-200">External account</p>
              <p className="mt-1 text-xs text-slate-400">
                Household service integrations (Nextcloud, Home Assistant, mail, etc.) are not available for external accounts.
              </p>
            </div>
          ) : (
          <div className="space-y-4">
            {INTEGRATIONS.filter((i) => !editingUser?.is_household || HOUSEHOLD_INTEGRATIONS.has(i.id)).map((integration) => {
              const saved = new Set(editingUser?.saved_credentials ?? []);
              const removing = clearIntegrations.includes(integration.id);
              const configured = Boolean(editingUser) && inUse(integration, editingUser as unknown as Record<string, unknown>, saved);
              const missing = removing ? [] : missingFields(integration, userForm as unknown as Record<string, unknown>, saved, prefilled);
              return (
                <fieldset key={integration.id} className={`rounded-2xl border p-4 ${removing ? 'border-rose-400/30 bg-rose-500/5' : 'border-white/10'}`}>
                  <legend className="flex items-center gap-3 px-1 text-xs font-black uppercase tracking-widest text-slate-400">
                    {integration.name}
                    {configured && (
                      <button
                        type="button"
                        className={`rounded-full px-2 py-0.5 pointer-coarse:min-h-11 text-xs normal-case tracking-normal ${removing ? 'bg-white/10 text-slate-200' : 'text-rose-300 hover:bg-rose-500/15'}`}
                        onClick={() =>
                          setClearIntegrations((current) =>
                            current.includes(integration.id) ? current.filter((id) => id !== integration.id) : [...current, integration.id],
                          )
                        }
                      >
                        {removing ? 'Keep login' : 'Remove login'}
                      </button>
                    )}
                  </legend>
                  {removing ? (
                    <p className="text-xs text-rose-200">This login will be removed when you save.</p>
                  ) : (
                    <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                      {integration.fields.map((field) => (
                        <label key={field.key} className="space-y-1.5">
                          <span className="text-xs font-black uppercase tracking-widest text-slate-500">{field.label}</span>
                          {field.secret ? (
                            <SecretInput
                              label={field.label}
                              value={String(userForm[field.key as keyof UserFormState] ?? '')}
                              saved={saved.has(field.key)}
                              onReveal={editingUser && canReveal(field.key) ? () => api.revealCredential(editingUser.username, field.key) : undefined}
                              onChange={(value) => setUserForm((current) => ({ ...current, [field.key]: value }))}
                            />
                          ) : (
                            <>
                              <input
                                type="text"
                                value={String(userForm[field.key as keyof UserFormState] ?? '')}
                                aria-label={field.label}
                                onChange={(event) => setUserForm((current) => ({ ...current, [field.key]: event.target.value }))}
                                className="glass-input text-base w-full"
                              />
                              {serviceDefaults.urls[field.key] ? (
                                <SystemValueHint
                                  value={String(userForm[field.key as keyof UserFormState] ?? '')}
                                  systemValue={String(serviceDefaults.urls[field.key])}
                                  source={serviceDefaults.source[field.key]}
                                  onReset={() => setUserForm((current) => ({ ...current, [field.key]: String(serviceDefaults.urls[field.key]) }))}
                                />
                              ) : (
                                prefilled[field.key] !== undefined &&
                                userForm[field.key as keyof UserFormState] === prefilled[field.key] && (
                                  <span className="block text-xs text-slate-500">Suggested from the account name</span>
                                )
                              )}
                            </>
                          )}
                        </label>
                      ))}
                    </div>
                  )}
                  {integration.householdDefault && !removing && (
                    <p className="mt-2 text-xs text-slate-300" data-testid={`household-default-${integration.id}`}>
                      {editingUser?.is_system_default
                        ? 'This is the household key: everyone who has not set their own uses it.'
                        : 'Leave it blank to use the household key (set on the default user).'}
                    </p>
                  )}
                  {integration.help && !removing && <p className="mt-1 text-xs text-slate-500">{integration.help}</p>}
                  {missing.length > 0 && <p className="mt-2 text-xs text-amber-300">Still needed: {missing.join(', ')}</p>}
                </fieldset>
              );
            })}
          </div>
          )}

          <div className="flex gap-3">
            <button
              onClick={() => {
                setEditingUser(null);
                setUserForm(emptyUserForm);
                setIsUserModalOpen(false);
              }}
              className="glass-button px-4 py-3 text-xs font-black uppercase tracking-widest"
            >
              Cancel
            </button>
            <button
              onClick={() => {
                if (!userForm.username.trim()) {
                  toast.error('Username is required');
                  return;
                }
                if (!editingUser && userForm.password.trim().length < 4) {
                  // The field is marked required, and an account with no
                  // password cannot sign in at all: the server stores a null
                  // hash and login answers the generic "Invalid username or
                  // password", which reads as a wrong password forever.
                  toast.error('Give the new account a password (at least 4 characters)');
                  return;
                }
                if (userForm.account_scope !== 'external') {
                  const saved = new Set(editingUser?.saved_credentials ?? []);
                  const keep = INTEGRATIONS.filter((i) => !clearIntegrations.includes(i.id)).map((i) => i.id);
                  const problems = validateIntegrations(userForm as unknown as Record<string, unknown>, saved, keep, prefilled);
                  if (problems.length) {
                    toast.error(`Finish or clear these logins first. ${problems.join('; ')}`);
                    return;
                  }
                }
                saveUserMutation.mutate(userForm);
              }}
              className="glass-button flex-1 px-4 py-3 bg-indigo-600/30 border-indigo-500/30 text-xs font-black uppercase tracking-widest text-indigo-300"
            >
              <Save size={14} />
              Save User
            </button>
          </div>
        </div>
      </Modal>

      <Modal
        isOpen={Boolean(passwordModalUser)}
        onClose={() => {
          setPasswordModalUser(null);
          setNewPassword('');
        }}
        title={`Set Password for @${passwordModalUser}`}
      >
        <div className="space-y-6">
          <p className="text-sm text-slate-400">
            Enter a new password for this user. They will be able to log in with this immediately.
          </p>
          <div className="block space-y-2">
            <label htmlFor="admin-new-password" className="block text-xs font-black uppercase tracking-widest text-slate-500">New Password</label>
            <PasswordField
              id="admin-new-password"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              className="glass-input text-base min-h-11 w-full"
              placeholder="********"
              autoFocus
            />
          </div>
          <div className="flex gap-3">
             <button
              onClick={() => setPasswordModalUser(null)}
              className="glass-button px-4 py-3 text-xs font-black uppercase tracking-widest"
            >
              Cancel
            </button>
            <button
              onClick={() => {
                if (newPassword.length < 4) {
                  toast.error('Use at least 4 characters');
                  return;
                }
                setPasswordMutation.mutate({ username: passwordModalUser!, password: newPassword });
              }}
              disabled={setPasswordMutation.isPending}
              className="glass-button flex-1 px-4 py-3 bg-indigo-600/30 border-indigo-500/30 text-xs font-black uppercase tracking-widest text-indigo-300"
            >
              {setPasswordMutation.isPending ? 'Updating...' : 'Set Password'}
            </button>
          </div>
        </div>
      </Modal>

      <Modal
        isOpen={Boolean(sharesUser)}
        onClose={() => setSharesUser(null)}
        title={`Shared Service Access for @${sharesUser}`}
      >
        <div className="space-y-4">
          <p className="text-sm text-slate-400">
            A user&apos;s own credentials always win. Grant a service only when this user has none of their own;
            Jarvis then uses the system default user&apos;s credentials for it.
          </p>
          {sharesUser && (
            <SharedCredentialsCard username={sharesUser} isAdmin isSystemDefault={false} />
          )}
        </div>
      </Modal>
      {exportUser && <ExportSheet person={exportUser} onClose={() => setExportUser(null)} />}

      <Modal
        isOpen={Boolean(inspectingCollection)}
        onClose={() => setInspectingCollection(null)}
        title={`Inspect: ${inspectingCollection?.replace('_', ' ')}`}
      >
        <div className="space-y-6">
          <div className="flex items-center justify-between">
            <p className="text-sm text-slate-400">
              Displaying the latest {inspectLimit} documents from the vector database.
            </p>
            <select
              value={inspectLimit}
              onChange={(e) => setInspectLimit(Number(e.target.value))}
              aria-label="Rows to display"
              className="glass-input text-base shrink-0"
            >
              <option value={20}>20 rows</option>
              <option value={50}>50 rows</option>
              <option value={100}>100 rows</option>
            </select>
          </div>

          {isFetchingDocs ? (
            <div className="flex h-64 items-center justify-center">
              <RefreshCcw className="animate-spin text-indigo-400" size={32} />
            </div>
          ) : (
            <div className="max-h-[60vh] space-y-4 overflow-y-auto pr-2 custom-scrollbar">
              {collectionDocs?.items?.map((item: { id: string; document: string; metadata?: Record<string, unknown> }) => (
                <div key={item.id} className="rounded-2xl border border-white/5 bg-black/40 p-4 font-mono text-xs">
                  <div className="mb-2 flex items-center justify-between border-b border-white/5 pb-2">
                    <span className="text-indigo-300">ID: {item.id}</span>
                    <span className="text-slate-500 uppercase tracking-widest">{String(item.metadata?.type || 'Record')}</span>
                  </div>
                  <p className="mb-3 text-slate-200 whitespace-pre-wrap leading-relaxed [overflow-wrap:anywhere]">
                    {item.document}
                  </p>
                  <div className="grid grid-cols-2 gap-2 text-xs text-slate-500">
                    {Object.entries(item.metadata || {}).map(([k, v]) => (
                      <div key={k} className="min-w-0 break-words [overflow-wrap:anywhere]">
                        <span className="text-slate-600">{k}:</span> {String(v)}
                      </div>
                    ))}
                  </div>
                </div>
              ))}
              {!collectionDocs?.items?.length && (
                <p className="py-12 text-center text-slate-500">No documents found in this collection.</p>
              )}
            </div>
          )}

          <div className="flex justify-end">
            <button
              onClick={() => setInspectingCollection(null)}
              className="glass-button px-6 py-3 text-xs font-black uppercase tracking-widest"
            >
              Close Insights
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
};

export default Admin;
