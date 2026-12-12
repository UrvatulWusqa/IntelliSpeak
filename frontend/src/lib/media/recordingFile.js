// Rules for a recording chosen on the Upload page (Module 4 spec 2.1, 6.2).
// Pure functions, so they're tested without a browser.

export const MAX_SECONDS = 600;
export const MIN_SECONDS = 120; // shorter talks give too little speech to measure
const LENGTH_GRACE_S = 0.5; // a length shown as 2:00 (formatDuration rounds) is taken, as on the server
export const MAX_ORIGINAL_BYTES = 100 * 1024 * 1024; // uploaded as-is when the browser can't compress (FR7.2)
export const MAX_COMPRESSED_BYTES = 110 * 1024 * 1024;
export const LONGEST_SIDE = 1280; // 720p for landscape
export const VIDEO_BITRATE = 1_200_000;
export const AUDIO_BITRATE = 96_000; // the lowest AAC rate the Windows encoder (Media Foundation) takes
export const MAX_FPS = 30;
const COMPRESS_TARGET_BYTES = 100 * 1024 * 1024; // what a constant-bitrate pass aims at
export const TITLE_MAX = 120;

const MIME_BY_EXT = { mp4: 'video/mp4', m4v: 'video/mp4', mov: 'video/quicktime', webm: 'video/webm' };
const MIMES = new Set(Object.values(MIME_BY_EXT));
export const ACCEPT = '.mp4,.m4v,.mov,.webm,video/mp4,video/quicktime,video/webm';

const extension = (name = '') => (name.includes('.') ? name.split('.').pop().toLowerCase() : '');

// The upload content type: the file's own type when it's one we take, else by extension.
export function videoMime(file) {
  const type = (file?.type || '').toLowerCase();
  if (MIMES.has(type)) return type;
  return MIME_BY_EXT[extension(file?.name)] ?? null;
}

// Before reading the file: only the format can be checked.
export function fileProblem(file) {
  if (!file) return 'file_type_invalid';
  return videoMime(file) ? null : 'file_type_invalid';
}

// After reading it (probe): length, sound track, and size when it can't be compressed.
export function probeProblem(info, fileSize) {
  if (!info || !(info.duration > 0)) return 'unreadable';
  if (info.duration > MAX_SECONDS) return 'too_long';
  if (info.duration < MIN_SECONDS - LENGTH_GRACE_S) return 'too_short';
  if (!info.hasAudio) return 'no_audio';
  if (!info.canCompress && fileSize > MAX_ORIGINAL_BYTES) return 'needs_compression';
  return null;
}

export function titleFromName(name = '') {
  const base = name.replace(/\.[^.]+$/, '').replace(/[_]+/g, ' ').replace(/\s+/g, ' ').trim();
  return (base || 'Untitled recording').slice(0, TITLE_MAX);
}

export function titleProblem(title) {
  const t = (title ?? '').trim();
  if (!t) return 'Give the recording a title.';
  if (t.length > TITLE_MAX) return `Keep the title to ${TITLE_MAX} characters.`;
  return null;
}

// Output size for compression: longest side at most 1280, aspect kept, even
// numbers (H.264 needs them), never larger than the original.
export function targetSize(width, height, longest = LONGEST_SIDE) {
  if (!(width > 0 && height > 0)) return { width: 0, height: 0 };
  const scale = Math.min(1, longest / Math.max(width, height));
  const even = (n) => Math.max(2, Math.round((n * scale) / 2) * 2);
  return { width: even(width), height: even(height) };
}

export function formatDuration(seconds) {
  const s = Math.max(0, Math.round(seconds || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

export function formatSize(bytes) {
  if (!bytes) return '0 MB';
  const mb = bytes / (1024 * 1024);
  return mb < 1 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${mb < 10 ? mb.toFixed(1) : Math.round(mb)} MB`;
}

// Video bitrate for compression: 1.2 Mbps, lowered for videos over about 8.9
// minutes so audio and video together come to at most 100 MiB at that rate.
export function videoBitrateFor(duration, audioBitrate = AUDIO_BITRATE) {
  if (!(duration > 0)) return VIDEO_BITRATE;
  const budget = Math.floor((COMPRESS_TARGET_BYTES * 8) / duration - audioBitrate);
  return Math.max(400_000, Math.min(VIDEO_BITRATE, budget));
}
