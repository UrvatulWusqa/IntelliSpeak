import { describe, expect, it } from 'vitest';
import {
  MAX_IMPORT_BYTES, countsLine, defaultScriptMode, fileExtension, fileProblem, isLegacyPpt, titleFromName,
  uploadContentType, uploadPath,
} from './importFile';

const file = (name, size = 1000) => ({ name, size });

describe('import file checks', () => {
  it('accepts .pptx and .ppt in any case', () => {
    expect(fileExtension('Deck.PPTX')).toBe('pptx');
    expect(fileExtension('old.ppt')).toBe('ppt');
    expect(fileExtension('notes.txt')).toBeNull();
    expect(fileExtension('deck.pptx.zip')).toBeNull();
  });

  it('refuses the wrong type, too large and empty files before uploading', () => {
    expect(fileProblem(file('deck.pptx'))).toBeNull();
    expect(fileProblem(file('deck.key'))).toBe('file_type_invalid');
    expect(fileProblem(file('deck.pptx', MAX_IMPORT_BYTES + 1))).toBe('file_too_large');
    expect(fileProblem(file('deck.pptx', MAX_IMPORT_BYTES))).toBeNull();
    expect(fileProblem(file('deck.pptx', 0))).toBe('file_corrupt');
    expect(fileProblem(null)).toBe('file_type_invalid');
  });

  it('uploads to {user}/{uuid}.{ext} with a type the bucket accepts', () => {
    expect(uploadPath('u1', file('My Deck.PPT'), 'abc')).toBe('u1/abc.ppt');
    expect(uploadContentType(file('a.ppt'))).toBe('application/vnd.ms-powerpoint');
    expect(uploadContentType(file('a.pptx'))).toMatch(/presentationml/);
    expect(isLegacyPpt(file('a.ppt'))).toBe(true);
  });

  it('makes a title from the file name', () => {
    expect(titleFromName('FYP_Mid_Evaluation_IntelliSpeak.pptx')).toBe('FYP Mid Evaluation IntelliSpeak');
    expect(titleFromName('  .pptx')).toBe('Imported presentation');
    expect(titleFromName(`${'a'.repeat(250)}.ppt`)).toHaveLength(200);
  });
});

describe('import summary', () => {
  it('starts on AI unless no generations are left', () => {
    expect(defaultScriptMode({ notesCount: 3, generationsLeft: 2 })).toBe('ai');
    expect(defaultScriptMode({ notesCount: 3, generationsLeft: null })).toBe('ai');
    expect(defaultScriptMode({ notesCount: 3, generationsLeft: 0 })).toBe('notes');
    expect(defaultScriptMode({ notesCount: 0, generationsLeft: 0 })).toBe('none');
  });

  it('describes the counts', () => {
    expect(countsLine({ slide_count: 14, notes_count: 9 })).toBe('14 slides · speaker notes on 9 of them');
    expect(countsLine({ slide_count: 1, notes_count: 0 })).toBe('1 slide · no speaker notes');
    expect(countsLine({ slide_count: 3, notes_count: 3 })).toBe('3 slides · speaker notes on all of them');
  });
});
