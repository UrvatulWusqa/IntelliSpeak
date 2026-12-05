import { useEffect, useRef, useState } from 'react';
import { DndContext, KeyboardSensor, PointerSensor, closestCenter, useSensor, useSensors } from '@dnd-kit/core';
import {
  SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy,
} from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { ArrowDown, ArrowUp, EllipsisVertical, GripVertical, Plus, X } from 'lucide-react';

export const MIN_SLIDES = 3;
export const MAX_SLIDES = 25;

function RowMenu({ index, total, onMove, disabled }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const close = (e) => ref.current && !ref.current.contains(e.target) && setOpen(false);
    const onKey = (e) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const move = (to) => {
    setOpen(false);
    onMove(index, to);
  };

  return (
    <div className="popover-anchor" ref={ref}>
      <button type="button" className="icon-button" aria-haspopup="menu" aria-expanded={open} disabled={disabled}
        aria-label={`More options for slide ${index + 1}`} onClick={() => setOpen((o) => !o)}>
        <EllipsisVertical size={18} aria-hidden="true" />
      </button>
      {open && (
        <div className="popover menu outline-menu" role="menu">
          <button type="button" role="menuitem" disabled={index === 0} onClick={() => move(index - 1)}>
            <ArrowUp size={16} aria-hidden="true" /> Move up
          </button>
          <button type="button" role="menuitem" disabled={index === total - 1} onClick={() => move(index + 1)}>
            <ArrowDown size={16} aria-hidden="true" /> Move down
          </button>
        </div>
      )}
    </div>
  );
}

function OutlineRow({ slide, index, total, onRename, onRemove, onMove, readOnly, structureLocked, autoFocus }) {
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } = useSortable({
    id: slide.id,
    disabled: readOnly || structureLocked,
  });
  const points = slide.bullets?.[0] ?? '';
  const n = index + 1;

  return (
    <li ref={setNodeRef} className={`outline-row ${isDragging ? 'dragging' : ''}`}
      style={{ transform: CSS.Transform.toString(transform), transition }}>
      <span className="outline-num" aria-hidden="true">{n}</span>
      <div className="outline-text">
        <input className="outline-title" value={slide.title} maxLength={150} readOnly={readOnly} autoFocus={autoFocus}
          aria-label={`Slide ${n} title`} placeholder="Add a title" onChange={(e) => onRename(slide.id, e.target.value)} />
        {points && <p className="small muted">{points}</p>}
      </div>
      {!readOnly && (
        <div className="outline-actions">
          <button type="button" ref={setActivatorNodeRef} className="icon-button drag-handle" disabled={structureLocked}
            aria-label={`Reorder slide ${n}, ${slide.title || 'untitled'}`} {...attributes} {...listeners}>
            <GripVertical size={18} aria-hidden="true" />
          </button>
          <RowMenu index={index} total={total} onMove={onMove} disabled={structureLocked} />
          <button type="button" className="icon-button" disabled={structureLocked || total <= MIN_SLIDES}
            aria-label={`Remove slide ${n}, ${slide.title || 'untitled'}`} onClick={() => onRemove(slide.id)}>
            <X size={18} aria-hidden="true" />
          </button>
        </div>
      )}
    </li>
  );
}

// Sortable outline (M2-3): rename inline, reorder by drag, keyboard or menu,
// remove (at least 3) and add (at most 25).
export default function OutlineList({ slides, onRename, onRemove, onMove, onAdd, readOnly, structureLocked, focusId }) {
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 4 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const titleOf = (id) => {
    const i = slides.findIndex((s) => s.id === id);
    return `slide ${i + 1}, ${slides[i]?.title || 'untitled'}`;
  };
  const positionOf = (id) => slides.findIndex((s) => s.id === id) + 1;

  const announcements = {
    onDragStart: ({ active }) => `Picked up ${titleOf(active.id)}.`,
    onDragOver: ({ active, over }) => (over ? `${titleOf(active.id)} is over position ${positionOf(over.id)}.` : ''),
    onDragEnd: ({ active, over }) => (over ? `Moved ${titleOf(active.id)} to position ${positionOf(over.id)}.` : 'Not moved.'),
    onDragCancel: ({ active }) => `Cancelled. ${titleOf(active.id)} was not moved.`,
  };

  const handleDragEnd = ({ active, over }) => {
    if (!over || active.id === over.id) return;
    onMove(slides.findIndex((s) => s.id === active.id), slides.findIndex((s) => s.id === over.id));
  };

  return (
    <div className="card outline-card">
      <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={handleDragEnd}
        accessibility={{
          announcements,
          screenReaderInstructions: {
            draggable: 'To reorder, press space or enter, use the up and down arrow keys, then press space or enter again. Press escape to cancel.',
          },
        }}>
        <SortableContext items={slides.map((s) => s.id)} strategy={verticalListSortingStrategy}>
          <ol className="outline-list">
            {slides.map((slide, index) => (
              <OutlineRow key={slide.id} slide={slide} index={index} total={slides.length} onRename={onRename}
                onRemove={onRemove} onMove={onMove} readOnly={readOnly} structureLocked={structureLocked}
                autoFocus={slide.id === focusId} />
            ))}
          </ol>
        </SortableContext>
      </DndContext>
      {!readOnly && (
        <div className="outline-add">
          <button type="button" className="link-button add-slide" onClick={onAdd}
            disabled={structureLocked || slides.length >= MAX_SLIDES}>
            <Plus size={16} aria-hidden="true" /> Add slide
          </button>
          {slides.length >= MAX_SLIDES && <span className="small muted">A presentation can have up to {MAX_SLIDES} slides.</span>}
        </div>
      )}
    </div>
  );
}
