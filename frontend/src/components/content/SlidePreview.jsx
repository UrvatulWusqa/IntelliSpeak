import { useEffect, useRef, useState } from 'react';
import { DESIGN } from '../../lib/slideFit';

const { width: GRID_W, height: GRID_H } = DESIGN.grid;
const JUSTIFY = { top: 'flex-start', middle: 'center', bottom: 'flex-end' };

function Element({ el }) {
  const box = { left: el.x, top: el.y, width: el.w, height: el.h };
  if (el.type === 'rect' || el.type === 'oval') {
    return (
      <span className="slide-shape" aria-hidden="true"
        style={{ ...box, background: el.fill, borderRadius: el.type === 'oval' ? '50%' : el.radius }} />
    );
  }
  return (
    <span className="slide-text" aria-hidden="true" style={{
      ...box,
      justifyContent: JUSTIFY[el.valign],
      textAlign: el.align,
      color: el.color,
      fontSize: (el.size * 5) / 3, // points to grid units
      fontWeight: el.weight,
      lineHeight: DESIGN.lineHeight,
    }}>
      {el.text}
    </span>
  );
}

// Draws a composed slide (lib/slideDesign.compose) on the 1,600 x 900 grid,
// scaled to the available width (spec 6.13). Module 3 reuses it at full size.
export default function SlidePreview({ drawn, label }) {
  const frame = useRef(null);
  const [scale, setScale] = useState(0);

  useEffect(() => {
    const node = frame.current;
    if (!node) return undefined;
    const measure = () => setScale(node.clientWidth / GRID_W);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  return (
    <div ref={frame} className="slide-frame" role="img" aria-label={label}>
      <div className="slide-canvas" style={{
        width: GRID_W, height: GRID_H, background: drawn.background, transform: `scale(${scale})`,
      }}>
        {drawn.elements.map((el, i) => <Element key={i} el={el} />)}
      </div>
    </div>
  );
}
