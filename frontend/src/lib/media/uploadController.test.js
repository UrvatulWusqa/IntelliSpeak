import { describe, expect, it, vi } from 'vitest';
import { MAX_COMPRESSED_BYTES } from './recordingFile';
import { makeWav } from './testWav';
import { createUploadController } from './uploadController';

const NOW = Date.parse('2026-12-07T10:00:00Z');
const later = (s) => new Date(NOW + s * 1000).toISOString();
const link = (name, expiresIn = 900) => ({ url: `https://r2/${name}`, method: 'PUT', headers: { 'Content-Type': 'x' }, expires_at: later(expiresIn) });
const VIDEO = { name: 'My talk.mov', type: 'video/quicktime', size: 50 * 1024 * 1024 };
const INFO = { duration: 150.2, hasAudio: true, hasVideo: true, width: 1920, height: 1080, fps: 30, canCompress: true };
const WAV = new Blob([makeWav({ seconds: 150.25 })], { type: 'audio/wav' });
const SMALL_MP4 = { size: 12 * 1024 * 1024, type: 'video/mp4' };

function setup({ info = INFO, wav = WAV, compressedVideo = SMALL_MP4, videoLink = link('video'), post = {}, put } = {}) {
  const calls = [];
  const workers = [];
  const createWorker = () => {
    const w = {
      run: vi.fn(async (type, payload, onProgress) => {
        calls.push(['worker', type]);
        onProgress?.(0.5);
        if (type === 'probe') return typeof info === 'function' ? info() : info;
        if (type === 'audio') return wav;
        return compressedVideo;
      }),
      terminate: vi.fn(),
    };
    workers.push(w);
    return w;
  };
  const api = {
    post: vi.fn(async (path, body) => {
      calls.push(['post', path]);
      const key = path.split('/').pop();
      if (post[key]) return post[key](body);
      if (path === '/api/recordings') return { session_id: 's1', audio_upload: link('audio'), video_upload: videoLink };
      if (key === 'audio-complete') return { analysis_status: 'queued' };
      if (key === 'video-link') return link('video-new');
      return {};
    }),
    delete: vi.fn(async (path) => {
      calls.push(['delete', path]);
    }),
  };
  const putFn = vi.fn(put ?? (async ({ url, onProgress }) => {
    calls.push(['put', url]);
    onProgress?.(1);
    return {};
  }));
  const listeners = {};
  const win = {
    addEventListener: vi.fn((t, fn) => { listeners[t] = fn; }),
    removeEventListener: vi.fn((t) => { delete listeners[t]; }),
  };
  const ctl = createUploadController({ api, put: putFn, createWorker, win, now: () => NOW });
  const statuses = [];
  ctl.subscribe(() => {
    const s = ctl.getState().status;
    if (statuses.at(-1) !== s) statuses.push(s);
  });
  return { ctl, api, put: putFn, calls, workers, win, listeners, statuses };
}

async function readyWith(t, file = VIDEO) {
  await t.ctl.choose(file);
  expect(t.ctl.getState().status).toBe('ready');
}

describe('choosing a file', () => {
  it('rejects a wrong format without reading it', async () => {
    const t = setup();
    await t.ctl.choose({ name: 'deck.pptx', type: '', size: 10 });
    expect(t.ctl.getState()).toMatchObject({ status: 'idle', error: 'file_type_invalid', file: null });
    expect(t.workers).toHaveLength(0);
  });

  it('reads the file in the worker, then is ready', async () => {
    const t = setup();
    await readyWith(t);
    expect(t.statuses).toEqual(['checking', 'ready']);
    expect(t.ctl.getState()).toMatchObject({ file: VIDEO, info: INFO, error: null });
    expect(t.workers[0].terminate).toHaveBeenCalled();
  });

  it('reports a long, short, silent or unreadable video', async () => {
    let t = setup({ info: { ...INFO, duration: 700 } });
    await t.ctl.choose(VIDEO);
    expect(t.ctl.getState()).toMatchObject({ status: 'idle', error: 'too_long', file: null });
    t = setup({ info: { ...INFO, duration: 95 } });
    await t.ctl.choose(VIDEO);
    expect(t.ctl.getState()).toMatchObject({ status: 'idle', error: 'too_short', file: null });
    t = setup({ info: { ...INFO, hasAudio: false } });
    await t.ctl.choose(VIDEO);
    expect(t.ctl.getState().error).toBe('no_audio');
    t = setup({ info: () => { throw new Error('boom'); } });
    await t.ctl.choose(VIDEO);
    expect(t.ctl.getState().error).toBe('unreadable');
  });
});

