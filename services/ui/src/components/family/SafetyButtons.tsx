import { useState } from 'react';
import { Loader2, MapPinCheck, Navigation, Siren } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../services/api';
import { errorText } from '../../lib/errorText';
import Modal from '../ui/Modal';
import { freshPosition } from '../../lib/freshPosition';
import { useThisDeviceNoun } from '../../hooks/useDeviceNoun';

/**
 * "On my way", "I'm here" and SOS, on the family hub and Wander.
 *
 * On my way tells everyone else you are heading home, with the drive time by
 * road when the server has your position. Check in tells them where you are
 * now, the place named. SOS is an urgent notice with where you are that
 * nobody can switch off, so it always asks first. Both ask the phone for its
 * position as they are sent (an SOS gives up after a few seconds and uses the
 * last known one rather than wait). The
 * server takes one SOS a minute and one On my way every five minutes per
 * person; sooner, it answers 429 with when it can be sent again, shown as is.
 */
/** The server's answer to a repeat within its cooldown (429). */
function isTooSoon(err: unknown): boolean {
  return (err as { response?: { status?: number } })?.response?.status === 429;
}

export default function SafetyButtons({ fill = false, compact = false }: { fill?: boolean; compact?: boolean }) {
  const device = useThisDeviceNoun();
  const [busy, setBusy] = useState<'way' | 'sos' | 'here' | null>(null);
  const [confirming, setConfirming] = useState(false);

  const onMyWay = async () => {
    setBusy('way');
    try {
      const res = await api.sendOnMyWay();
      const minutes = res.eta_s ? Math.max(1, Math.round(res.eta_s / 60)) : null;
      toast.success(minutes ? `Family told: home in about ${minutes} min` : 'Family told you are on the way');
    } catch (err) {
      if (isTooSoon(err)) toast(errorText(err));
      else toast.error(errorText(err, 'Could not tell the family'));
    } finally {
      setBusy(null);
    }
  };

  const checkIn = async () => {
    setBusy('here');
    try {
      const position = await freshPosition();
      if (!position) {
        toast.error(`Your ${device} could not tell where you are. Check that location is on.`);
        return;
      }
      const res = await api.checkIn(position);
      toast.success(res.place ? `Checked in at ${res.place}` : 'Checked in');
    } catch (err) {
      if (isTooSoon(err)) toast(errorText(err));
      else toast.error(errorText(err, 'Could not check in'));
    } finally {
      setBusy(null);
    }
  };

  const sendSos = async () => {
    setBusy('sos');
    try {
      const res = await api.sendSos(await freshPosition(6000));
      setConfirming(false);
      toast.success(
        res.located ? `SOS sent to ${res.sent} with your location` : `SOS sent to ${res.sent}. Your location is not known.`,
      );
    } catch (err) {
      if (isTooSoon(err)) {
        // The last SOS already went out; this one was not needed.
        setConfirming(false);
        toast(errorText(err));
      } else {
        toast.error(errorText(err, 'The SOS did not go out. Call someone.'));
      }
    } finally {
      setBusy(null);
    }
  };

  return (
    // ``fill``: on a phone the three share one full-width row, evenly (Wander).
    <div
      className={fill ? 'grid w-full min-w-0 grid-cols-3 gap-2 sm:flex sm:w-auto sm:flex-wrap sm:items-center' : `flex min-w-0 items-center ${compact ? 'gap-1.5' : 'flex-wrap gap-2'}`}
      data-testid="family-safety"
    >
      <button
        type="button"
        onClick={onMyWay}
        disabled={busy !== null}
        aria-label="On my way"
        className={`flex min-h-11 min-w-0 items-center justify-center gap-1 whitespace-nowrap rounded-full border border-white/10 bg-slate-900/80 font-medium text-slate-200 hover:border-purple-400/40 disabled:opacity-50 ${compact ? 'h-10 w-10 px-0 sm:w-auto sm:px-3 sm:text-[13px]' : 'px-2 text-[13px] sm:gap-1.5 sm:px-3'}`}
      >
        {busy === 'way' ? <Loader2 size={14} className="shrink-0 animate-spin" /> : <Navigation size={14} className="shrink-0" />}
        <span className={compact ? 'hidden sm:inline' : ''}>On my way</span>
      </button>
      <button
        type="button"
        onClick={checkIn}
        disabled={busy !== null}
        aria-label="Check in"
        className={`flex min-h-11 min-w-0 items-center justify-center gap-1 whitespace-nowrap rounded-full border border-white/10 bg-slate-900/80 font-medium text-slate-200 hover:border-purple-400/40 disabled:opacity-50 ${compact ? 'h-10 w-10 px-0 sm:w-auto sm:px-3 sm:text-[13px]' : 'px-2 text-[13px] sm:gap-1.5 sm:px-3'}`}
      >
        {busy === 'here' ? <Loader2 size={14} className="shrink-0 animate-spin" /> : <MapPinCheck size={14} className="shrink-0" />}
        <span className={compact ? 'hidden sm:inline' : ''}>Check in</span>
      </button>
      {/* SOS is the one emergency control on the page, so it does not look like
          the everyday buttons beside it: solid red, a red outline, and a gap
          wide enough that a thumb reaching for "Check in" cannot land on it. */}
      <button
        type="button"
        onClick={() => setConfirming(true)}
        disabled={busy !== null}
        aria-label="SOS"
        className={`ms-4 flex min-h-11 min-w-11 items-center justify-center gap-1.5 rounded-full border-2 border-rose-400/70 bg-rose-600 font-bold text-white shadow-[0_0_0_3px_rgba(225,29,72,0.25),0_4px_12px_rgba(225,29,72,0.3)] hover:bg-rose-500 active:bg-rose-700 disabled:opacity-50 transition-shadow ${compact ? 'px-2.5 text-[12px] sm:px-3 sm:text-[13px]' : 'px-3 text-[13px]'}`}
      >
        <Siren size={14} className="shrink-0" /> SOS
      </button>
      <Modal isOpen={confirming} onClose={() => busy === null && setConfirming(false)} title="Send an SOS?" size="sm">
        <p className="text-sm text-slate-300">
          Everyone else in the family gets an urgent alert with where you are, even if they turned family alerts
          off.
        </p>
        <div className="mt-5 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <button
            type="button"
            onClick={() => setConfirming(false)}
            disabled={busy !== null}
            className="min-h-11 rounded-xl border border-white/10 px-4 text-sm text-slate-200 hover:bg-white/5"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={sendSos}
            disabled={busy !== null}
            className="flex min-h-11 items-center justify-center gap-2 rounded-xl bg-rose-600 px-4 text-sm font-bold text-white hover:bg-rose-500 disabled:opacity-60"
          >
            {busy === 'sos' ? <Loader2 size={16} className="animate-spin" /> : <Siren size={16} />} Send SOS
          </button>
        </div>
      </Modal>
    </div>
  );
}
