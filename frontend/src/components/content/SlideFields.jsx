import LinesField from './LinesField';
import TalkingPoints from './TalkingPoints';
import { estSeconds, formatSlideTime, wordCount } from '../../lib/timing';
import { LIMITS } from '../../lib/slideLayouts';

const TITLE_MAX = 150;

// Title, on-slide bullets, script and teleprompter points of one slide
// (FR2.3.2 to FR2.3.4). Every change goes straight to onChange(field, value);
// the page saves it through the autosaver. `fixed` is an imported slide: its
// title and text come from the speaker's file and show read-only, because the
// preview and the export keep the original slide.
export default function SlideFields({ slide, fieldsKey, onChange, scriptRef, onScriptSelect, pointsActions = {}, fixed = false }) {
  const words = wordCount(slide.script);
  const onSlide = !slide.layout || slide.layout === 'points';
  return (
    <div className="slide-fields">
      {fixed ? <FromFile slide={slide} /> : (
        <>
          <div className="field">
            <label htmlFor="slide-title">Slide title</label>
            <input id="slide-title" className="slide-title-input" value={slide.title} maxLength={TITLE_MAX}
              onChange={(e) => onChange('title', e.target.value)} />
          </div>

          <LinesField key={`bullets-${fieldsKey}`} id="slide-bullets" label={onSlide ? 'On the slide' : 'Summary'}
            value={slide.bullets} maxLines={5} maxLength={LIMITS.bullet} rows={4}
            hint={onSlide ? 'One point per line, up to 5.' : 'One point per line. This layout shows the fields above instead; switching to Numbered points shows these.'}
            onChange={(bullets) => onChange('bullets', bullets)} />
        </>
      )}

      <div className="field">
        <div className="field-label-row">
          <label htmlFor="slide-script">What you will say</label>
          <span className="small muted" aria-live="polite">
            {words} {words === 1 ? 'word' : 'words'} · {formatSlideTime(estSeconds(words))}
          </span>
        </div>
        <textarea id="slide-script" className="script-input" rows={10} value={slide.script} ref={scriptRef}
          onChange={(e) => { onChange('script', e.target.value); onScriptSelect?.(); }}
          onSelect={onScriptSelect} onMouseUp={onScriptSelect} onKeyUp={onScriptSelect} />
      </div>

      <TalkingPoints key={`points-${slide.id}`} points={slide.talking_points} stale={slide.points_stale}
        onChange={(list) => onChange('talking_points', list)} {...pointsActions} />
    </div>
  );
}

function FromFile({ slide }) {
  const lines = (slide.bullets || []).filter((line) => line.trim());
  return (
    <section className="from-file" aria-labelledby="from-file-heading">
      <h3 id="from-file-heading" className="field-label">From your file</h3>
      <p className="from-file-title">{slide.title || <span className="muted">No title</span>}</p>
      {lines.length > 0 ? (
        <ul className="from-file-lines">
          {lines.map((line, i) => <li key={i}>{line}</li>)}
        </ul>
      ) : <p className="small muted">No other text on this slide.</p>}
      <p className="small muted">To change the slide itself, edit it in PowerPoint and import it again.</p>
    </section>
  );
}
