import { useCallback, useEffect, useState } from 'react';
import { supabase } from '../lib/supabase';
import { apiPost } from '../lib/api';
import { addExchange, setProposalState } from '../lib/refine';

const COLUMNS = 'id, role, content, selection, proposal, proposal_state, created_at';

// The saved AI chat of one slide (spec 8.3, FR2.4.6): load, send, apply,
// discard and clear. Sending and applying go through the backend; clearing is
// a direct delete allowed by RLS.
export default function useRefineChat(slideId) {
  const [messages, setMessages] = useState([]);
  const [state, setState] = useState('loading'); // loading | ready | error

  const load = useCallback(async () => {
    if (!slideId) return;
    setState('loading');
    const { data, error } = await supabase.from('refine_messages').select(COLUMNS)
      .eq('slide_id', slideId).order('created_at');
    if (error) return setState('error');
    setMessages(data);
    return setState('ready');
  }, [slideId]);

  useEffect(() => {
    setMessages([]);
    load();
  }, [load]);

  const send = async (message, selection) => {
    const body = selection ? { message, selection } : { message };
    const { user_message: user, assistant_message: reply } = await apiPost(`/api/content/slides/${slideId}/refine`, body);
    setMessages((list) => addExchange(list, user, reply));
    return reply;
  };

  // Resolves to the updated slide; a stale proposal is marked so before rethrowing.
  const apply = async (messageId) => {
    try {
      const { slide } = await apiPost(`/api/content/refine/${messageId}/apply`);
      setMessages((list) => setProposalState(list, messageId, 'applied'));
      return slide;
    } catch (err) {
      if (err.code === 'proposal_stale') setMessages((list) => setProposalState(list, messageId, 'stale'));
      if (err.code === 'invalid_state') load();
      throw err;
    }
  };

  const discard = async (messageId) => {
    await apiPost(`/api/content/refine/${messageId}/discard`);
    setMessages((list) => setProposalState(list, messageId, 'discarded'));
  };

  const clear = async () => {
    const { error } = await supabase.from('refine_messages').delete().eq('slide_id', slideId);
    if (error) throw error;
    setMessages([]);
  };

  return { messages, state, reload: load, send, apply, discard, clear };
}
