import { useQuery } from '@tanstack/react-query';
import { CloudUpload } from 'lucide-react';
import { Link } from 'react-router-dom';
import PhotoBackup, { photoBackupAvailable } from '../../plugins/photoBackup';

/** In the Android app: the way to the phone's photo backup, until it is on. */
export default function BackupLink() {
  const { data } = useQuery({ queryKey: ['photo-backup'], queryFn: () => PhotoBackup.getState(), enabled: photoBackupAvailable() });
  if (!data || data.enabled) return null;
  return (
    <Link to="/settings#photo-backup" className="flex min-h-11 items-center gap-2 rounded-xl bg-white/10 px-4 text-sm font-semibold text-white hover:bg-white/15" data-testid="photo-backup-link">
      <CloudUpload size={16} className="shrink-0" aria-hidden /> Back up this phone
    </Link>
  );
}
