import { Link, useLocation } from 'react-router-dom';
import { LoaderCircle } from 'lucide-react';
import useRecordingUpload from '../../hooks/useRecordingUpload';
import { ACTIVE } from '../../lib/media/uploadController';
import { STAGE_LABELS } from '../../lib/media/uploadMessages';

// Top bar: an upload still running after the user left the Upload page (FR4.1.8).
export default function UploadIndicator() {
  const { pathname } = useLocation();
  const [upload] = useRecordingUpload();
  if (!ACTIVE.has(upload.status) || pathname === '/upload') return null;
  const pct = upload.progress == null ? '' : ` ${Math.round(upload.progress * 100)}%`;
  return (
    <Link to="/upload" className="cooldown-pill upload-pill" aria-live="polite">
      <LoaderCircle size={15} aria-hidden="true" className="spin" />
      <span>{STAGE_LABELS[upload.status]}{pct}</span>
    </Link>
  );
}