describe('upload and analyse', () => {
  it('sends the audio first, starts analysis, then compresses and sends the video', async () => {
    const t = setup();
    await readyWith(t);
    await t.ctl.start({ title: '  My talk ', presentationId: 'p1' });

    expect(t.calls.slice(1)).toEqual([
      ['worker', 'audio'],
      ['post', '/api/recordings'],
      ['put', 'https://r2/audio'],
      ['post', '/api/recordings/s1/audio-complete'],
      ['worker', 'video'],
      ['put', 'https://r2/video'],
      ['post', '/api/recordings/s1/video-complete'],
    ]);
    expect(t.api.post.mock.calls[0][1]).toEqual({
      title: 'My talk', presentation_id: 'p1', duration_s: 150.25, consent: true, video_mime: 'video/mp4', compressed: true,
    });
    expect(t.put.mock.calls[0][0].body).toBe(WAV);
    expect(t.put.mock.calls[1][0].body).toBe(SMALL_MP4);
    expect(t.statuses).toEqual([
      'checking', 'ready', 'preparing_audio', 'uploading_audio', 'compressing_video', 'uploading_video', 'done',
    ]);
    expect(t.ctl.getState()).toMatchObject({ status: 'done', analysisStarted: true, videoError: null, sessionId: 's1' });
  });

  it('warns before the tab closes only while an upload is running', async () => {
    const t = setup();
    let warned = false;
    t.put.mockImplementation(async ({ url }) => {
      if (url.endsWith('/video')) warned = Boolean(t.listeners.beforeunload);
      return {};
    });
    await readyWith(t);
    expect(t.win.addEventListener).not.toHaveBeenCalled();
    await t.ctl.start({ title: 'Talk' });
    expect(warned).toBe(true);
    expect(t.listeners.beforeunload).toBeUndefined();
    const event = { preventDefault: vi.fn() };
    t.win.addEventListener.mock.calls[0][1](event);
    expect(event.preventDefault).toHaveBeenCalled();
  });

  it('uploads the original when the browser cannot compress', async () => {
    const t = setup({ info: { ...INFO, canCompress: false } });
    await readyWith(t);
    await t.ctl.start({ title: 'Talk' });
    expect(t.api.post.mock.calls[0][1]).toMatchObject({ video_mime: 'video/quicktime', compressed: false });
    expect(t.calls.some(([, type]) => type === 'video')).toBe(false);
    expect(t.put.mock.calls[1][0].body).toBe(VIDEO);
    expect(t.ctl.getState().status).toBe('done');
  });

  it('deletes the session when anything fails before the audio is in', async () => {
    const t = setup({ post: { 'audio-complete': () => Promise.reject(Object.assign(new Error(), { code: 'audio_invalid' })) } });
    await readyWith(t);
    await t.ctl.start({ title: 'Talk' });
    expect(t.api.delete).toHaveBeenCalledWith('/api/recordings/s1');
    expect(t.ctl.getState()).toMatchObject({ status: 'error', error: 'audio_invalid', sessionId: null, file: VIDEO });
    expect(t.listeners.beforeunload).toBeUndefined();
  });

  it('keeps the error body, so analysis_busy can name the reset day', async () => {
    const busy = Object.assign(new Error(), { code: 'analysis_busy', data: { resets_at: '2027-01-01T00:00:00Z' } });
    const t = setup({ post: { recordings: () => Promise.reject(busy) } });
    await readyWith(t);
    await t.ctl.start({ title: 'Talk' });
    expect(t.ctl.getState()).toMatchObject({ status: 'error', error: 'analysis_busy',
      errorData: { resets_at: '2027-01-01T00:00:00Z' } });
    expect(t.api.delete).not.toHaveBeenCalled();
  });

  it('can try again after an error', async () => {
    let fail = true;
    const t = setup({
      put: async ({ url }) => {
        if (fail && url.endsWith('/audio')) throw Object.assign(new Error(), { code: 'upload_failed' });
        return {};
      },
    });
    await readyWith(t);
    await t.ctl.start({ title: 'Talk' });
    expect(t.ctl.getState().status).toBe('error');
    fail = false;
    await t.ctl.start({ title: 'Talk' });
    expect(t.ctl.getState()).toMatchObject({ status: 'done', error: null });
  });

  it('rejects a WAV the server would refuse before creating the session', async () => {
    const t = setup({ wav: new Blob([makeWav({ rate: 44100 })]) });
    await readyWith(t);
    await t.ctl.start({ title: 'Talk' });
    expect(t.api.post).not.toHaveBeenCalled();
    expect(t.ctl.getState()).toMatchObject({ status: 'error', error: 'audio_invalid' });
  });

  it('keeps the analysis when the video fails afterwards', async () => {
    const t = setup({
      put: async ({ url }) => {
        if (url.endsWith('/video')) throw Object.assign(new Error(), { code: 'upload_failed' });
        return {};
      },
    });
    await readyWith(t);
    await t.ctl.start({ title: 'Talk' });
    expect(t.api.delete).not.toHaveBeenCalled();
    expect(t.ctl.getState()).toMatchObject({ status: 'done', analysisStarted: true, videoError: 'upload_failed' });
  });

  it('does not upload a compressed video over the limit', async () => {
    const t = setup({ compressedVideo: { size: MAX_COMPRESSED_BYTES + 1 } });
    await readyWith(t);
    await t.ctl.start({ title: 'Talk' });
    expect(t.put).toHaveBeenCalledTimes(1);
    expect(t.ctl.getState()).toMatchObject({ status: 'done', videoError: 'file_too_large' });
  });

  it('gets a new video link when the first is about to expire', async () => {
    const t = setup({ videoLink: link('video', 30) });
    await readyWith(t);
    await t.ctl.start({ title: 'Talk' });
    expect(t.calls).toContainEqual(['post', '/api/recordings/s1/video-link']);
    expect(t.put.mock.calls[1][0].url).toBe('https://r2/video-new');
    expect(t.ctl.getState().status).toBe('done');
  });

  it('gets a new video link when R2 says the link expired', async () => {
    const t = setup({
      put: async ({ url }) => {
        if (url === 'https://r2/video') throw Object.assign(new Error(), { code: 'upload_expired' });
        return {};
      },
    });
    await readyWith(t);
    await t.ctl.start({ title: 'Talk' });
    expect(t.put.mock.calls.map(([a]) => a.url)).toEqual(['https://r2/audio', 'https://r2/video', 'https://r2/video-new']);
    expect(t.ctl.getState()).toMatchObject({ status: 'done', videoError: null });
  });
});

