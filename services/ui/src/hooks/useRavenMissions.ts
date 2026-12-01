import { useQuery } from '@tanstack/react-query';
import { api } from '../services/api';
import { MISSION_ACTIVE } from '../lib/missionLog';
import type { RavenMission } from '../services/api';

export function useRavenMissions() {
  return useQuery<RavenMission[]>({
    queryKey: ['raven-missions'],
    queryFn: () => api.getUserMissions(),
    refetchInterval: 30000,
    // The worker marks a running mission "executing"; the shared list keeps
    // that and the queued/paused states from being filtered out twice.
    select: (missions) => missions.filter((m) => MISSION_ACTIVE.includes(m.status)),
  });
}