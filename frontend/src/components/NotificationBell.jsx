import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Bell, CheckCircle2, CircleAlert, Info, ShieldAlert } from 'lucide-react';
import { supabase } from '../lib/supabase';
import { relativeTime } from '../lib/dashboard';
import { useToast } from './Toast';

const KIND_ICON = {
  report_ready: CheckCircle2,
  analysis_failed: CircleAlert,
  content_ready: CheckCircle2,
  content_failed: CircleAlert,
  security: ShieldAlert,
  cooldown: CheckCircle2,
  info: Info,
};

// FR2.4, E22: bell with the unread count. Opening it lists the newest first and
// marks them as read.
export default function NotificationBell({ userId }) {
  const [items, setItems] = useState([]);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState('');
  const ref = useRef(null);
  const navigate = useNavigate();
  const toast = useToast();

  const load = useCallback(async () => {
    const { data, error: err } = await supabase
      .from('notifications')
      .select('id, kind, title, body, link, read_at, created_at')
      .order('created_at', { ascending: false })
      .limit(20);
    if (err) setError('Notifications could not be loaded.');
    else {
      setError('');
      setItems(data);
    }
  }, []);

  useEffect(() => {
    if (!userId) return undefined;
    load();
    // New notifications arrive live. RLS limits the stream to this user's rows.
    const channel = supabase
      .channel(`notifications:${userId}`)
      .on(
        'postgres_changes',
        { event: 'INSERT', schema: 'public', table: 'notifications', filter: `user_id=eq.${userId}` },
        (payload) => {
          setItems((list) => [payload.new, ...list].slice(0, 20));
          toast(payload.new.title, 'info');
        },
      )
      .subscribe();
    return () => {
      supabase.removeChannel(channel);
    };
  }, [userId, load, toast]);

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

  const unread = items.filter((n) => !n.read_at);

  const toggle = async () => {
    const next = !open;
    setOpen(next);
    if (next && unread.length) {
      const ids = unread.map((n) => n.id);
      const readAt = new Date().toISOString();
      const { error: err } = await supabase.from('notifications').update({ read_at: readAt }).in('id', ids);
      if (!err) setItems((list) => list.map((n) => (ids.includes(n.id) ? { ...n, read_at: readAt } : n)));
    }
  };

  const label = unread.length ? `Notifications, ${unread.length} unread` : 'Notifications, none unread';

  return (
    <div className="popover-anchor" ref={ref}>
      <button type="button" className="icon-button" aria-label={label} aria-haspopup="true" aria-expanded={open} onClick={toggle}>
        <Bell size={20} aria-hidden="true" />
        {unread.length > 0 && <span className="badge" aria-hidden="true">{unread.length > 9 ? '9+' : unread.length}</span>}
      </button>
      {open && (
        <div className="popover notifications" role="region" aria-label="Notifications">
          <div className="popover-header"><strong>Notifications</strong></div>
          {error && <p className="field-error">{error}</p>}
          {!error && items.length === 0 && (
            <div className="popover-empty">
              <Bell size={28} aria-hidden="true" />
              <p>You have no notifications yet.</p>
            </div>
          )}
          <ul>
            {items.map((n) => {
              const Icon = KIND_ICON[n.kind] ?? Info;
              return (
                <li key={n.id}>
                  <button
                    type="button"
                    className={`notification ${n.read_at ? '' : 'unread'}`}
                    onClick={() => {
                      setOpen(false);
                      if (n.link) navigate(n.link);
                    }}
                  >
                    <Icon size={18} className={`kind-${n.kind}`} aria-hidden="true" />
                    <span>
                      <strong>{n.title}</strong>
                      {n.body && <span className="small muted">{n.body}</span>}
                      <span className="small muted">{relativeTime(n.created_at)}</span>
                    </span>
                    {!n.read_at && <span className="sr-only">Unread</span>}
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}
