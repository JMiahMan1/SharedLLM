import { useParams } from 'react-router-dom';
import StepsDetail from './StepsDetail';
import SleepDetail from './SleepDetail';
import RingsDetail from './RingsDetail';
import ActiveMinutesDetail from './ActiveMinutesDetail';
import NutritionDetail from './NutritionDetail';
import WaterDetail from './WaterDetail';
import FastingDetail from './FastingDetail';
import CycleDetail from './CycleDetail';
import ScreenTimeDetail from './ScreenTimeDetail';
import FamilyChallengeDetail from './FamilyChallengeDetail';
import NotFound from '../../pages/NotFound';

/**
 * Routes a `/fitness/:metric` URL to the matching metric detail page.
 *
 * The dashboard cards now open these routes instead of switching tabs, so a
 * tapped card opens a full-screen detail page with its own chart, stats and
 * event timeline. Browser back works naturally because each detail page is its
 * own route.
 */
const DETAIL_PAGES: Record<string, React.ComponentType> = {
  steps: StepsDetail,
  sleep: SleepDetail,
  rings: RingsDetail,
  active_minutes: ActiveMinutesDetail,
  nutrition: NutritionDetail,
  water: WaterDetail,
  fasting: FastingDetail,
  cycle: CycleDetail,
  screen_time: ScreenTimeDetail,
  family_challenge: FamilyChallengeDetail,
};

export default function HealthMetricDetail() {
  const { metric } = useParams<{ metric: string }>();
  const Page = DETAIL_PAGES[metric ?? ''];
  if (!Page) return <NotFound />;
  return <Page />;
}
