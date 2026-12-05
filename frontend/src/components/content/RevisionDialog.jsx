import { useEffect, useRef, useState } from 'react';
import { History, RotateCcw } from 'lucide-react';
import { supabase } from '../../lib/supabase';
import { relativeTime } from '../../lib/dashboard';
import { errorMessage } from '../../lib/errorMessages';

const REASON = {
  generation: 'Before the AI wrote the script',
  ai_apply: 'Before an AI change',
  restore: 'Before a restore',
  layout_change: 'Before a layout change',
};

// The slide's last 20 versions with Restore (FR2.3.6). Restoring saves the
// current state as a version first, so it can be undone from here too.
export default function RevisionDialog({ open, slide, onClose, onRestore }) {
  const ref = useRef(null);
  const [revisions, setRevisions] = useState(null);
  const [failed, setFailed] = useState(false);
  const [busyId, setBusyId] = useState(null);
  const [restoreError, setRestoreError] = useState('');

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);

  useEffect(() => {
    if (!open || !slide) return;
    let live = true;
    setRevisions(null);
    setFailed(false);
    setRestoreError('');
    supabase.from('slide_revisions').select('id, reason, created_at, snapshot').eq('slide_id', slide.id)
      .order('created_at', { ascending: false }).limit(20)
      .then(({ data, error }) => {
        if (!live) return;
        if (error) setFailed(true);
        else setRevisions(data);
      });
    return () => {
      live = false;
    };
  }, [open, slide]);

  const restore = async (id) => {
    setBusyId(id);
    setRestoreError('');
    try {
      await onRestore(id);
    } catch (err) {
      setRestoreError(errorMessage(err));
    } finally {
      setBusyId(null);
    }
  };

  return (
    <dialog ref={ref} className="confirm-dialog revision-dialog" aria-labelledby="revisions-title"
      onCancel={(e) => { e.preventDefault(); if (!busyId) onClose(); }}>
      <h2 id="revisions-title"><History size={18} aria-hidden="true" /> Version history</h2>
      <p className="muted small">Earlier versions of this slide. The newest 20 are kept.</p>
      {restoreError && <p className="field-error" role="alert">{restoreError}</p>}
      {failed && <p className="field-error" role="alert">The history could not be loaded.</p>}
      {!failed && revisions === null && open && <p className="muted" aria-busy="true">Loading…</p>}
      {revisions?.length === 0 && <p className="muted">No earlier versions yet. They are saved when the AI changes this slide or you switch its layout.</p>}
      {revisions?.length > 0 && (
        <ul className="revision-list">
          {revisions.map((r) => (
            <li key={r.id}>
              <div>
                <p><strong>{REASON[r.reason] ?? 'Earlier version'}</strong> <span className="small muted">· {relativeTime(r.created_at)}</span></p>
                <p className="small muted revision-snippet">
                  {r.snapshot?.title || 'Untitled'}{r.snapshot?.script ? ` — ${r.snapshot.script.slice(0, 120)}${r.snapshot.script.length > 120 ? '…' : ''}` : ' — no script'}
                </p>
              </div>
              <button type="button" className="btn btn-outline btn-sm" onClick={() => restore(r.id)} disabled={Boolean(busyId)}>
                <RotateCcw size={16} aria-hidden="true" /> {busyId === r.id ? 'Restoring…' : 'Restore'}
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="form-actions">
        <button type="button" className="btn btn-outline" onClick={onClose} disabled={Boolean(busyId)}>Close</button>
      </div>
    </dialog>
  );
}
