import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, LoaderCircle, ShieldCheck } from 'lucide-react';
import { usePageMeta } from '../components/PageMeta';
import { Alert } from '../components/FormField';
import ImportDropzone from '../components/content/ImportDropzone';
import ImportSummary from '../components/content/ImportSummary';
import ScriptModeOptions from '../components/content/ScriptModeOptions';
import { useAuth } from '../context/AuthContext';
import useUsage, { remaining } from '../hooks/useUsage';
import { apiDelete, apiPost } from '../lib/api';
import { errorMessage } from '../lib/errorMessages';
import {
  defaultScriptMode, fileProblem, isLegacyPpt, titleFromName, uploadContentType, uploadPath,
} from '../lib/importFile';
import { supabase } from '../lib/supabase';
import { suggestedMinutes } from '../lib/timing';

const BREADCRUMB = [{ label: 'Presentations', to: '/presentations' }, { label: 'Import PPTX' }];

const STEP_TEXT = {
  uploading: 'Uploading your file…',
  converting: 'Converting your .ppt file…',
  analyzing: 'Reading your slides…',
};

// M2-5 (FR2.5): upload a deck, check what we found, choose how the script is
// made, then import. The file goes to private Storage first; the server checks
// it and reads its text.
export default function ImportPage() {
  usePageMeta({ title: 'Import PPTX', breadcrumb: BREADCRUMB });
  const navigate = useNavigate();
  const { user } = useAuth();
  const { usage, refresh } = useUsage();
  const [step, setStep] = useState('choose'); // choose | uploading | converting | analyzing | summary | importing
  const [file, setFile] = useState(null);
  const [result, setResult] = useState(null); // the analyze reply
  const [mode, setMode] = useState('ai');
  const [modeTouched, setModeTouched] = useState(false);
  const [duration, setDuration] = useState(5);
  const [replacing, setReplacing] = useState(false);
  const [error, setError] = useState('');
  const left = remaining(usage, 'generation');

  // The default mode follows what's possible until the user picks one.
  useEffect(() => {
    if (!result || modeTouched) return;
    setMode(defaultScriptMode({ notesCount: result.notes_count, generationsLeft: left }));
  }, [result, left, modeTouched]);

  const read = async (chosen) => {
    setError('');
    const problem = fileProblem(chosen);
    if (problem) {
      setError(errorMessage({ code: problem, data: {} }));
      return;
    }
    setFile(chosen);
    setStep('uploading');
    const path = uploadPath(user.id, chosen);
    const { error: uploadError } = await supabase.storage.from('presentation-uploads')
      .upload(path, chosen, { contentType: uploadContentType(chosen), upsert: false });
    if (uploadError) {
      setError(errorMessage({ code: Number(uploadError.statusCode) === 413 ? 'file_too_large' : 'upload_failed', data: {} }));
      setStep('choose');
      return;
    }
    setStep(isLegacyPpt(chosen) ? 'converting' : 'analyzing');
    try {
      const body = await apiPost('/api/content/imports/analyze', { storage_path: path, original_name: chosen.name });
      setResult(body);
      setDuration(suggestedMinutes(body.slide_count));
      setModeTouched(false);
      setStep('summary');
    } catch (err) {
      setError(errorMessage(err));
      setStep('choose');
    }
  };

  const replace = async () => {
    setReplacing(true);
    setError('');
    try {
      await apiDelete(`/api/content/imports/${result.import_id}`);
    } catch {
      // Not worth stopping for: an upload that isn't imported is deleted after 24 hours.
    }
    setReplacing(false);
    setResult(null);
    setFile(null);
    setStep('choose');
  };

  const commit = async () => {
    setError('');
    setStep('importing');
    try {
      const body = await apiPost(`/api/content/imports/${result.import_id}/commit`, {
        title: titleFromName(file.name),
        script_mode: mode,
        ...(mode === 'ai' ? { duration_min: duration } : {}),
      });
      navigate(`/presentations/${body.presentation_id}`);
    } catch (err) {
      setError(errorMessage(err));
      setStep('summary');
      refresh();
    }
  };

  const working = step in STEP_TEXT;

  return (
    <div className="content-page content-narrow import-page">
      <header className="import-head">
        <h1>Import your slides</h1>
        <p className="muted">We read the text and speaker notes so you can practise with your own deck.</p>
      </header>

      {error && <Alert kind="error">{error}</Alert>}

      {step === 'choose' && <ImportDropzone onFile={read} describedBy="import-privacy" />}

      {working && (
        <section className="card import-working" aria-live="polite">
          <LoaderCircle size={24} aria-hidden="true" className="spin" />
          <div>
            <p className="import-file-name">{file?.name}</p>
            <p className="small muted">{STEP_TEXT[step]}</p>
          </div>
        </section>
      )}

      {(step === 'summary' || step === 'importing') && result && (
        <>
          <ImportSummary name={file.name} result={result} onReplace={replace} replacing={replacing}
            disabled={step === 'importing'} />
          <ScriptModeOptions value={mode} onChange={(m) => { setMode(m); setModeTouched(true); }}
            duration={duration} onDuration={setDuration} usage={usage} notesCount={result.notes_count}
            disabled={step === 'importing'} />
          <div className="form-footer import-footer">
            <button type="button" className="btn btn-primary btn-lg" onClick={commit}
              disabled={step === 'importing' || replacing || (mode === 'ai' && left === 0)}>
              {step === 'importing' ? 'Importing…' : <>Import <ArrowRight size={18} aria-hidden="true" /></>}
            </button>
          </div>
        </>
      )}

      <p id="import-privacy" className="small muted privacy-note">
        <ShieldCheck size={16} aria-hidden="true" />
        <span>
          Your file is stored privately and only you can open it. Its text is sent to Google’s Gemini AI only if you
          choose “Write it with AI”. On the free plan, Google may use prompts to improve its products.
        </span>
      </p>
    </div>
  );
}
