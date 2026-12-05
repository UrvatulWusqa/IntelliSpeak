import { useState } from 'react';
import { CircleAlert, LoaderCircle, RefreshCw } from 'lucide-react';
import { apiPost } from '../../lib/api';
import { errorMessage } from '../../lib/errorMessages';

// Slide images for an imported deck (FR2.5.7): a note while they are being
// made, and Retry if that failed. Nothing when they are done or LibreOffice
// isn't installed (render_status unavailable).
export default function RenderStatus({ presentation, onRetried }) {
  const [retrying, setRetrying] = useState(false);
  const [error, setError] = useState('');
  const status = presentation.render_status;

  if (status === 'pending' || status === 'rendering') {
    return (
      <p className="small muted render-status" role="status">
        <LoaderCircle size={16} aria-hidden="true" className="spin" /> Making slide images…
      </p>
    );
  }
  if (status !== 'failed') return null;

  const retry = async () => {
    setRetrying(true);
    setError('');
    try {
      await apiPost(`/api/content/presentations/${presentation.id}/images/retry`);
      onRetried?.();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setRetrying(false);
    }
  };

  return (
    <p className="small render-status render-failed" role="status">
      <CircleAlert size={16} aria-hidden="true" /> Slide images couldn’t be made ·{' '}
      <button type="button" className="link-button" onClick={retry} disabled={retrying}>
        <RefreshCw size={14} aria-hidden="true" className={retrying ? 'spin' : undefined} /> {retrying ? 'Retrying…' : 'Retry'}
      </button>
      {error && <span className="render-error"> {error}</span>}
    </p>
  );
}
