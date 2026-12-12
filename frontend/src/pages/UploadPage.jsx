import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { ArrowRight, CircleCheck, ShieldCheck } from 'lucide-react';
import { usePageMeta } from '../components/PageMeta';
import FormField, { Alert } from '../components/FormField';
import ConsentField from '../components/upload/ConsentField';
import RecordingFileCard from '../components/upload/RecordingFileCard';
import ReferenceScriptSelect from '../components/upload/ReferenceScriptSelect';
import StageProgress from '../components/upload/StageProgress';
import UploadDropzone from '../components/upload/UploadDropzone';
import { useAuth } from '../context/AuthContext';
import usePresentations from '../hooks/usePresentations';
import useAnalysisUsage from '../hooks/useAnalysisUsage';
import useRecordingUpload from '../hooks/useRecordingUpload';
import { TITLE_MAX, titleFromName, titleProblem } from '../lib/media/recordingFile';
import { ACTIVE } from '../lib/media/uploadController';
import { allowanceNotice, uploadErrorMessage } from '../lib/media/uploadMessages';

// M7 Upload Recording (Module 4 spec 2.1, 8.2): choose a video, name it, agree
// to it being stored, then Upload & analyze. The browser makes the WAV and the
// 720p copy; the audio goes first so analysis starts while the video uploads.
export default function UploadPage() {
  usePageMeta({ title: 'Upload video' });
  const navigate = useNavigate();
  const { user } = useAuth();
  const { presentations, state: listState } = usePresentations(user?.id);
  const [upload, ctl] = useRecordingUpload();
  const [title, setTitle] = useState('');
  const [titleTouched, setTitleTouched] = useState(false);
  const [presentationId, setPresentationId] = useState('');
  const [consent, setConsent] = useState(false);
  const allowance = allowanceNotice(useAnalysisUsage());

  const { status, file, info, error } = upload;
  const active = ACTIVE.has(status);
  const hasForm = Boolean(file) && (status === 'checking' || status === 'ready' || status === 'error');

  // A cancelled upload leaves nothing to show when the user comes back.
  useEffect(() => {
    if (status === 'cancelled') ctl.reset();
  }, [status, ctl]);

  // The title follows the chosen file (FR4.1.3).
  useEffect(() => {
    if (file) {
      setTitle(titleFromName(file.name));
      setTitleTouched(false);
    }
  }, [file]);

  const goBack = () => {
    if (window.history.state?.idx > 0) navigate(-1);
    else navigate('/dashboard');
  };

  const cancel = async () => {
    if (active) await ctl.cancel();
    else ctl.reset();
    goBack();
  };

  const startOver = () => {
    ctl.reset();
    setConsent(false);
    setPresentationId('');
  };

  const titleError = titleTouched ? titleProblem(title) : null;
  const blocked = allowance?.kind === 'blocked';
  const canStart = (status === 'ready' || status === 'error') && Boolean(info) && !titleProblem(title) && consent
    && !blocked;
  const compressed = Boolean(info?.canCompress);

  return (
    <div className="content-page content-narrow import-page upload-page">
      <header className="import-head">
        <p className="eyebrow">Upload journey</p>
        <h1>Upload an existing recording</h1>
        <p className="muted">
          We’ll analyse how you speak and prepare feedback. Once the audio has uploaded you can leave this page.
        </p>
      </header>

      {error && <Alert kind="error">{uploadErrorMessage(error, upload.errorData)}</Alert>}
      {/* This month's Modal allowance (spec 6.1): a note when few analyses are left, and no
          upload once it's used up (the same message the server gives). */}
      {allowance && status !== 'done' && !active && error !== 'analysis_busy' && (
        <Alert kind={blocked ? 'warning' : 'info'}>{allowance.message}</Alert>
      )}

      {!file && status !== 'done' && <UploadDropzone onFile={ctl.choose} describedBy="upload-privacy" />}

      {file && status !== 'done' && (
        <RecordingFileCard file={file} info={info} checking={status === 'checking'}
          onReplace={hasForm ? startOver : null} disabled={status === 'checking'} />
      )}

      {hasForm && (
        <section className="card upload-form">
          <FormField id="recording-title" label="Title" error={titleError}>
            <input id="recording-title" value={title} maxLength={TITLE_MAX + 20}
              onChange={(e) => setTitle(e.target.value)} onBlur={() => setTitleTouched(true)}
              aria-invalid={Boolean(titleError)} aria-describedby={titleError ? 'recording-title-error' : undefined} />
          </FormField>
          <ReferenceScriptSelect presentations={presentations} state={listState} value={presentationId}
            onChange={setPresentationId} />
          <ConsentField checked={consent} onChange={setConsent} />
        </section>
      )}

      {active && (
        <section className="card upload-working" aria-label="Upload progress">
          <StageProgress status={status} progress={upload.progress} compressed={compressed} />
          {upload.analysisStarted ? (
            <p className="small upload-started">
              <CircleCheck size={16} aria-hidden="true" />
              <span>
                Analysis has started. You can <Link to="/dashboard">open the Dashboard</Link> now; keep this tab open
                until the video has uploaded.
              </span>
            </p>
          ) : (
            <p className="small muted">Keep this page open until the audio has uploaded.</p>
          )}
        </section>
      )}

      {status === 'done' && (
        <section className="card upload-done" aria-live="polite">
          <CircleCheck size={28} aria-hidden="true" className="import-ok" />
          <div>
            <h2>Your recording is being analysed</h2>
            <p className="muted">
              Follow its progress under Active analysis on the Dashboard, or
              {' '}{upload.sessionId ? <Link to={`/reports/${upload.sessionId}`}>open the report page</Link> : 'on the report page'}.
              {' '}We’ll send a notification when the report is ready.
            </p>
            {upload.videoError && (
              <Alert kind="warning">
                The video didn’t upload, so playback won’t be available in the report. The speech analysis still runs.
                {' '}{uploadErrorMessage(upload.videoError)}
              </Alert>
            )}
          </div>
        </section>
      )}

      <div className="form-footer upload-footer">
        {status === 'done' ? (
          <>
            <button type="button" className="btn btn-outline" onClick={startOver}>Upload another</button>
            <Link to="/dashboard" className="btn btn-primary btn-lg">
              Go to the Dashboard <ArrowRight size={18} aria-hidden="true" />
            </Link>
          </>
        ) : (
          <>
            <button type="button" className="btn btn-outline" onClick={cancel}>Cancel</button>
            {!active && (
              <button type="button" className="btn btn-primary btn-lg" disabled={!canStart}
                onClick={() => ctl.start({ title, presentationId: presentationId || null })}>
                Upload &amp; analyze <ArrowRight size={18} aria-hidden="true" />
              </button>
            )}
          </>
        )}
      </div>

      <p id="upload-privacy" className="small muted privacy-note">
        <ShieldCheck size={16} aria-hidden="true" />
        <span>
          The video is prepared in your browser and stored privately, and only you can open it. The audio is sent to
          our analysis server (Modal) to be transcribed; nothing from it is sent to Gemini or any other AI service.
        </span>
      </p>
    </div>
  );
}
