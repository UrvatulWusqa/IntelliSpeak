import {
  BarChart3,
  Dumbbell,
  History,
  LayoutDashboard,
  Sparkles,
  Upload,
  UserRound,
} from 'lucide-react';

export const SKILL_LEVELS = [
  { value: 'beginner', label: 'Beginner' },
  { value: 'intermediate', label: 'Intermediate' },
  { value: 'advanced', label: 'Advanced' },
];

export const PRESENTATION_GOALS = [
  { value: 'speech_delivery', label: 'Speech delivery' },
  { value: 'body_language', label: 'Body language' },
  { value: 'content_clarity', label: 'Content clarity' },
  { value: 'audience_engagement', label: 'Audience engagement' },
  { value: 'pacing_and_pauses', label: 'Pacing and pauses' },
];

// UI-12.1: every practice session is followed by a fixed 12-hour cooldown.
// The backend sets profiles.cooldown_until; users cannot change it.
export const COOLDOWN_HOURS = 12;

// UI-3.1: sidebar order.
export const NAV_ITEMS = [
  { to: '/dashboard', label: 'Dashboard', icon: LayoutDashboard },
  { to: '/practice', label: 'AI Practice', icon: Sparkles },
  { to: '/exercises', label: 'Exercises', icon: Dumbbell },
  { to: '/upload', label: 'Upload Recording', icon: Upload },
  { to: '/analysis', label: 'Analysis & Feedback', icon: BarChart3 },
  { to: '/history', label: 'History', icon: History },
  { to: '/profile', label: 'Profile', icon: UserRound },
];

// Pages that are not in the sidebar but still need a breadcrumb.
export const EXTRA_TITLES = [{ to: '/start-recording', label: 'Start Recording' }];

export function initials(name, email) {
  const source = (name || '').trim() || (email || '').split('@')[0] || '?';
  const parts = source.split(/\s+/).filter(Boolean);
  const letters = parts.length > 1 ? parts[0][0] + parts[parts.length - 1][0] : source.slice(0, 2);
  return letters.toUpperCase();
}

export const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
