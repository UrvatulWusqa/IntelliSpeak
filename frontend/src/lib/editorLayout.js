// Editor layout modes (M2-4), from the width of the editor's content area,
// not the window, so the sidebar and page padding are already taken off.
//   wide    1280 and up: slide list 220px | editor | chat on the right
//   medium  1024 to 1279: slide numbers only (64px) | editor | chat 340px
//   narrow  640 to 1023: slide dropdown above the editor; chat in a drawer
//   phone   under 640: as narrow, the drawer is full screen and secondary
//           header actions move into the "⋯" menu
export const BREAKPOINTS = { wide: 1280, medium: 1024, narrow: 640 };

export function editorLayout(width) {
  if (!width || width >= BREAKPOINTS.wide) return 'wide'; // 0 = not measured yet
  if (width >= BREAKPOINTS.medium) return 'medium';
  if (width >= BREAKPOINTS.narrow) return 'narrow';
  return 'phone';
}

export const usesDrawer = (mode) => mode === 'narrow' || mode === 'phone';
