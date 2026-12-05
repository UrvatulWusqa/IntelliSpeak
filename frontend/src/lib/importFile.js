// Browser-side steps of the import (spec 6.7): checks before uploading, the
// upload path, and the defaults the summary starts from.

export const MAX_IMPORT_BYTES = 25 * 1024 * 1024;
export const ACCEPT = '.pptx,.ppt,application/vnd.openxmlformats-officedocument.presentationml.presentation,application/vnd.ms-powerpoint';

const CONTENT_TYPES = {
  pptx: 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
  ppt: 'application/vnd.ms-powerpoint',
};

export function fileExtension(name = '') {
  const match = /\.(pptx|ppt)$/i.exec(name.trim());
  return match ? match[1].toLowerCase() : null;
}

// The same codes the server uses (lib/errorMessages.js), or null when the file can go up.
export function fileProblem(file) {
  if (!file || !fileExtension(file.name)) return 'file_type_invalid';
  if (file.size > MAX_IMPORT_BYTES) return 'file_too_large';
  if (file.size === 0) return 'file_corrupt';
  return null;
}

// presentation-uploads/{user_id}/{uuid}.pptx: the server only accepts this shape.
export function uploadPath(userId, file, id = crypto.randomUUID()) {
  return `${userId}/${id}.${fileExtension(file.name)}`;
}

// Browsers often leave the type empty for .ppt; the bucket only takes these two.
export function uploadContentType(file) {
  return CONTENT_TYPES[fileExtension(file.name)];
}

export const isLegacyPpt = (file) => fileExtension(file?.name) === 'ppt';

// "FYP_Mid_Evaluation_IntelliSpeak.pptx" -> "FYP Mid Evaluation IntelliSpeak".
// The title can be changed in the editor afterwards.
export function titleFromName(name = '') {
  const title = name.replace(/\.(pptx|ppt)$/i, '').replace(/[_]+/g, ' ').replace(/\s+/g, ' ').trim();
  return (title || 'Imported presentation').slice(0, 200);
}

export const SCRIPT_MODES = [
  { key: 'ai', label: 'Write it with AI', hint: 'Based on your slides and notes. Uses 1 AI generation.' },
  { key: 'notes', label: 'Use my speaker notes', hint: 'Slides without notes stay empty for now.' },
  { key: 'none', label: 'No script yet', hint: 'Practise from your slides only.' },
];

// The mode the summary starts on: AI unless it can't be used, then notes if there are any.
export function defaultScriptMode({ notesCount, generationsLeft }) {
  if (generationsLeft !== 0) return 'ai';
  return notesCount > 0 ? 'notes' : 'none';
}

export const DURATIONS = Array.from({ length: 29 }, (_, i) => i + 2); // 2 to 30 minutes

export function countsLine({ slide_count: slides, notes_count: notes }) {
  const s = `${slides} ${slides === 1 ? 'slide' : 'slides'}`;
  if (!notes) return `${s} · no speaker notes`;
  if (notes === slides) return `${s} · speaker notes on all of them`;
  return `${s} · speaker notes on ${notes} of them`;
}
