import { useRef, useState } from 'react';
import { Upload } from 'lucide-react';
import { ACCEPT } from '../../lib/media/recordingFile';

// M7 drop area (FR4.1.1): drop a video or choose one. The button opens the file
// picker, so it works without a mouse.
export default function UploadDropzone({ onFile, disabled = false, describedBy }) {
  const input = useRef(null);
  const [over, setOver] = useState(false);

  const take = (files) => {
    if (!disabled && files?.length) onFile(files[0]);
  };

  return (
    <div
      className={`dropzone upload-dropzone ${over ? 'over' : ''}`}
      onDragOver={(e) => {
        e.preventDefault();
        if (!disabled) setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        take(e.dataTransfer.files);
      }}
    >
      <span className="upload-dropzone-icon"><Upload size={26} aria-hidden="true" /></span>
      <p className="dropzone-title">Drop your presentation video here</p>
      <p className="small muted">MP4, MOV or WebM · up to 10 minutes</p>
      <button type="button" className="btn btn-primary" onClick={() => input.current?.click()} disabled={disabled}
        aria-describedby={describedBy}>
        Choose a video
      </button>
      <input ref={input} type="file" accept={ACCEPT} className="sr-only" tabIndex={-1} aria-hidden="true"
        data-testid="upload-input"
        onChange={(e) => {
          take(e.target.files);
          e.target.value = ''; // choosing the same file again still fires
        }} />
    </div>
  );
}
