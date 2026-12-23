/**
 * Colours that carry a meaning, the same in every site theme.
 *
 * The site themes repaint Tailwind's named colours (rose, emerald, ...) in their own accent, so a
 * red SOS or a green "online" dot written as bg-rose-600 or bg-emerald-400 turns purple. These are
 * plain values on purpose. Use them only where the colour itself tells the person something.
 */

/** Ends or stops something, or calls for help. */
export const STOP_SOLID = 'bg-[#e11d48] hover:bg-[#be123c] text-[#fff]';
/** Answers or starts a call. White is `#fff` on purpose: a light theme repaints `text-white` and six-digit whites dark. */
export const GO_SOLID = 'bg-[#047857] hover:bg-[#065f46] text-[#fff]';
/** Someone is online right now. */
export const ONLINE_DOT = 'bg-[#34d399]';
