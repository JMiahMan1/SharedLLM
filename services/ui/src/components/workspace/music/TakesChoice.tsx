/** How often the voices say each line; the best one is kept. */
export default function TakesChoice({ value, onChange }: { value: number; onChange: (takes: number) => void }) {
  return (
    <label className="block text-sm text-slate-300">
      Care
      <select value={value} onChange={(event) => onChange(Number(event.target.value))} className="glass-input mt-1 min-h-11 w-full min-w-0 px-3 py-2 text-base">
        <option value={1}>Quick: every line once</option>
        <option value={3}>Good: best of three</option>
        <option value={5}>Best of five, takes longest</option>
      </select>
      <span className="mt-1 block text-slate-400">Each line is listened to, and the one that is clearest and sounds most like the person is used.</span>
    </label>
  );
}
