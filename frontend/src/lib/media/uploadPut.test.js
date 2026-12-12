import { describe, expect, it } from 'vitest';
import { uploadPut } from './uploadPut';

// A stand-in XMLHttpRequest: each test scripts what the "network" does.
function fakeXhrs(script) {
  const made = [];
  const createXhr = () => {
    const xhr = {
      upload: {}, headers: {}, status: 0,
      open(method, url) { Object.assign(xhr, { method, url }); },
      setRequestHeader(k, v) { xhr.headers[k] = v; },
      getResponseHeader: (name) => (name === 'ETag' ? '"abc"' : null),
      send(body) { xhr.body = body; script(xhr, made.length - 1); },
      abort() { xhr.onabort?.(); },
    };
    made.push(xhr);
    return xhr;
  };
  return { made, createXhr };
}

const ok = (xhr) => queueMicrotask(() => {
  xhr.upload.onprogress?.({ lengthComputable: true, loaded: 50, total: 100 });
  xhr.status = 200;
  xhr.onload();
});

describe('uploadPut', () => {
  it('PUTs with the signed headers and reports progress', async () => {
    const { made, createXhr } = fakeXhrs(ok);
    const seen = [];
    const res = await uploadPut({
      url: 'https://r2/x', headers: { 'Content-Type': 'audio/wav' }, body: 'b', onProgress: (p) => seen.push(p), createXhr,
    });
    expect(res.etag).toBe('"abc"');
    expect(made[0]).toMatchObject({ method: 'PUT', url: 'https://r2/x', body: 'b', headers: { 'Content-Type': 'audio/wav' } });
    expect(seen).toEqual([0.5, 1]);
  });

  it('retries a network error once', async () => {
    const { made, createXhr } = fakeXhrs((xhr, i) => (i === 0 ? queueMicrotask(() => xhr.onerror()) : ok(xhr)));
    await uploadPut({ url: 'u', body: 'b', createXhr });
    expect(made).toHaveLength(2);
  });

  it('gives up after a second network error', async () => {
    const { made, createXhr } = fakeXhrs((xhr) => queueMicrotask(() => xhr.onerror()));
    await expect(uploadPut({ url: 'u', body: 'b', createXhr })).rejects.toMatchObject({ code: 'upload_failed' });
    expect(made).toHaveLength(2);
  });

  it('does not retry HTTP errors; 403 means the link expired', async () => {
    const status = (code) => (xhr) => queueMicrotask(() => { xhr.status = code; xhr.onload(); });
    let x = fakeXhrs(status(403));
    await expect(uploadPut({ url: 'u', body: 'b', createXhr: x.createXhr })).rejects.toMatchObject({ code: 'upload_expired' });
    expect(x.made).toHaveLength(1);
    x = fakeXhrs(status(500));
    await expect(uploadPut({ url: 'u', body: 'b', createXhr: x.createXhr })).rejects.toMatchObject({ code: 'upload_failed', status: 500 });
  });

  it('stops when aborted', async () => {
    const { createXhr } = fakeXhrs(() => {}); // never answers
    const ctl = new AbortController();
    const p = uploadPut({ url: 'u', body: 'b', signal: ctl.signal, createXhr });
    ctl.abort();
    await expect(p).rejects.toMatchObject({ code: 'aborted' });
    await expect(uploadPut({ url: 'u', body: 'b', signal: ctl.signal, createXhr })).rejects.toMatchObject({ code: 'aborted' });
  });
});
