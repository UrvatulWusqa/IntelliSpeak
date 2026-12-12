// The media Web Worker (Module 4 spec 8.2): Mediabunny work happens here so the
// page stays responsive and a malformed file can't take the page down.
// Messages: { id, type: 'probe' | 'audio' | 'video', file, info } in;
// { id, type: 'progress', value } and { id, type: 'result', value } or
// { id, type: 'error', code, detail } out. Cancel terminates the worker.

import { compressVideo, extractWav, probe } from './prepareRecording';

const JOBS = {
  probe: ({ file }) => probe(file),
  audio: ({ file }, progress) => extractWav(file, progress),
  video: ({ file, info }, progress) => compressVideo(file, info, progress),
};

self.onmessage = async ({ data }) => {
  const { id, type } = data;
  const job = JOBS[type];
  if (!job) return;
  try {
    const value = await job(data, (p) => self.postMessage({ id, type: 'progress', value: p }));
    self.postMessage({ id, type: 'result', value });
  } catch (err) {
    self.postMessage({ id, type: 'error', code: err?.code || 'unreadable', detail: String(err?.message || err) });
  }
};
