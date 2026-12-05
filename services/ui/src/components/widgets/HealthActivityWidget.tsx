import { useEffect, useMemo, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Activity, Footprints, Mountain } from 'lucide-react';
import type { IWidgetProps } from '../../types/widget';
import { useWidgetStore } from '../../stores/widgetStore';
import { themeRegistry } from '../../themes';
import { useActiveThemeId } from '../../themes/siteTheme';
import { WidgetCard } from './WidgetCard';
import { api } from '../../services/api';
import { useAuth } from '../../context/AuthContext';
import { useHaptics } from '../../hooks/useHaptics';
import { milesFromSteps, stepLengthM, syncAdvice, syncStatus } from '../../lib/healthMetrics';
import { pedometerQueryOptions, stepsQueryKey } from '../../lib/healthQueries';
import ActivityRings, { type RingInput } from '../health/ActivityRings';
import { heroInsight } from '../../lib/healthRanges';

interface HealthActivityConfig {
  /** Fallback goal when the server has none for this user. */
  stepGoal?: number;
  /** Resolved theme colors published for the native Android widget. */
  themeAccent?: string;
  themeAccentText?: string;
}

const DEFAULT_CONFIG: Required<Pick<HealthActivityConfig, 'stepGoal'>> = {
  stepGoal: 10000,
};

/**
 * Ring diameter in the widget cell. The Health page keeps the page-sized ring;
 * this is the compact form of the same component, not a second implementation.
 *
 * Measured, not guessed: a widget cell is a ~280px column, and the ring plus its
 * zone label has to sit beside the step count without pushing the card wider
 * than its own clientWidth. 84px overflowed by 24px; 72 fits.
 */
const WIDGET_RING_SIZE = 72;

/**
 * Health / Steps / Workout dashboard widget.
 * Visual style comes exclusively from theme packages (themeRegistry).
 */
