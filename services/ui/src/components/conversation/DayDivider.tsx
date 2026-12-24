import { dayLabel } from '../chat/chatModel';
import type { ConversationLook } from './looks';

/** The day a run of messages was sent: "Today", "Yesterday", a weekday or a date. `timestamp` is in seconds. */
export default function DayDivider({ timestamp, look }: { timestamp: number; look: ConversationLook }) {
  return (
    <div className="my-3 flex justify-center" role="separator">
      <span className={`rounded-full px-3 py-1 text-xs font-medium ${look.day}`}>{dayLabel(timestamp)}</span>
    </div>
  );
}
