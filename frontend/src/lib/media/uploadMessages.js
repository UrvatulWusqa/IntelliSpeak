// Upload page wording (Module 4 spec 5.3, 2.1). Codes Module 2 also uses
// (file_too_large, not_found, file_type_invalid) mean something different here,
// so the upload page reads this map first.
import { errorMessage } from '../errorMessages';

const MESSAGES = {
  file_type_invalid: 'Choose an MP4, MOV or WebM video.',
  too_long: 'Recordings can be up to 10 minutes. Trim the video and try again.',
  no_audio: 'This video has no sound track, so there’s nothing to analyse.',
  unreadable: 'We couldn’t read this video. Try another file.',
  needs_compression: 'This video is over 100 MB and this browser can’t compress it. Use Chrome or Edge, or compress the video first.',
  cannot_compress: 'This browser can’t compress the video. Use Chrome or Edge, or compress the video first.',
  file_too_large: 'This file is too large. Try compressing it first.',
  not_found: 'We couldn’t find that recording.',
  consent_required: 'Please confirm you agree to the recording being stored for analysis.',
  upload_missing: 'The upload didn’t finish. Please try again.',
  upload_failed: 'The upload didn’t finish. Check your connection and try again.',
  upload_expired: 'The upload link expired. Please try again.',
  audio_invalid: 'We couldn’t read the audio from this video.',
  video_invalid: 'We couldn’t use this video file. Try an MP4, MOV or WebM video.',
  analysis_busy: 'Analysis is paused until the monthly allowance resets.',
  storage_unavailable: 'Uploads are unavailable right now. Try again in a minute.',
};

export function uploadErrorMessage(code, data = {}) {
  return MESSAGES[code] ?? errorMessage({ code, data });
}

// Shown on the progress bar, with a percentage where one is known.
export const STAGE_LABELS = {
  preparing_audio: 'Preparing audio',
  uploading_audio: 'Uploading audio',
  compressing_video: 'Compressing video',
  uploading_video: 'Uploading video',
};

// The single progress bar's position (FR4.1.6) across all stages.
// Compression takes most of the time, so it gets most of the bar.
const WEIGHTS = {
  compressed: { preparing_audio: 0.15, uploading_audio: 0.1, compressing_video: 0.55, uploading_video: 0.2 },
  original: { preparing_audio: 0.25, uploading_audio: 0.15, uploading_video: 0.6 },
};

export function overallProgress(status, progress, compressed) {
  const weights = WEIGHTS[compressed ? 'compressed' : 'original'];
  let total = 0;
  for (const [stage, weight] of Object.entries(weights)) {
    if (stage === status) return total + weight * Math.min(1, Math.max(0, progress || 0));
    total += weight;
  }
  return status === 'done' ? 1 : 0;
}
