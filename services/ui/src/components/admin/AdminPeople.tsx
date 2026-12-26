const PERSON_STATS_QUERY_KEY = ['admin-person-stats', 'all'];

export default function AdminPeople() {
  const location = useLocation();
  const chosen = personFromPath(location.pathname) || null;
  const { data, isLoading, isError, refetch } = useQuery<AdminPersonStats>({
    queryKey: PERSON_STATS_QUERY_KEY,
    queryFn: (username: string) => api.getAdminPersonStats(username),
    staleTime: 5 * 60_000,
    retry: false,
    keepUnmounted: true,
  });

  if (isLoading) return <CardSkeletons count={6} label="Loading" className="grid gap-3 md:grid-cols-2" height="h-48" />;
  if (isError) return <ErrorRetry title="These stats could not be loaded" detail="Jarvis is not answering just now." onRetry={() => void refetch()} />;
  if (!data) return <p className="text-sm text-slate-400">No person selected yet.</p>;

  const { person, sections } = data;
  const name = data.person.display_name || username;
  const s = data.sections;
  const who = { username, name, own: false };

  return (
    <section className="space-y-4" data-testid="admin-people">
      <div className="space-y-4" data-testid="admin-people-stats">
        <div className="glass-panel rounded-2xl p-5">
          <h2 className="text-base font-semibold text-white">Stats for {name}</h2>
          <p className="text-xs text-slate-400">How Jarvis is working for {name}, and how they are doing.</p>
          {data.sections?.length > 0 ? (
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              {data.sections.map((section) => (
                <section key={section.section} className="border-t border-white/5 text-slate-200 p-3">
                  <h3 className="text-xs font-semibold text-white">{section.name}</h3>
                  <p className="text-xs text-slate-400">{section.value}</p>
                </section>
              ))}
            </div>
          } else {
            <p className="text-xs text-slate-400">No stats available for {data?.person?.display_name || 'this person'}.</p>
          }
        </div>
      </div>
    </section>
  );
}