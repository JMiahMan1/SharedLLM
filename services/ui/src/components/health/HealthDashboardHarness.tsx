import DashboardGrid from './DashboardGrid';
import RingsCard from './RingsCard';
import StepsCard from './StepsCard';
import type { HealthDashboardCardKey, HealthDashboardItem, HealthProfile } from '../../types/api';

interface Props {
  /** Pass a profile to render without a fetch, as a story does. */
  profile?: HealthProfile | null;
  /** Where a card would take the person. The real page wires this to its tabs. */
  onOpenCard?: (key: HealthDashboardCardKey) => void;
  onSave?: (layout: HealthDashboardItem[]) => Promise<unknown> | void;
}

/**
 * The dashboard as job A can render it today.
 *
 * This is the story/test surface for the new dashboard, deliberately not a
 * route: the Health page still shows its current Today tab until every card
 * from the design exists. Adding a card to the map is the only change a later
 * phase needs here.
 */
export default function HealthDashboardHarness({ profile, onOpenCard, onSave }: Props) {
  return (
    <div className="p-4" data-testid="health-dashboard-harness">
      <DashboardGrid
        profile={profile}
        onSave={onSave}
        cards={{
          rings: <RingsCard onOpen={onOpenCard ? () => onOpenCard('rings') : undefined} />,
          steps: <StepsCard onOpen={onOpenCard ? () => onOpenCard('steps') : undefined} />,
        }}
      />
    </div>
  );
}
