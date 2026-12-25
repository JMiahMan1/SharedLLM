import { useMemo, useState, type ReactNode } from 'react';
import { useSearchParams, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { HeartPulse } from 'lucide-react';
import HealthTabs, { type HealthTab } from '../components/health/HealthTabs';
import DashboardGrid from '../components/health/DashboardGrid';
import TodayHeader from '../components/health/TodayHeader';
import ReadinessCard from '../components/health/ReadinessCard';
import RingsCard from '../components/health/RingsCard';
import StepsCard from '../components/health/StepsCard';
import ActiveMinutesCard from '../components/health/ActiveMinutesMetricCard';
import SleepCard from '../components/health/SleepCard';
import NutritionCard from '../components/health/NutritionCard';
import WaterCard from '../components/health/WaterCard';
import CycleCard from '../components/health/CycleCard';
import ScreenTimeCard from '../components/health/ScreenTimeCard';
import SharedWithYouCard from '../components/health/SharedWithYouCard';
import DigitalWellbeingCard from '../components/health/DigitalWellbeingCard';
import HealthSleep from '../components/health/HealthSleep';
import HealthNutrition from '../components/health/HealthNutrition';
import HealthProfilePanel from '../components/health/HealthProfilePanel';
import HealthCycle from '../components/health/HealthCycle';
import WeeklyDigestCard from '../components/health/WeeklyDigestCard';
import FamilyChallengeCard from '../components/health/FamilyChallengeCard';
import FastingCard from '../components/health/FastingCard';
import StreaksCard from '../components/health/StreaksCard';
import MicroLessonCard from '../components/health/MicroLessonCard';
import CoachCard from '../components/health/CoachCard';
import JarvisUseCard from '../components/health/JarvisUseCard';
import CheersCard from '../components/health/CheersCard';
import HealthConnectCard from '../components/health/HealthConnectCard';
import ClinicianSummaryCard from '../components/health/ClinicianSummaryCard';
import MealsCard from '../components/health/MealsCard';
import GuardianLink from '../components/guardian/GuardianLink';
import HealthFitness from './HealthFitness';
import { api } from '../services/api';
import { localDay } from '../lib/healthHub';
import { isKidMode, metricOn } from '../lib/healthSwitches';
import { errorText } from '../lib/errorText';
import type { HealthDashboardCardKey, HealthMetricSwitch } from '../types/api';

/**
 * The Health hub.
 *
 * Today is the dashboard: one card per signal, reorderable and hideable, with
 * the detail views still on their own tabs until the redesign's detail pages
 * land. Fitness is the existing steps and workouts page, unchanged in
 * behaviour and simply hosted under a tab instead of a second route.
 */
const Health = () => {
  // A notice opens a tab directly (`/fitness?tab=fitness` for a step goal).
  const [searchParams] = useSearchParams();
  const [tab, setTab] = useState<HealthTab>(() => {
    const asked = searchParams.get('tab');
    return (['today', 'fitness', 'sleep', 'nutrition', 'health'] as const).find((t) => t === asked) ?? 'today';
  });
  const day = useMemo(() => localDay(), []);
  const navigate = useNavigate();
  // The per-metric switches (Health > Health > Cards). A card the person
  // turned off is not rendered at all; while the profile loads, none are.
  const profileQuery = useQuery({ queryKey: ['health-profile'], queryFn: () => api.getHealthProfile() });
  const familyQuery = useQuery({
    queryKey: ['health-family', day],
    queryFn: () => api.getHealthFamily(day),
    staleTime: 120_000,
  });
  const on = (key: HealthMetricSwitch) => metricOn(profileQuery.data, key);
  const kid = isKidMode(profileQuery.data);

  const cards: Partial<Record<HealthDashboardCardKey, ReactNode>> = {
    rings: <RingsCard onOpen={() => navigate('/fitness/rings')} />,
    steps: on('steps') ? <StepsCard onOpen={() => navigate('/fitness/steps')} /> : undefined,
    active_minutes: on('active_minutes') ? <ActiveMinutesCard onOpen={() => navigate('/fitness/active_minutes')} /> : undefined,
    sleep: on('sleep') ? <SleepCard onOpen={() => navigate('/fitness/sleep')} /> : undefined,
    nutrition: on('nutrition') ? <NutritionCard onOpen={() => navigate('/fitness/nutrition')} /> : undefined,
    water: on('water') ? <WaterCard onOpen={() => navigate('/fitness/water')} /> : undefined,
    fasting: on('fasting') ? <FastingCard onOpen={() => navigate('/fitness/fasting')} /> : undefined,
    cycle: <CycleCard onOpen={() => navigate('/cycle')} />,
    screen_time: <ScreenTimeCard onOpen={() => navigate('/fitness/screen_time')} />,
    family_challenge: on('family_challenge') ? <FamilyChallengeCard onOpen={() => navigate('/fitness/family_challenge')} /> : undefined,
    shared_with_you: familyQuery.data?.people?.length ? (
      <SharedWithYouCard
        people={familyQuery.data.people}
        error={familyQuery.isError ? errorText(familyQuery.error, 'Could not load what your family shared') : null}
        onRetry={() => void familyQuery.refetch()}
      />
    ) : undefined,
    digital_wellbeing: <DigitalWellbeingCard />,
    cheers: on('cheers') ? <CheersCard /> : undefined,
    coach: on('coach') ? <CoachCard /> : undefined,
    lessons: on('lessons') ? <MicroLessonCard /> : undefined,
    weekly_digest: on('weekly_digest') ? <WeeklyDigestCard /> : undefined,
    jarvis_use: on('jarvis_use') ? <JarvisUseCard /> : undefined,
    streaks: on('streaks') ? <StreaksCard /> : undefined,
  };

  if (on('readiness') || on('checkin')) {
    cards.readiness = <ReadinessCard showReadiness={on('readiness')} showCheckin={on('checkin')} />;
  }

  return (
    <div className="mx-auto w-full min-w-0 max-w-6xl space-y-3 px-1 pb-12 sm:space-y-4 sm:px-0" data-testid="health-page">
      <header className="glass-panel rounded-2xl border border-white/10 p-4 sm:p-6">
        <div className="flex items-center gap-3 sm:gap-4">
          <div className="shrink-0 rounded-xl border border-purple-500/20 bg-purple-500/10 p-2.5 sm:p-3">
            <HeartPulse size={26} className="text-purple-400" />
          </div>
          <div className="min-w-0 flex-1">
            <h1 className="text-2xl font-bold tracking-tight text-white sm:text-3xl">Health</h1>
            <p className="mt-1 max-w-2xl text-xs text-slate-400 sm:text-sm">
              Readiness, sleep, food and the activity your phone records, arranged the way you check them.
            </p>
          </div>
        </div>
      </header>

      <HealthTabs value={tab} onChange={setTab} />

      <div
        role="tabpanel"
        id={`health-panel-${tab}`}
        aria-labelledby={`health-tab-${tab}`}
        className="pt-1"
      >
        {tab === 'today' && (
          <div className="space-y-3 sm:space-y-4">
            <TodayHeader onNavigate={setTab} />
            <DashboardGrid cards={cards} profile={profileQuery.data} />
            {on('nutrition') && <MealsCard kid={kid} />}
            {/* Digital wellbeing is now a card. The guarding side (screen time,
                asking a parent, phone protection, I need to talk) stays on the
                family guardian page, reached from this link. */}
            <GuardianLink />
          </div>
        )}
        {tab === 'fitness' && <HealthFitness />}
        {tab === 'sleep' && <HealthSleep />}
        {tab === 'nutrition' && <HealthNutrition onNavigate={setTab} />}
        {tab === 'health' && (
          <div className="space-y-3 sm:space-y-4">
            <HealthProfilePanel />
            {/* Android only: sleep, heart and weight from a watch or scale. */}
            <HealthConnectCard />
            {/* Opt-in, private, and hidden entirely for a male profile. */}
            <HealthCycle />
            <ClinicianSummaryCard />
          </div>
        )}
      </div>
    </div>
  );
};

export default Health;
