import { useEffect, useState } from 'react';
import { CircleCheck, Film, LoaderCircle } from 'lucide-react';
import { formatDuration, formatSize } from '../../lib/media/recordingFile';

// The chosen file (M7): a still from the video, its name, length and size.
// The still comes from the browser's own <video>; if it can't show this format
// (some MOV files), a film icon stands in.
export default function RecordingFileCard({ file, info, checking = false, onReplace, disabled = false }) {
  const [src, setSrc] = useState(null);
  const [still, setStill] = useState(true);

  useEffect(() => {
    const url = URL.createObjectURL(file);
    setSrc(url);
    setStill(true);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  return (
    <section className="card recording-file" aria-label="Chosen video">
      <div className="recording-thumb">
        {src && still ? (
          <video src={`${src}#t=0.5`} muted playsInline preload="metadata" aria-hidden="true" tabIndex={-1}
            onError={() => setStill(false)} />
        ) : (
          <Film size={28} aria-hidden="true" />
        )}
      </div>
      <div className="recording-file-text">
        <p className="import-file-name">{file.name}</p>
        <p className="small muted">
          {checking && <><LoaderCircle size={14} aria-hidden="true" className="spin" /> Checking the video…</>}
          {!checking && info && (
            <>
              <CircleCheck size={14} aria-hidden="true" className="import-ok" />{' '}
              {formatDuration(info.duration)} · {formatSize(file.size)}
              {!info.canCompress && ' · uploaded as it is'}
            </>
          )}
        </p>
      </div>
      {onReplace && (
        <button type="button" className="link-button" onClick={onReplace} disabled={disabled}>
          Choose another
        </button>
      )}
    </section>
  );
}
