import { RegistryDialogHeader } from './RegistryDialogHeader';
import { useEffect, useRef, useState } from 'react';
import Hls from 'hls.js';

export default function RegistryLivePlayer({ url, onClose }: { url: string; onClose: () => void }) {
  const video = useRef<HTMLVideoElement>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const element = video.current!;
    if (element.canPlayType('application/vnd.apple.mpegurl')) {
      element.src = url;
      return () => { element.removeAttribute('src'); element.load(); };
    }
    if (!Hls.isSupported()) { setError('Этот браузер не поддерживает HLS'); return; }
    const hls = new Hls();
    hls.loadSource(url);
    hls.attachMedia(element);
    hls.on(Hls.Events.ERROR, (_, data) => {
      if (data.fatal) setError('Поток недоступен. Обновите трансляцию и откройте просмотр повторно.');
    });
    return () => hls.destroy();
  }, [url]);
  return <dialog open aria-labelledby="registry-live-title" style={{ position: 'fixed', inset: 0, zIndex: 2000, width: 'min(900px, 95vw)' }}>
    <RegistryDialogHeader title="Просмотр потока" titleId="registry-live-title" onClose={onClose} />
    {error && <p role="alert">{error}</p>}
    <video ref={video} controls autoPlay muted playsInline style={{ width: '100%' }}
      onError={() => setError('Не удалось открыть видеопоток')} />
  </dialog>;
}
