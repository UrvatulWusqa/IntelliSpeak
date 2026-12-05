import { ArrowDown, ArrowUp, EllipsisVertical, Plus, Trash2 } from 'lucide-react';
import MoreMenu from './MoreMenu';

function slideActions(i, total, minSlides, onMove, onRemove) {
  return [
    { label: 'Move up', icon: ArrowUp, disabled: i === 0, onSelect: () => onMove(i, i - 1) },
    { label: 'Move down', icon: ArrowDown, disabled: i === total - 1, onSelect: () => onMove(i, i + 1) },
    { label: 'Remove slide', icon: Trash2, disabled: total <= minSlides, onSelect: () => onRemove(i) },
  ];
}

// Below 1,024 px: "Slide 7 of 10" dropdown, with the current slide's menu and Add slide beside it.
function SlidePicker({ slides, current, onSelect, onMove, onRemove, onAdd, minSlides, maxSlides, locked, fixed }) {
  return (
    <nav className="slide-picker" aria-label="Slides">
      <label className="sr-only" htmlFor="slide-picker">Slide</label>
      <select id="slide-picker" value={current} onChange={(e) => onSelect(Number(e.target.value))}>
        {slides.map((s, i) => (
          <option key={s.id} value={i}>
            {i === current ? `Slide ${i + 1} of ${slides.length}` : `${i + 1}. ${s.title || 'Untitled slide'}`}
          </option>
        ))}
      </select>
      {!fixed && (
        <>
          <MoreMenu label={`More options for slide ${current + 1}`} icon={EllipsisVertical} disabled={locked}
            className="icon-button picker-menu-button"
            items={slideActions(current, slides.length, minSlides, onMove, onRemove)} />
          <button type="button" className="btn btn-outline picker-add" onClick={onAdd}
            disabled={locked || slides.length >= maxSlides}>
            <Plus size={16} aria-hidden="true" /><span className="picker-add-label"> Add slide</span>
          </button>
        </>
      )}
    </nav>
  );
}

// The slide list on the left of the editor (FR2.3.1, FR2.3.5). `variant`:
// full (numbers and titles), compact (numbers only, 1,024 to 1,279 px; the
// title is in the tooltip and label) or picker (a dropdown, below 1,024 px).
// `fixed` hides the structure controls (imported decks keep the original's order).
export default function SlideRail(props) {
  const { slides, current, onSelect, onMove, onRemove, onAdd, minSlides, maxSlides, locked, fixed, variant = 'full' } = props;
  if (variant === 'picker') return <SlidePicker {...props} />;
  const compact = variant === 'compact';
  return (
    <nav className={`slide-rail ${compact ? 'compact' : ''}`} aria-label="Slides">
      <ol>
        {slides.map((s, i) => {
          const title = s.title || 'Untitled slide';
          return (
            <li key={s.id} className={i === current ? 'current' : undefined}>
              <button type="button" className="rail-item" aria-current={i === current ? 'true' : undefined}
                onClick={() => onSelect(i)} title={compact ? title : undefined}
                aria-label={compact ? `Slide ${i + 1}: ${title}` : undefined}>
                <span className="rail-num">{i + 1}</span>
                {!compact && <span className="rail-title">{title}</span>}
              </button>
              {!fixed && (!compact || i === current) && (
                <MoreMenu label={`More options for slide ${i + 1}`} icon={EllipsisVertical} disabled={locked}
                  className="icon-button rail-menu-button" items={slideActions(i, slides.length, minSlides, onMove, onRemove)} />
              )}
            </li>
          );
        })}
      </ol>
      {!fixed && (
        <button type="button" className={compact ? 'icon-button rail-add' : 'link-button add-slide'} onClick={onAdd}
          disabled={locked || slides.length >= maxSlides} aria-label={compact ? 'Add slide' : undefined}
          title={compact ? 'Add slide' : undefined}>
          <Plus size={16} aria-hidden="true" />{!compact && ' Add slide'}
        </button>
      )}
    </nav>
  );
}