const HealthActivityWidget = ({ settingsButton, userSettings }: IWidgetProps) => {
  const navigate = useNavigate();
  const { user } = useAuth();
  const { trigger } = useHaptics();
  const currentUsername = (user?.username || '').toLowerCase() || undefined;
  const updateWidgetConfig = useWidgetStore((s) => s.updateWidgetConfig);
  const config = (userSettings.config ?? {}) as HealthActivityConfig;

  // Jarvis-wide theme: widgets follow the one active theme, never their own.
  const themeId = useActiveThemeId();
  const theme = useMemo(() => themeRegistry.resolveTheme(themeId), [themeId]);
  const cssVars = useMemo(() => themeRegistry.cssVarsFor(themeId), [themeId]);
  // Amber pulled toward the theme's own text color: bright on a dark theme,
  // a dark amber on a light one. Plain amber-500 read at 2:1 on light themes.
  const staleColor = cssVars['--ht-text'] ? `color-mix(in srgb, #f59e0b 55%, ${cssVars['--ht-text']})` : '#f59e0b';

  // Shares one cache entry with the Health page, so the card and the page can
  // never show different numbers for the same day. Previously this used a
  // separate `['daily-steps','health-widget']` key while the page used none,
  // so the two screens genuinely could disagree.
  const stepsQuery = useQuery({
    queryKey: stepsQueryKey(currentUsername),
    queryFn: () => api.getDailySteps(currentUsername, 7),
    ...pedometerQueryOptions,
  });
  const stepsData = stepsQuery.data ?? null;
  const hasStepData = stepsData != null && Object.keys(stepsData.daily_steps ?? {}).length > 0;
  const steps = hasStepData ? (stepsData?.today ?? 0) : null;
  const stepsGoal = stepsData?.goal || config.stepGoal || DEFAULT_CONFIG.stepGoal;

  // The user's own median, so the ring can say "on your usual pace" rather than
  // just how far through an arbitrary goal the day is. Shares one cache entry with
  // the Health page, so the widget and the page cannot disagree.
  const weekQuery = useQuery({
    queryKey: ['step-ranges', 'W', currentUsername],
    queryFn: () => api.getStepRanges(currentUsername, 'W'),
    staleTime: 60_000,
  });
  const baseline = weekQuery.data?.baseline ?? null;
  const insight = heroInsight(weekQuery.data ?? null, steps ?? 0, stepsGoal);
  const rings: RingInput[] = steps == null
    ? []
    : [
        {
          id: 'steps',
          label: 'Steps',
          actual: steps,
          goal: stepsGoal,
          unit: 'steps',
          // `tone` is deliberately not set. It overrides the zone outright, so
          // pinning it to 'on' would paint every day as "On your usual pace", a
          // confident, wrong claim. The zone colours are the shared ones the Health
          // page uses, and matching the site theme is worth less than being right.
        },
      ];

  // Real derived metrics: no data source is invented to fill a tile.
  const weekValues = useMemo(
    () => Object.values(stepsData?.daily_steps ?? {}).filter((v): v is number => typeof v === 'number' && v > 0),
    [stepsData]
  );
  const weekAvg = weekValues.length
    ? Math.round(weekValues.reduce((a, b) => a + b, 0) / weekValues.length)
    : null;
  const weekBest = weekValues.length ? Math.max(...weekValues) : null;
  // Today's distance from today's steps, with a step length from the
  // person's height (an average adult's when none is on file), labelled
  // "est.". It used to add up the whole week at a fixed 0.7 m and sit beside
  // per-day numbers, so it read as several times today's walk.
  const profileQuery = useQuery({
    queryKey: ['health-profile'],
    queryFn: () => api.getHealthProfile(),
    staleTime: 5 * 60_000,
    retry: false,
  });
  const stepM = stepLengthM(profileQuery.data?.height_cm, profileQuery.data?.sex);
  const todayMiles = steps == null ? null : milesFromSteps(steps, stepM);
  const goalMiles = milesFromSteps(stepsGoal, stepM);

  // Publish the resolved theme colors so the native Android home-screen widget
  // can tint itself the same way. Keeps palettes in the pack data (never
  // hardcoded in the Java widget) and keeps both surfaces in sync.
  const accent = theme.tokens.accent;
  const accentText = theme.tokens.text;
  // One attempt per colour pair: a failed save rolls the config back, which
  // re-runs this effect, and without the guard a server outage became a tight
  // loop of PUTs.
  const publishedRef = useRef<string | null>(null);
  useEffect(() => {
    const wanted = `${accent}|${accentText}`;
    if (publishedRef.current === wanted) return;
    if (config.themeAccent !== accent || config.themeAccentText !== accentText) {
      publishedRef.current = wanted;
      updateWidgetConfig(userSettings.widget_key, {
        themeAccent: accent,
        themeAccentText: accentText,
      }).catch(() => { /* best effort: the native widget keeps its last tint */ });
    }
  }, [accent, accentText, config.themeAccent, config.themeAccentText, updateWidgetConfig, userSettings.widget_key]);

  const track = cssVars['--ht-progress-track'] ?? theme.tokens.border;
  const glow = theme.tokens.glow;

  // A number with no age is a number you cannot trust. This is what lets the
  // card distinguish "12,000 steps so far today" from "12,000 steps, and the
  // phone stopped reporting two hours ago" -- otherwise a dead sensor and a
  // quiet day look identical here.
  const sync = syncStatus(stepsData?.last_synced);
  const syncHint = syncAdvice(sync);

  const open = () => {
    trigger('light');
    navigate('/fitness');
  };

  return (
    <WidgetCard
      title="Health"
      settingsButton={settingsButton}
      accentColor={theme.tokens.accent}
      expandedClassName="bg-black/80"
    >
      <div
        data-theme-id={theme.id}
        data-testid="health-activity-widget"
        role="button"
        tabIndex={0}
        onClick={open}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            open();
          }
        }}
        className="h-full flex flex-col gap-3 p-1 rounded-xl relative overflow-hidden cursor-pointer focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 pointer-coarse:min-h-11"
        style={{
          ...cssVars,
          background: cssVars['--ht-bg'],
          color: cssVars['--ht-text'],
          borderRadius: cssVars['--ht-radius'],
          border: `1px solid ${cssVars['--ht-border']}`,
          fontFamily: cssVars['--ht-font'] || undefined,
          boxShadow: glow ? `0 0 24px ${glow}33` : undefined,
          ...(theme.tokens.showCornerCut
            ? { clipPath: 'polygon(0 0, calc(100% - 14px) 0, 100% 14px, 100% 100%, 14px 100%, 0 calc(100% - 14px))' }
            : {}),
        }}
      >
        {theme.tokens.motif === 'petal' && (
          <svg
            aria-hidden
            viewBox="0 0 120 120"
            className="pointer-events-none absolute -right-3 -top-3 h-20 w-20 opacity-60"
            style={{ color: cssVars['--ht-accent-alt'] }}
          >
            <g fill="none" stroke="currentColor" strokeWidth="1.6" strokeOpacity="0.5">
              <path d="M30 22c8 6 8 16 0 22-8-6-8-16 0-22z" />
              <path d="M58 60c7 5 7 14 0 19-7-5-7-14 0-19z" />
              <circle cx="72" cy="30" r="3.2" />
            </g>
          </svg>
        )}

        <div className="flex items-center justify-between gap-2">
          <div className="min-w-0 flex-1">
            <div className="text-xs uppercase tracking-wider" style={{ color: cssVars['--ht-text-muted'] }}>
              Today
            </div>
            <div
              className="text-2xl font-bold tabular-nums"
              style={{
                fontFamily: cssVars['--ht-number-font'] || undefined,
                color: cssVars['--ht-text'],
              }}
            >
              {steps == null ? 'No data' : steps.toLocaleString()}
              <span className="text-sm font-medium ml-1" style={{ color: cssVars['--ht-text-muted'] }}>
                / {stepsGoal.toLocaleString()}
              </span>
            </div>
            {/* Freshness, or an explicit reason the number may be frozen. */}
            {(sync.label || syncHint) && (
              <div
                data-testid="health-sync-status"
                data-freshness={sync.freshness}
                className="text-[10px] leading-tight mt-0.5"
                style={{ color: sync.stale ? staleColor : cssVars['--ht-text-muted'] }}
              >
                {syncHint ?? `Updated ${sync.label}`}
              </div>
            )}
          </div>
          {/* Not `shrink-0`: ActivityRings carries a full-width note when the
              baseline is thin, and a wrapper that refuses to shrink makes the
              card overflow its own column on a phone. */}
          <div className="min-w-0 shrink">
            <ActivityRings
              rings={rings}
              baseline={baseline}
              thin={weekQuery.data?.thin}
              baselineMinDays={weekQuery.data?.baseline_min_days}
              size={WIDGET_RING_SIZE}
              // The insight line below already explains a thin baseline, so the
              // ring does not repeat it.
              showThinNote={false}
            />
          </div>
        </div>

        <div className="grid grid-cols-3 gap-2">
          {[
            {
              key: 'avg',
              label: '7-day avg',
              value: weekAvg == null ? null : weekAvg.toLocaleString(),
              pct: weekAvg == null ? 0 : weekAvg / Math.max(1, stepsGoal),
              icon: Activity,
              ring: cssVars['--ht-ring-2'] ?? cssVars['--ht-accent'],
            },
            {
              key: 'best',
              label: 'Best day',
              value: weekBest == null ? null : weekBest.toLocaleString(),
              pct: weekBest == null ? 0 : weekBest / Math.max(1, stepsGoal),
              icon: Mountain,
              ring: cssVars['--ht-ring-3'] ?? cssVars['--ht-progress'],
            },
            {
              key: 'distance',
              label: 'Miles today (est.)',
              value: todayMiles == null ? null : todayMiles.toFixed(1),
              pct: todayMiles == null ? 0 : todayMiles / Math.max(0.1, goalMiles),
              icon: Footprints,
              ring: cssVars['--ht-progress'],
            },
          ].map((tile) => {
            const Icon = tile.icon;
            return (
              <div
                key={tile.key}
                className="rounded-lg p-2 flex flex-col items-center gap-1"
                style={{
                  background: cssVars['--ht-surface'],
                  borderRadius: `calc(${cssVars['--ht-radius']}px * 0.65)`,
                  border: `1px solid ${cssVars['--ht-border']}`,
                }}
              >
                <Icon size={14} style={{ color: cssVars['--ht-text-muted'] }} aria-hidden />
                <div
                  className="text-lg font-semibold tabular-nums leading-none"
                  style={{
                    fontFamily: cssVars['--ht-number-font'] || undefined,
                    color: cssVars['--ht-text'],
                  }}
                >
                  {tile.value == null ? 'No data' : tile.value}
                </div>
                <div className="text-[10px]" style={{ color: cssVars['--ht-text-muted'] }}>
                  {tile.label}
                </div>
                <div
                  className="w-full h-1 rounded-full overflow-hidden"
                  style={{ background: track }}
                >
                  <div
                    className="h-full rounded-full"
                    style={{
                      width: `${Math.min(100, Math.round(tile.pct * 100))}%`,
                      background: tile.ring,
                      boxShadow: glow ? `0 0 6px ${glow}` : undefined,
                    }}
                  />
                </div>
              </div>
            );
          })}
        </div>

        <div
          className="text-[11px] text-center leading-tight"
          style={{ color: cssVars['--ht-text-muted'] }}
        >
          {insight ? (
            <>
              <span
                data-testid="health-activity-insight"
                className="font-semibold"
                style={{ color: cssVars['--ht-accent'] }}
              >
                {insight.headline}
              </span>
              <span className="block">{insight.detail}</span>
            </>
          ) : (
            /* No insight is not an empty box: say what is missing and why, rather
               than rendering a panel that just looks broken. */
            <span data-testid="health-activity-no-insight">
              {steps == null || steps === 0
                ? 'Nothing recorded yet. Walk a little and this fills in.'
                : 'Not enough history yet for a fair comparison.'}
            </span>
          )}
        </div>
      </div>
    </WidgetCard>
  );
};

export default HealthActivityWidget;