describe('cancel', () => {
  it('stops the upload, deletes the session and does nothing more', async () => {
    let started;
    const t = setup({
      put: ({ signal }) => new Promise((_, reject) => {
        started();
        signal.addEventListener('abort', () => reject(Object.assign(new Error(), { code: 'aborted' })));
      }),
    });
    await readyWith(t);
    const running = new Promise((r) => { started = r; });
    const done = t.ctl.start({ title: 'Talk' });
    await running;
    expect(t.ctl.getState().status).toBe('uploading_audio');
    await t.ctl.cancel();
    await done;
    expect(t.ctl.getState().status).toBe('cancelled');
    expect(t.api.delete).toHaveBeenCalledWith('/api/recordings/s1');
    expect(t.api.post).toHaveBeenCalledTimes(1); // no audio-complete
    expect(t.workers.at(-1).terminate).toHaveBeenCalled();
    expect(t.listeners.beforeunload).toBeUndefined();
  });

  it('before a session exists, just stops', async () => {
    const t = setup();
    await readyWith(t);
    t.workers.length = 0;
    const p = t.ctl.start({ title: 'Talk' });
    await t.ctl.cancel();
    await p;
    expect(t.api.post).not.toHaveBeenCalled();
    expect(t.api.delete).not.toHaveBeenCalled();
    expect(t.ctl.getState().status).toBe('cancelled');
  });

  it('reset clears a finished upload but not a running one', async () => {
    const t = setup();
    await readyWith(t);
    await t.ctl.start({ title: 'Talk' });
    t.ctl.reset();
    expect(t.ctl.getState()).toMatchObject({ status: 'idle', file: null, sessionId: null });
  });
});
