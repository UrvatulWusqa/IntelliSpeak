// Browser preparation of a recording with Mediabunny (Module 4 spec 6.2).
// Runs inside the media Web Worker; files are read in pieces, never whole.
//
//   probe        length, tracks, size and whether H.264 can be encoded here
//   extractWav   16 kHz mono 16-bit PCM WAV, levels untouched (loudness is measured later)
//   compressVideo  MP4, H.264, longest side 1280, at most 30 fps, about 1.2 Mbps
//                  (a constant-bitrate second pass if the first is over 110 MiB),
//                  with a 96 kbps AAC track for playback (Opus where AAC can't be encoded)
//
// Resampling is done by Mediabunny rather than OfflineAudioContext, which
// doesn't exist in workers.

import {
  ALL_FORMATS, BlobSource, BufferTarget, Conversion, Input, Mp4OutputFormat, Output, Quality, WavOutputFormat,
  canEncodeAudio, canEncodeVideo,
} from 'mediabunny';
import {
  AUDIO_BITRATE, MAX_COMPRESSED_BYTES, MAX_FPS, VIDEO_BITRATE, targetSize, videoBitrateFor,
} from './recordingFile';

export class PrepareError extends Error {
  constructor(code, detail = '') {
    super(detail || code);
    this.code = code; // unreadable, no_audio, cannot_compress
  }
}

const open = (file) => new Input({ source: new BlobSource(file), formats: ALL_FORMATS });

async function withInput(file, fn) {
  const input = open(file);
  try {
    return await fn(input);
  } catch (err) {
    if (err instanceof PrepareError) throw err;
    throw new PrepareError('unreadable', String(err?.message || err));
  } finally {
    input.dispose?.();
  }
}

export function probe(file) {
  return withInput(file, async (input) => {
    const [duration, audio, video] = await Promise.all([
      input.computeDuration(), input.getPrimaryAudioTrack(), input.getPrimaryVideoTrack(),
    ]);
    const width = video?.displayWidth ?? 0;
    const height = video?.displayHeight ?? 0;
    let fps = 0;
    if (video) {
      try {
        fps = (await video.computePacketStats(120)).averagePacketRate || 0;
      } catch {
        fps = 0;
      }
    }
    const size = targetSize(width, height);
    const canCompress = Boolean(video) && size.width > 0
      && await canEncodeVideo('avc', { width: size.width, height: size.height, bitrate: VIDEO_BITRATE });
    return { duration, hasAudio: Boolean(audio), hasVideo: Boolean(video), width, height, fps, canCompress };
  });
}

async function run(conversion, onProgress) {
  if (!conversion.isValid) {
    const reasons = conversion.discardedTracks.map((t) => t.reason).join(', ');
    throw new PrepareError('unreadable', reasons);
  }
  if (onProgress) conversion.onProgress = (p) => onProgress(Math.min(1, Math.max(0, p)));
  await conversion.execute();
}

export function extractWav(file, onProgress) {
  return withInput(file, async (input) => {
    if (!(await input.getPrimaryAudioTrack())) throw new PrepareError('no_audio');
    const output = new Output({ format: new WavOutputFormat(), target: new BufferTarget() });
    const conversion = await Conversion.init({
      input, output, tracks: 'primary',
      video: { discard: true },
      audio: { numberOfChannels: 1, sampleRate: 16000, codec: 'pcm-s16', forceTranscode: true },
    });
    await run(conversion, onProgress);
    return new Blob([output.target.buffer], { type: 'audio/wav' });
  });
}

function encodeVideo(file, info, { width, height, bitrate, constant, aac }, onProgress) {
  return withInput(file, async (input) => {
    const output = new Output({ format: new Mp4OutputFormat({ fastStart: 'in-memory' }), target: new BufferTarget() });
    const conversion = await Conversion.init({
      input, output, tracks: 'primary',
      video: {
        codec: 'avc', width, height, fit: 'fill', forceTranscode: true,
        bitrate: constant ? new Quality({ bitrate, bitrateMode: 'constant' }) : bitrate,
        // No hardwareAcceleration: in Chromium 'prefer-hardware' means hardware only, which
        // fails for inputs with no hardware decoder (VP8 WebM on Windows).
        keyFrameInterval: 2,
        ...(info.fps > MAX_FPS ? { frameRate: MAX_FPS } : {}),
      },
      audio: { codec: aac ? 'aac' : 'opus', bitrate: AUDIO_BITRATE },
    });
    await run(conversion, onProgress);
    return new Blob([output.target.buffer], { type: 'video/mp4' });
  });
}

// Variable bitrate first: simple video (most talks) comes out far below the
// target. But on busy video the encoder ignores the target (a 10-minute 1080p
// test came out at 1.6 Mbps, 122 MB, whatever the target), so if the result is
// over the upload limit, encode again at constant bitrate, which lands on it
// (the same test: 97 MB).
export async function compressVideo(file, info, onProgress) {
  const { width, height } = targetSize(info.width, info.height);
  if (!width) throw new PrepareError('cannot_compress');
  const aac = await canEncodeAudio('aac', { bitrate: AUDIO_BITRATE });
  const settings = { width, height, bitrate: videoBitrateFor(info.duration), aac };
  let first = await encodeVideo(file, info, settings, onProgress);
  if (first.size <= MAX_COMPRESSED_BYTES) return first;
  first = null; // let the oversized copy go before the second pass
  onProgress?.(0);
  return encodeVideo(file, info, { ...settings, constant: true }, onProgress);
}
