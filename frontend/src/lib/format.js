// Cooldown remaining time as HH:MM, rounded up so 00:00 means it has ended.
export function formatHHMM(ms) {
  const totalMinutes = Math.ceil(ms / 60_000);
  const h = String(Math.floor(totalMinutes / 60)).padStart(2, '0');
  const m = String(totalMinutes % 60).padStart(2, '0');
  return `${h}:${m}`;
}
