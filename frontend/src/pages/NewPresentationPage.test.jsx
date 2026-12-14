import { renderToString } from 'react-dom/server';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import NewPresentationPage from './NewPresentationPage';

// Renders the page itself, so a name the page uses but never imports fails here
// and not only in the browser. No network: effects don't run in a server render.
vi.mock('../lib/supabase', () => ({ supabase: { auth: { getSession: async () => ({ data: {} }) } } }));

function render() {
  return renderToString(<MemoryRouter><NewPresentationPage /></MemoryRouter>);
}

describe('New presentation page', () => {
  it('renders without errors', () => {
    const errors = vi.spyOn(console, 'error').mockImplementation(() => {});
    expect(render()).toContain('What is your presentation about?');
    // The router's useLayoutEffect warns in any server render; anything else is the page's.
    const real = errors.mock.calls.filter(([text]) => !String(text).includes('useLayoutEffect does nothing on the server'));
    expect(real).toEqual([]);
    errors.mockRestore();
  });

  it('offers the length as a menu of 2, 5, 8 and 10 minutes, with 8 chosen', () => {
    const html = render();
    expect(html).toMatch(/<label[^>]*for="duration_min"[^>]*>Length<\/label>/);
    const menu = html.match(/<select[^>]*id="duration_min"[^>]*>(.*?)<\/select>/)?.[1] ?? '';
    const options = [...menu.matchAll(/<option value="(\d+)"( selected="")?>([^<]*)<\/option>/g)]
      .map(([, value, selected, label]) => ({ value, label, selected: Boolean(selected) }));
    expect(options).toEqual([
      { value: '2', label: '2 mins', selected: false },
      { value: '5', label: '5 mins', selected: false },
      { value: '8', label: '8 mins', selected: true },
      { value: '10', label: '10 mins', selected: false },
    ]);
    expect(html).not.toContain('type="number"');
  });
});
