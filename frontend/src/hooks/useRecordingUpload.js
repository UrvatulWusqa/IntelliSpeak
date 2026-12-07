import { useSyncExternalStore } from 'react';
import { apiDelete, apiPost } from '../lib/api';
import { createMediaWorker } from '../lib/media/mediaWorker';
import { createUploadController } from '../lib/media/uploadController';
import { uploadPut } from '../lib/media/uploadPut';

let controller = null;

// One upload controller for the whole app, so an upload outlives the page (FR4.1.8).
export function getUploadController() {
  if (!controller) {
    controller = createUploadController({
      api: { post: apiPost, delete: apiDelete },
      put: uploadPut,
      createWorker: () => createMediaWorker(),
    });
  }
  return controller;
}

// The Upload page's state (spec 8.2) and the controller's actions.
export default function useRecordingUpload() {
  const ctl = getUploadController();
  const state = useSyncExternalStore(ctl.subscribe, ctl.getState);
  return [state, ctl];
}
