import { createContext, useContext, useEffect, useRef, useState } from 'react';
import { Timer } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { serverNow, syncServerClock } from '../lib/serverClock';
import { useToast } from './Toast';
import { formatHHMM } from '../lib/format';

export { formatHHMM };

// FR2.3, UI-12.1, E10: the post-session cooldown. Its end time is written by the
// backend (profiles.cooldown_until) and counted down on the server clock, so it
// cannot be skipped by changing the computer's clock.
const CooldownContext = createContext({ active: false, remaining: 0, endsAt: null });

export function CooldownProvider({ children }) {
  const { profile } = useAuth();
  const toast = useToast();
  const endsAt = profile?.cooldown_until ? new Date(profile.cooldown_until).getTime() : null;
  const [now, setNow] = useState(serverNow());
  const wasActive = useRef(false);

  useEffect(() => {
    syncServerClock().then(() => setNow(serverNow()));
  }, []);

  useEffect(() => {
    if (!endsAt) return undefined;
    const tick = setInterval(() => setNow(serverNow()), 15_000);
    // Fire exactly when the cooldown ends, not up to 15 s later.
    const remaining = endsAt - serverNow();
    const finish = remaining > 0 && remaining < 2 ** 31 ? setTimeout(() => setNow(serverNow()), remaining + 50) : null;
    return () => {
      clearInterval(tick);
      if (finish) clearTimeout(finish);
    };
  }, [endsAt]);

  const remaining = endsAt ? Math.max(0, endsAt - now) : 0;
  const active = remaining > 0;

  useEffect(() => {
    if (active) wasActive.current = true;
    else if (wasActive.current) {
      wasActive.current = false;
      toast('Cooldown completed. You can practise again.'); // UI-5.1
    }
  }, [active, toast]);

  return <CooldownContext.Provider value={{ active, remaining, endsAt }}>{children}</CooldownContext.Provider>;
}

export const useCooldown = () => useContext(CooldownContext);

export default function CooldownIndicator() {
  const { active, remaining } = useCooldown();
  if (!active) return null; // UI-3.2: shown only while a cooldown is active
  return (
    <div className="cooldown-pill" role="timer" aria-label={`Cooldown, ${formatHHMM(remaining)} remaining`}>
      <Timer size={16} aria-hidden="true" />
      <span>Cooldown · {formatHHMM(remaining)}</span>
    </div>
  );
}
