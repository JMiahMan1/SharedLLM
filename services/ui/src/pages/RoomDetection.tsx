import { Link } from 'react-router-dom';
import { Bluetooth, House, MapPinned } from 'lucide-react';
import RoomMapPanel from '../components/devices/RoomMapPanel';
import VacuumRoomMapPanel from '../components/devices/VacuumRoomMapPanel';
import PageHeader, { HEADER_ACTION } from '../components/ui/PageHeader';

export default function RoomDetection() {
  return (
    <div className="mx-auto w-full max-w-7xl space-y-4 pb-24" data-testid="room-detection-page">
      <PageHeader
        icon={Bluetooth}
        tone="text-sky-400"
        title="Room detection"
        subtitle="Bluetooth room mapping for phones and tags: walk each room while the hub listens, then it places people where they are."
        actions={(
          <nav className="flex flex-wrap gap-2" aria-label="Related pages">
            <Link to="/rooms" className={HEADER_ACTION}><House size={14} aria-hidden />Rooms</Link>
            <Link to="/devices#devices-rooms" className={HEADER_ACTION}><MapPinned size={14} aria-hidden />Devices &amp; rooms</Link>
          </nav>
        )}
      />
      <RoomMapPanel />
      <VacuumRoomMapPanel />
    </div>
  );
}
