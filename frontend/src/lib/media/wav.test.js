import { describe, expect, it } from 'vitest';
import { makeWav } from './testWav';
import { isUploadWav, readWavHeader, wavDuration } from './wav';

describe('WAV header', () => {
  it('reads a 16 kHz mono 16-bit file and its length', () => {
    const buf = makeWav({ seconds: 2.5 });
    const h = readWavHeader(buf);
    expect(h).toMatchObject({ channels: 1, sampleRate: 16000, bits: 16, dataOffset: 44, dataSize: 80000 });
    expect(isUploadWav(h)).toBe(true);
    expect(wavDuration(h, buf.byteLength)).toBeCloseTo(2.5, 5);
  });

  it('walks past extra chunks before data', () => {
    const buf = makeWav({ seconds: 1, extra: [{ id: 'LIST', size: 26 }, { id: 'junk', size: 3 }] });
    const h = readWavHeader(buf);
    expect(h.dataOffset).toBe(44 + 34 + 12);
    expect(wavDuration(h, buf.byteLength)).toBeCloseTo(1, 5);
  });

  it('uses the file size when the data size is unknown', () => {
    for (const dataSize of [0, 0xffffffff]) {
      const buf = makeWav({ seconds: 3, dataSize });
      expect(wavDuration(readWavHeader(buf), buf.byteLength)).toBeCloseTo(3, 5);
    }
  });

  it('rejects stereo, 44.1 kHz, 8-bit and non-WAV data', () => {
    expect(isUploadWav(readWavHeader(makeWav({ channels: 2 })))).toBe(false);
    expect(isUploadWav(readWavHeader(makeWav({ rate: 44100 })))).toBe(false);
    expect(isUploadWav(readWavHeader(makeWav({ bits: 8 })))).toBe(false);
    expect(readWavHeader(new TextEncoder().encode('not a wav file at all').buffer)).toBeNull();
    expect(isUploadWav(null)).toBe(false);
  });
});
