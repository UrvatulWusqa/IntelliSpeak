// PUT to a presigned R2 link (Module 4 spec 6.2 step 5). XMLHttpRequest, not
// fetch, because it reports upload progress. A network error is retried once;
// an HTTP error (for example an expired link, 403) is not. Abort with the
// AbortSignal (Cancel).

export class UploadError extends Error {
  constructor(code, status = 0) {
    super(code);
    this.code = code; // upload_failed, upload_expired or aborted
    this.status = status;
  }
}

function putOnce({ url, headers = {}, body, onProgress, signal, createXhr }) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new UploadError('aborted'));
      return;
    }
    const xhr = createXhr();
    const abort = () => xhr.abort();
    signal?.addEventListener('abort', abort, { once: true });
    const done = () => signal?.removeEventListener('abort', abort);

    xhr.open('PUT', url);
    Object.entries(headers).forEach(([name, value]) => xhr.setRequestHeader(name, value));
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total);
    };
    xhr.onload = () => {
      done();
      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress?.(1);
        resolve({ etag: xhr.getResponseHeader('ETag') });
      } else {
        reject(new UploadError(xhr.status === 403 ? 'upload_expired' : 'upload_failed', xhr.status));
      }
    };
    xhr.onerror = () => {
      done();
      reject(new UploadError('network', 0));
    };
    xhr.onabort = () => {
      done();
      reject(new UploadError('aborted'));
    };
    xhr.send(body);
  });
}

export async function uploadPut({ url, headers, body, onProgress, signal, createXhr = () => new XMLHttpRequest() }) {
  try {
    return await putOnce({ url, headers, body, onProgress, signal, createXhr });
  } catch (err) {
    if (err.code !== 'network') throw err;
    onProgress?.(0);
    try {
      return await putOnce({ url, headers, body, onProgress, signal, createXhr });
    } catch (again) {
      throw again.code === 'network' ? new UploadError('upload_failed', 0) : again;
    }
  }
}
