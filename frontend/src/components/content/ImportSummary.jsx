import { useId, useState } from 'react';
import { ChevronDown, CircleCheck } from 'lucide-react';
import { countsLine } from '../../lib/importFile';

// M2-5: the file that was read, its counts, Replace, and a folded preview of
// the text we found (FR2.5.3, FR2.5.5).
export default function ImportSummary({ name, result, onReplace, replacing = false, disabled = false }) {
  const [open, setOpen] = useState(false);
  const previewId = useId();
  const more = result.slide_count - result.preview.length;

  return (
    <section className="card import-summary" aria-label="Your file">
      <div className="import-file">
        <CircleCheck size={22} aria-hidden="true" className="import-ok" />
        <div className="import-file-text">
          <p className="import-file-name">{name}</p>
          <p className="small muted">
            {countsLine(result)}
            {result.converted && ' · converted from .ppt'}
          </p>
        </div>
        <button type="button" className="link-button" onClick={onReplace} disabled={replacing || disabled}>
          {replacing ? 'Removing…' : 'Replace'}
        </button>
      </div>
      <button type="button" className="link-button disclosure-toggle import-preview-toggle" aria-expanded={open}
        aria-controls={previewId} onClick={() => setOpen((o) => !o)}>
        {open ? 'Hide the text we found' : 'Preview the text we found'}
        <ChevronDown size={16} aria-hidden="true" className={open ? 'flip' : undefined} />
      </button>
      {open && (
        <ol id={previewId} className="import-preview">
          {result.preview.map((s) => {
            const blocks = s.blocks || [];
            return (
              <li key={s.position}>
                <span className="import-preview-num">{s.position}</span>
                <div className="import-preview-slide">
                  {s.kicker && <p className="import-preview-kicker">{s.kicker}</p>}
                  <p className="import-preview-title">{s.title || 'No title'}</p>
                  {blocks.length > 0 ? (
                    <ul className="import-preview-blocks">
                      {blocks.map((block, i) => <li key={i} className="small">{block}</li>)}
                      {s.more_blocks > 0 && <li className="small muted">…and {s.more_blocks} more</li>}
                    </ul>
                  ) : <p className="small muted">No other text</p>}
                </div>
              </li>
            );
          })}
          {more > 0 && (
            <li className="small muted import-preview-more">…and {more} more {more === 1 ? 'slide' : 'slides'}</li>
          )}
        </ol>
      )}
    </section>
  );
}
