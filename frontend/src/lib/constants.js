import { ChartColumn, CircleCheck, FileText, LayoutGrid, Upload } from 'lucide-react';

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

// Sidebar order (Module 2, FR2.7.1). Start practice is a button above these.
export const NAV_ITEMS = [
  { to: '/dashboard', label: 'Dashboard', icon: LayoutGrid },
  { to: '/presentations', label: 'Presentations', icon: FileText },
  { to: '/exercises', label: 'Exercises', icon: CircleCheck },
  { to: '/upload', label: 'Upload video', icon: Upload },
  { to: '/reports', label: 'Reports', icon: ChartColumn },
];

// Page titles for pages that don't set their own with usePageMeta.
export const PAGE_TITLES = [...NAV_ITEMS, { to: '/profile', label: 'Profile and settings' }];

// Coaching focus areas (Module 2, spec 6.9), in the catalogue's order.
export const FOCUS_AREAS = {
  steady_pace: 'Keeping a steady pace',
  filler_words: 'Replacing filler words',
  pausing: 'Using pauses',
  vocal_variety: 'Varying your voice',
  confident_openings: 'Confident openings',
  eye_contact: 'Making eye contact',
  gestures: 'Using gestures',
  posture: 'Standing with good posture',
  content_structure: 'Structuring your content',
  audience_engagement: 'Engaging your audience',
};

// Set once the practice reminder has been shown this browser session.
export const REMINDER_SHOWN_KEY = 'intellispeak.reminderShown';

export function initials(name, email) {
  const source = (name || '').trim() || (email || '').split('@')[0] || '?';
  const parts = source.split(/\s+/).filter(Boolean);
  const letters = parts.length > 1 ? parts[0][0] + parts[parts.length - 1][0] : source.slice(0, 2);
  return letters.toUpperCase();
}

export const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
