// Builds WAV files for the tests: a RIFF header, optional extra chunks, then data.
export function makeWav({ channels = 1, rate = 16000, bits = 16, seconds = 1, format = 1, extra = [], dataSize } = {}) {
  const bytes = Math.round(seconds * rate) * channels * (bits / 8);
  const extraLen = extra.reduce((n, c) => n + 8 + c.size + (c.size % 2), 0);
  const buf = new ArrayBuffer(12 + 24 + extraLen + 8 + bytes);
  const v = new DataView(buf);
  const tag = (at, s) => [...s].forEach((ch, i) => v.setUint8(at + i, ch.charCodeAt(0)));
  tag(0, 'RIFF');
  v.setUint32(4, buf.byteLength - 8, true);
  tag(8, 'WAVE');
  tag(12, 'fmt ');
  v.setUint32(16, 16, true);
  v.setUint16(20, format, true);
  v.setUint16(22, channels, true);
  v.setUint32(24, rate, true);
  v.setUint32(28, rate * channels * (bits / 8), true);
  v.setUint16(32, channels * (bits / 8), true);
  v.setUint16(34, bits, true);
  let pos = 36;
  for (const c of extra) {
    tag(pos, c.id);
    v.setUint32(pos + 4, c.size, true);
    pos += 8 + c.size + (c.size % 2);
  }
  tag(pos, 'data');
  v.setUint32(pos + 4, dataSize ?? bytes, true);
  return buf;
}
