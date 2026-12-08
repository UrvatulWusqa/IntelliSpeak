// The Upload page's state machine (Module 4 spec 6.2, 8.2). It lives outside
// React so an upload carries on when the user moves to another page once the
// audio is in (FR4.1.8); the page and the top bar subscribe to it.
//
//   idle -> checking -> ready -> preparing_audio -> uploading_audio
//        -> compressing_video -> uploading_video -> done
//   any active state -> cancelled (Cancel) or error (before the audio is in)
//
// Order: the WAV is made and uploaded first and audio-complete starts the
// analysis; only then is the video compressed and uploaded. A video failure
// after that doesn't stop the analysis: the state is done, with videoError set.

import { MAX_COMPRESSED_BYTES, fileProblem, probeProblem, videoMime } from './recordingFile';
import { isUploadWav, readWavHeader, wavDuration } from './wav';

export const ACTIVE = new Set(['preparing_audio', 'uploading_audio', 'compressing_video', 'uploading_video']);
const LINK_MARGIN_MS = 60_000;

const INITIAL = {
  status: 'idle', file: null, info: null, error: null, errorData: null, progress: null,
  sessionId: null, analysisStarted: false, videoError: null,
};

const codeOf = (err, fallback = 'upload_failed') => err?.code || fallback;

export function createUploadController({ api, put, createWorker, win = globalThis.window, now = () => Date.now() }) {
  let state = { ...INITIAL };
  const listeners = new Set();
  let worker = null;
  let abort = null;
  let runId = 0;

  const warnOnLeave = (event) => {
    event.preventDefault();
    event.returnValue = ''; // the browser shows its own "leave site?" text
  };

  const set = (patch) => {
    const wasActive = ACTIVE.has(state.status);
    state = { ...state, ...patch };
    const isActive = ACTIVE.has(state.status);
    if (win && wasActive !== isActive) {
      if (isActive) win.addEventListener('beforeunload', warnOnLeave);
      else win.removeEventListener('beforeunload', warnOnLeave);
    }
    listeners.forEach((fn) => fn());
  };

  const stopWorker = () => {
    worker?.terminate();
    worker = null;
  };

  const progressFor = (id, status) => (p) => {
    if (id === runId && state.status === status) set({ progress: p });
  };

  async function choose(file) {
    if (ACTIVE.has(state.status)) return;
    const id = ++runId;
    stopWorker();
    const problem = fileProblem(file);
    if (problem) {
      set({ ...INITIAL, error: problem });
      return;
    }
    set({ ...INITIAL, status: 'checking', file });
    worker = createWorker();
    let info;
    try {
      info = await worker.run('probe', { file });
    } catch (err) {
      if (id === runId) set({ ...INITIAL, error: codeOf(err, 'unreadable') });
      return;
    } finally {
      if (id === runId) stopWorker();
    }
    if (id !== runId) return;
    const bad = probeProblem(info, file.size);
    if (bad) set({ ...INITIAL, error: bad });
    else set({ status: 'ready', info, error: null });
  }

  async function start({ title, presentationId = null }) {
    if (!['ready', 'error'].includes(state.status) || !state.file || !state.info) return;
    const id = ++runId;
    const { file, info } = state;
    const compressed = Boolean(info.canCompress);
    abort = new AbortController();
    worker = createWorker();
    const stale = () => id !== runId;
    let created = null;

    set({ status: 'preparing_audio', progress: 0, error: null, errorData: null, sessionId: null, analysisStarted: false, videoError: null });
    try {
      const wav = await worker.run('audio', { file }, progressFor(id, 'preparing_audio'));
      if (stale()) return;
      const header = readWavHeader(await wav.slice(0, 4096).arrayBuffer());
      if (!isUploadWav(header)) throw Object.assign(new Error('bad wav'), { code: 'audio_invalid' });
      created = await api.post('/api/recordings', {
        title: title.trim(),
        ...(presentationId ? { presentation_id: presentationId } : {}),
        duration_s: Math.round(wavDuration(header, wav.size) * 100) / 100,
        consent: true,
        video_mime: compressed ? 'video/mp4' : videoMime(file),
        compressed,
      });
      if (stale()) return;
      set({ status: 'uploading_audio', progress: 0, sessionId: created.session_id });
      await put({ ...created.audio_upload, body: wav, onProgress: progressFor(id, 'uploading_audio'), signal: abort.signal });
      if (stale()) return;
      await api.post(`/api/recordings/${created.session_id}/audio-complete`);
      if (stale()) return;
      set({ analysisStarted: true });
    } catch (err) {
      if (stale()) return;
      stopWorker();
      if (created) api.delete(`/api/recordings/${created.session_id}`).catch(() => {});
      // The body's extra fields too, e.g. resets_at on analysis_busy.
      set({ status: 'error', error: codeOf(err), errorData: err?.data ?? null, progress: null, sessionId: null });
      return;
    }

    const sid = created.session_id;
    try {
      let video = file;
      if (compressed) {
        set({ status: 'compressing_video', progress: 0 });
        video = await worker.run('video', { file, info }, progressFor(id, 'compressing_video'));
        if (stale()) return;
        if (video.size > MAX_COMPRESSED_BYTES) throw Object.assign(new Error('too big'), { code: 'file_too_large' });
      }
      stopWorker();
      let link = created.video_upload;
      if (Date.parse(link.expires_at) - now() < LINK_MARGIN_MS) link = await api.post(`/api/recordings/${sid}/video-link`);
      set({ status: 'uploading_video', progress: 0 });
      const send = (l) => put({ ...l, body: video, onProgress: progressFor(id, 'uploading_video'), signal: abort.signal });
      try {
        await send(link);
      } catch (err) {
        if (err?.code !== 'upload_expired' || stale()) throw err;
        await send(await api.post(`/api/recordings/${sid}/video-link`));
      }
      if (stale()) return;
      await api.post(`/api/recordings/${sid}/video-complete`);
      if (!stale()) set({ status: 'done', progress: 1 });
    } catch (err) {
      if (!stale()) set({ status: 'done', progress: null, videoError: codeOf(err) });
    } finally {
      if (!stale()) stopWorker();
    }
  }

  // Cancel (FR4.1.9): stop everything, delete what was uploaded, and the session.
  async function cancel() {
    const sid = state.sessionId;
    runId += 1;
    abort?.abort();
    stopWorker();
    set({ ...INITIAL, status: 'cancelled' });
    if (sid) {
      try {
        await api.delete(`/api/recordings/${sid}`);
      } catch {
        // The 14-day retention task and the R2 lifecycle rule remove anything left behind.
      }
    }
  }

  function reset() {
    if (ACTIVE.has(state.status)) return;
    runId += 1;
    stopWorker();
    set({ ...INITIAL });
  }

  return {
    getState: () => state,
    subscribe(fn) {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
    choose, start, cancel, reset,
  };
}
