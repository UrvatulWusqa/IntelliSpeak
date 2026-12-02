import { useEffect, useRef, useState } from 'react';
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { BellRing, ChevronDown, ChevronRight, LogOut, Menu, Settings, Video, X } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { supabase } from '../lib/supabase';
import { EXTRA_TITLES, NAV_ITEMS, initials } from '../lib/constants';
import Logo from './Logo';
import NotificationBell from './NotificationBell';
import CooldownIndicator, { CooldownProvider, formatHHMM, useCooldown } from './CooldownIndicator';

// FR2.2, UI-3.3: Start Recording is on every screen but locked during a cooldown.
function StartRecordingButton() {
  const { active, remaining } = useCooldown();
  const navigate = useNavigate();
  return (
    <div className="start-recording">
      <button
        type="button"
        className="btn btn-primary btn-block"
        disabled={active}
        aria-describedby={active ? 'start-recording-locked' : undefined}
        onClick={() => navigate('/start-recording')}
      >
        <Video size={18} aria-hidden="true" /> Start Recording
      </button>
      {active && (
        <p id="start-recording-locked" className="small muted">
          Available in {formatHHMM(remaining)}. Review your feedback or do an exercise meanwhile.
        </p>
      )}
    </div>
  );
}

function Sidebar({ profile, user }) {
  // On narrow screens (and at high zoom) the sidebar collapses behind a Menu button
  // so the page content is not pushed below a full screen of navigation.
  const [open, setOpen] = useState(false);
  const { pathname } = useLocation();
  useEffect(() => {
    setOpen(false);
  }, [pathname]);

  return (
    <aside className={open ? 'sidebar open' : 'sidebar'} aria-label="Main navigation">
      <div className="sidebar-head">
        <Link to="/dashboard" className="sidebar-logo" aria-label="IntelliSpeak dashboard"><Logo /></Link>
        <button
          type="button"
          className="btn btn-outline btn-sm menu-toggle"
          aria-expanded={open}
          aria-controls="sidebar-body"
          onClick={() => setOpen((o) => !o)}
        >
          {open ? <X size={16} aria-hidden="true" /> : <Menu size={16} aria-hidden="true" />}
          Menu
        </button>
      </div>
      <div className="sidebar-body" id="sidebar-body">
        <StartRecordingButton />
        <nav>
          <ul>
            {NAV_ITEMS.map(({ to, label, icon: Icon }) => (
              <li key={to}>
                <NavLink to={to} className={({ isActive }) => (isActive ? 'nav-link active' : 'nav-link')}>
                  <Icon size={18} aria-hidden="true" />
                  {label}
                </NavLink>
              </li>
            ))}
          </ul>
        </nav>
        <Link to="/profile" className="sidebar-user" aria-label="Open your profile">
          <span className="avatar" aria-hidden="true">{initials(profile?.full_name, user?.email)}</span>
          <span className="sidebar-user-text">
            <strong>{profile?.full_name || 'Your account'}</strong>
            <span>{user?.email}</span>
          </span>
          <ChevronRight size={16} aria-hidden="true" />
        </Link>
      </div>
    </aside>
  );
}

function AccountMenu({ profile, user, onSignOut }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  const navigate = useNavigate();

  useEffect(() => {
    const close = (e) => ref.current && !ref.current.contains(e.target) && setOpen(false);
    const onKey = (e) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', onKey);
    };
  }, []);

  const name = profile?.full_name || user?.email?.split('@')[0] || 'Account';

  return (
    <div className="popover-anchor" ref={ref}>
      <button
        type="button"
        className="account-chip"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`Account options for ${name}`}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="avatar avatar-sm" aria-hidden="true">{initials(profile?.full_name, user?.email)}</span>
        <span className="account-name">{name}</span>
        <ChevronDown size={16} aria-hidden="true" />
      </button>
      {open && (
        <div className="popover menu" role="menu">
          <div className="popover-header">
            <strong>{name}</strong>
            <span className="small muted">{user?.email}</span>
          </div>
          <button type="button" role="menuitem" onClick={() => { setOpen(false); navigate('/profile'); }}>
            <Settings size={16} aria-hidden="true" /> Open profile and settings
          </button>
          <button type="button" role="menuitem" onClick={onSignOut}>
            <LogOut size={16} aria-hidden="true" /> Sign out
          </button>
        </div>
      )}
    </div>
  );
}

