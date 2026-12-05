import { useEffect, useState } from 'react';
import { supabase } from '../../lib/supabase';

const URL_SECONDS = 3600;
const RENEW_AFTER_MS = (URL_SECONDS - 300) * 1000; // 5 minutes before it expires

// An imported slide's picture (FR2.5.7, FR2.9.6), through a signed URL that is
// renewed before it expires. Until it loads, or if it can't, `children` (the
// text preview) is shown instead.
export default function SlideImage({ path, alt, children }) {
  const [url, setUrl] = useState(null);
  const [failed, setFailed] = useState(false);
  const [round, setRound] = useState(0); // bumps to fetch a fresh URL

  useEffect(() => {
    let live = true;
    setFailed(false);
    supabase.storage.from('slide-images').createSignedUrl(path, URL_SECONDS).then(({ data, error }) => {
      if (!live) return;
      if (error || !data?.signedUrl) setFailed(true);
      else setUrl(data.signedUrl);
    });
    const renew = setTimeout(() => setRound((r) => r + 1), RENEW_AFTER_MS);
    return () => {
      live = false;
      clearTimeout(renew);
    };
  }, [path, round]);

  if (failed) return children;
  return (
    <div className="slide-image">
      {url ? (
        <img src={url} alt={alt} onError={() => (round === 0 ? setRound(1) : setFailed(true))} />
      ) : <span className="skeleton slide-image-loading" aria-hidden="true" />}
    </div>
  );
}
