import { useQuery } from "@tanstack/react-query";
import { api } from "../../services/api";

/** The "on the way" line for a member card: where the person is heading
 * (home, or another saved place), and about how many minutes. It is polled
 * every minute while the member is moving, because the backend caches
 * the decision for a minute; nothing is shown when the person is not on
 * the way to any place (``heading_to`` is null). */
export default function MemberHeading({
  username,
  isMoving,
}: {
  username: string;
  isMoving: boolean;
}) {
  const query = useQuery({
    queryKey: ["heading", username],
    queryFn: () => api.getHeading(username),
    enabled: isMoving,
    retry: false,
    refetchInterval: 60_000,
  });
  const target = query.data?.heading_to;
  if (!target || typeof query.data?.eta_s !== "number") {
    return null;
  }
  const mins = Math.max(1, Math.round(query.data.eta_s / 60));
  const where = target.name.trim().toLowerCase() === "home" ? "home" : `to ${target.name}`;
  return (
    <span
      data-testid="member-heading"
      className="text-xs text-emerald-300"
    >
      Heading {where}, about {mins} min
    </span>
  );
}