function Header({ title, profile, user, onSignOut }) {
  return (
    <header className="topbar">
      <nav aria-label="Breadcrumb" className="breadcrumb">
        <ol>
          <li><Link to="/dashboard">IntelliSpeak</Link></li>
          <li aria-current="page"><strong>{title}</strong></li>
        </ol>
      </nav>
      <div className="topbar-actions">
        <CooldownIndicator />
        <NotificationBell userId={user?.id} />
        <AccountMenu profile={profile} user={user} onSignOut={onSignOut} />
      </div>
    </header>
  );
}

const REMINDER_SHOWN_KEY = 'intellispeak.reminderShown';
const REMINDER_AFTER_DAYS = 3;

// FR14.6, E16: a gentle reminder when the user comes back, if turned on.
function PracticeReminder({ profile }) {
  const { active } = useCooldown();
  const [message, setMessage] = useState('');

  useEffect(() => {
    if (!profile?.practice_reminders || active || window.sessionStorage.getItem(REMINDER_SHOWN_KEY)) return;
    let cancelled = false;
    supabase
      .from('sessions')
      .select('created_at')
      .order('created_at', { ascending: false })
      .limit(1)
      .then(({ data, error }) => {
        if (cancelled || error) return;
        const last = data?.[0]?.created_at;
        const days = last ? Math.floor((Date.now() - new Date(last).getTime()) / 86_400_000) : null;
        if (last && days < REMINDER_AFTER_DAYS) return;
        window.sessionStorage.setItem(REMINDER_SHOWN_KEY, '1');
        setMessage(
          last
            ? `It has been ${days} days since your last practice. A short session keeps your progress going.`
            : 'You have not practised yet. Start your first session to get personalised feedback.',
        );
      });
    return () => {
      cancelled = true;
    };
  }, [profile?.practice_reminders, active]);

  if (!message) return null;
  return (
    <div className="reminder" role="status">
      <BellRing size={18} aria-hidden="true" />
      <span>{message}</span>
      <Link to="/practice" className="btn btn-sm btn-primary">Start practice</Link>
      <button type="button" className="icon-button" aria-label="Dismiss reminder" onClick={() => setMessage('')}>
        <X size={16} aria-hidden="true" />
      </button>
    </div>
  );
}

export default function AppLayout() {
  const { profile, user, signOut } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const current = [...NAV_ITEMS, ...EXTRA_TITLES].find((i) => location.pathname.startsWith(i.to));

  useEffect(() => {
    document.title = current ? `${current.label} · IntelliSpeak` : 'IntelliSpeak';
  }, [current]);

  // A new page starts at the top, not at the previous page's scroll position.
  // Braces matter: newer browsers return a Promise from scrollTo, and an effect may only return a cleanup function.
  useEffect(() => {
    window.scrollTo(0, 0);
  }, [location.pathname]);

  const handleSignOut = async () => {
    await signOut();
    window.sessionStorage.removeItem(REMINDER_SHOWN_KEY);
    navigate('/login', { replace: true });
  };

  return (
    <CooldownProvider>
      <a href="#main" className="skip-link">Skip to content</a>
      <div className="app-shell">
        <Sidebar profile={profile} user={user} />
        <div className="app-main">
          <Header title={current?.label ?? 'IntelliSpeak'} profile={profile} user={user} onSignOut={handleSignOut} />
          <main className="page" id="main" tabIndex={-1}>
            <PracticeReminder profile={profile} />
            <Outlet />
          </main>
        </div>
      </div>
    </CooldownProvider>
  );
}
