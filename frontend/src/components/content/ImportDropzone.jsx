import { useRef, useState } from 'react';
import { FileUp } from 'lucide-react';
import { ACCEPT } from '../../lib/importFile';

// M2-5: drop a deck here or choose one (FR2.5.1). The whole area is a drop
// target; the button opens the file picker, so it works without a mouse.
export default function ImportDropzone({ onFile, disabled = false, describedBy }) {
  const input = useRef(null);
  const [over, setOver] = useState(false);

  const take = (files) => {
    if (!disabled && files?.length) onFile(files[0]);
  };

  return (
    <div
      className={`dropzone ${over ? 'over' : ''}`}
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
      <FileUp size={32} aria-hidden="true" className="dropzone-icon" />
      <p className="dropzone-title">Drag your PowerPoint file here</p>
      <p className="small muted">.pptx or .ppt, up to 25 MB and 60 slides</p>
      <button type="button" className="btn btn-primary" onClick={() => input.current?.click()} disabled={disabled}
        aria-describedby={describedBy}>
        Choose a file
      </button>
      <input ref={input} type="file" accept={ACCEPT} className="sr-only" tabIndex={-1} aria-hidden="true"
        onChange={(e) => {
          take(e.target.files);
          e.target.value = ''; // choosing the same file again still fires
        }} />
    </div>
  );
}
