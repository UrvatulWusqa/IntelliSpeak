import { supabase } from './supabase';

// The cooldown must follow the server clock (E10), not the user's computer
// clock. We ask Postgres for its time once and remember the difference.
let offsetMs = 0;
let synced = null;

export function syncServerClock() {
  if (!synced) {
    synced = (async () => {
      const before = Date.now();
      const { data, error } = await supabase.rpc('server_time');
      const after = Date.now();
      if (error || !data) {
        synced = null; // try again next time
        return offsetMs;
      }
      // Assume the server answered halfway through the round trip.
      offsetMs = new Date(data).getTime() - (before + after) / 2;
      return offsetMs;
    })();
  }
  return synced;
}

export function serverNow() {
  return Date.now() + offsetMs;
}
