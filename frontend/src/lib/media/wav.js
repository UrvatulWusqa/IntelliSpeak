// Reads a WAV header, the same way the backend checks uploads (Module 4 spec
// 5.2), so the duration sent with POST /api/recordings is the duration the
// server will measure.

export function readWavHeader(buffer) {
  const view = new DataView(buffer instanceof ArrayBuffer ? buffer : buffer.buffer);
  const text = (at) => String.fromCharCode(view.getUint8(at), view.getUint8(at + 1), view.getUint8(at + 2), view.getUint8(at + 3));
  if (view.byteLength < 12 || text(0) !== 'RIFF' || text(8) !== 'WAVE') return null;
  let fmt = null;
  let pos = 12;
  while (pos + 8 <= view.byteLength) {
    const id = text(pos);
    const size = view.getUint32(pos + 4, true);
    const body = pos + 8;
    if (id === 'fmt ' && body + 16 <= view.byteLength) {
      fmt = {
        format: view.getUint16(body, true),
        channels: view.getUint16(body + 2, true),
        sampleRate: view.getUint32(body + 4, true),
        bits: view.getUint16(body + 14, true),
      };
    } else if (id === 'data') {
      if (!fmt) return null;
      return { ...fmt, dataOffset: body, dataSize: size };
    }
    pos = body + size + (size % 2);
  }
  return null;
}

export function wavDuration(header, totalBytes) {
  if (!header) return 0;
  const available = Math.max(totalBytes - header.dataOffset, 0);
  const data = header.dataSize > 0 && header.dataSize < 0xffffffff ? Math.min(header.dataSize, available) : available;
  return data / (header.sampleRate * header.channels * (header.bits / 8));
}

// True for the format the server accepts: PCM, mono, 16 kHz, 16-bit.
export function isUploadWav(header) {
  return Boolean(header) && header.format === 1 && header.channels === 1 && header.sampleRate === 16000
    && header.bits === 16;
}
