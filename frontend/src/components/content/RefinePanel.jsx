import { useEffect, useRef, useState } from 'react';
import { ArrowRight, Eraser, Sparkles, X } from 'lucide-react';
import ProposalCard from './ProposalCard';
import ConfirmDialog from '../ConfirmDialog';
import { errorMessage, formatResetTime } from '../../lib/errorMessages';
import { MAX_MESSAGE, QUICK_PROMPTS, messagesLeft, quote } from '../../lib/refine';

function Message({ message, busy, onApply, onDiscard }) {
  if (message.role === 'user') {
    return (
      <li className="chat-user">
        {message.selection && <span className="chat-selection">On “{quote(message.selection.text, 50)}”</span>}
        {message.content}
      </li>
    );
  }
  return (
    <li className="chat-assistant">
      <p>{message.content}</p>
      {message.proposal && <ProposalCard message={message} busy={busy} onApply={onApply} onDiscard={onDiscard} />}
    </li>
  );
}

// The AI chat for the current slide (spec 8.2, FR2.4): saved history, one
// proposed change per reply, quick prompts and a composer. `chat` comes from
// useRefineChat; the page handles saving before a request and applying.
export default function RefinePanel({ id, drawer = false, chat, slideNumber, selection, onClearSelection, left, resetsAt, onSend, onApply, onClose }) {
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const [busy, setBusy] = useState({}); // message id -> 'apply' | 'discard'
  const [error, setError] = useState('');
  const [confirmClear, setConfirmClear] = useState(false);
  const [clearing, setClearing] = useState(false);
  const listRef = useRef(null);

  const count = chat.messages.length;
  useEffect(() => {
    const list = listRef.current;
    if (list) list.scrollTop = list.scrollHeight;
  }, [count, sending]);

  useEffect(() => setError(''), [slideNumber]);

  const out = left === 0;
  const send = async (message) => {
    const clean = message.trim();
    if (!clean || sending || out) return;
    setError('');
    setSending(true);
    try {
      await onSend(clean);
      setText('');
    } catch (err) {
      setError(err.message && !err.code ? err.message : errorMessage(err));
    } finally {
      setSending(false);
    }
  };

  const act = (id, kind, fn) => async () => {
    setError('');
    setBusy((b) => ({ ...b, [id]: kind }));
    try {
      await fn(id);
    } catch (err) {
      setError(err.message && !err.code ? err.message : errorMessage(err));
    } finally {
      setBusy((b) => ({ ...b, [id]: undefined }));
    }
  };

  const clear = async () => {
    setClearing(true);
    try {
      await chat.clear();
      setConfirmClear(false);
    } catch {
      setConfirmClear(false);
      setError('The chat could not be cleared. Try again.');
    } finally {
      setClearing(false);
    }
  };

  return (
    <aside id={id} className={`card refine-panel ${drawer ? 'in-drawer' : ''}`} aria-labelledby="refine-title">
      <div className="refine-head">
        <div>
          <h2 id="refine-title">Refine with AI</h2>
          <p className="small muted">Changes apply to slide {slideNumber}</p>
        </div>
        <div className="refine-head-actions">
          {count > 0 && (
            <button type="button" className="icon-button" aria-label="Clear chat" title="Clear chat"
              onClick={() => setConfirmClear(true)}>
              <Eraser size={16} aria-hidden="true" />
            </button>
          )}
          <button type="button" className="icon-button" aria-label="Close the AI chat" onClick={onClose}>
            <X size={16} aria-hidden="true" />
          </button>
        </div>
      </div>

      <ol className="chat-list" ref={listRef} aria-live="polite" aria-busy={sending || chat.state === 'loading'}>
        {chat.state === 'error' && (
          <li className="chat-empty">
            The chat could not be loaded. <button type="button" className="link-button" onClick={chat.reload}>Try again</button>
          </li>
        )}
        {chat.state === 'ready' && count === 0 && (
          <li className="chat-empty">
            <Sparkles size={20} aria-hidden="true" />
            Ask for a change to this slide, like “Make the opening more exciting”. Select words in the script to change only those.
          </li>
        )}
        {chat.messages.map((m) => (
          <Message key={m.id} message={m} busy={busy[m.id]}
            onApply={act(m.id, 'apply', onApply)} onDiscard={act(m.id, 'discard', chat.discard)} />
        ))}
        {sending && <li className="chat-assistant chat-typing"><span className="spinner-dot" aria-hidden="true" /> Thinking…</li>}
      </ol>

      {error && <p className="field-error refine-error" role="alert">{error}</p>}

      <div className="refine-compose">
        <div className="quick-prompts">
          {QUICK_PROMPTS.map((p) => (
            <button key={p} type="button" className="chip" onClick={() => send(p)} disabled={sending || out}>{p}</button>
          ))}
        </div>
        {selection && (
          <p className="selection-chip">
            <span>Only the selected text: “{quote(selection.text, 40)}”</span>
            <button type="button" className="icon-button" aria-label="Use the whole slide instead" onClick={onClearSelection}>
              <X size={14} aria-hidden="true" />
            </button>
          </p>
        )}
        <form className="composer" onSubmit={(e) => { e.preventDefault(); send(text); }}>
          <label htmlFor="refine-message" className="sr-only">Message to the AI</label>
          <textarea id="refine-message" rows={2} maxLength={MAX_MESSAGE} value={text} placeholder="Tell the AI what to change…"
            onChange={(e) => setText(e.target.value)} disabled={out}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(text); } }} />
          <button type="submit" className="btn btn-primary composer-send" aria-label="Send" disabled={sending || out || !text.trim()}>
            <ArrowRight size={18} aria-hidden="true" />
          </button>
        </form>
        <p className={`small ${out ? 'usage-out' : 'muted'}`}>
          {out ? `You’ve used today’s refine messages. They reset at ${formatResetTime(resetsAt)}.` : messagesLeft(left)}
        </p>
      </div>

      <ConfirmDialog open={confirmClear} title="Clear this chat?" confirmLabel="Clear chat" busy={clearing}
        onConfirm={clear} onCancel={() => setConfirmClear(false)}>
        <p>The messages for slide {slideNumber} will be deleted. Changes you already applied stay.</p>
      </ConfirmDialog>
    </aside>
  );
}
