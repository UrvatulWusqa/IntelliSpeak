import { useEffect, useRef } from 'react';
import { X } from 'lucide-react';
import { formatClock } from '../../lib/report';

// The recording panel (FR4.6.5): opened by the first play, then each play
// seeks there and starts. A refreshed link keeps the place and play state.
export default function RecordingPlayer({ link, seek, onClose }) {
  const media = useRef(null);
  const resume = useRef(null);

  // A new link (refresh before expiry): carry on from the same moment.
  useEffect(() => {
    const el = media.current;
    if (!el || !resume.current) return;
    const { time, paused } = resume.current;
    const restore = () => {
      el.currentTime = time;
      if (!paused) el.play().catch(() => {});
    };
    if (el.readyState >= 1) restore();
    else el.addEventListener('loadedmetadata', restore, { once: true });
  }, [link.url]);

  useEffect(() => {
    const el = media.current;
    if (!el || !seek) return undefined;
    const go = () => {
      el.currentTime = seek.time;
      el.play().catch(() => {}); // the user can still press play
    };
    if (el.readyState >= 1) go();
    else el.addEventListener('loadedmetadata', go, { once: true });
    return () => el.removeEventListener('loadedmetadata', go);
  }, [seek]);

  const remember = () => {
    const el = media.current;
    if (el) resume.current = { time: el.currentTime, paused: el.paused };
  };
  const Tag = link.kind === 'audio' ? 'audio' : 'video';
  return (
    <section className={`recording-player ${link.kind}`} aria-label="Recording">
      <div className="row-between tight">
        <span className="small muted">
          {link.kind === 'audio' ? 'Audio only: the video wasn’t stored.' : 'Your recording'}
          {seek && <> · from {formatClock(seek.time)}</>}
        </span>
        <button type="button" className="icon-button" onClick={onClose} aria-label="Close recording">
          <X size={16} aria-hidden="true" />
        </button>
      </div>
      <Tag ref={media} src={link.url} controls preload="metadata" playsInline onTimeUpdate={remember} onPause={remember}>
        Your browser can’t play this recording.
      </Tag>
    </section>
  );
}
