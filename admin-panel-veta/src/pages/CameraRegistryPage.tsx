import { createPortal } from 'react-dom';
import type { YandexPoint } from '@/maps/yandex';
import { canUseTraining } from '@/auth/trainingAccess';
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { CameraTraining, useTrainingCapabilities } from '@/features/camera-training/CameraTraining';
import CameraModules from '@/features/camera-training/CameraModules';
import { useSessionStore } from '@/auth/sessionStore';

const RegistryLivePlayer = lazy(() => import('@/features/camera-training/RegistryLivePlayer'));

const RegistryCardMap = lazy(() => import('@/features/camera-registry/RegistryCardMap'));

type CardMap = { host: HTMLElement; id: number; point: YandexPoint | null };

function saveMapPoint(host: HTMLElement, point: YandexPoint): Promise<YandexPoint> {
  return new Promise((resolve, reject) => {
    const event = new CustomEvent('registry-map-save', {
      cancelable: true,
      detail: { point, resolve, reject },
    });
    if (host.dispatchEvent(event)) reject(new Error('Карта закрыта. Откройте карточку снова.'));
  });
}

export default function CameraRegistryPage({ active }: { active: boolean }) {
  const [modulesCamera, setModulesCamera] = useState<{ id: number; nonce: number } | null>(null);
  const [cardMap, setCardMap] = useState<CardMap | null>(null);
  const [liveUrl, setLiveUrl] = useState<string | null>(null);
  const frame = useRef<HTMLIFrameElement>(null);
  const [frameLoadId] = useState(() => Date.now().toString(36));
  const capabilities = useTrainingCapabilities('registry-cameras');
  const canTrain = useSessionStore(s => canUseTraining(s.user));
  const canManage = useSessionStore(s => s.hasPermission('admin.camera_registry.manage'));
  const [selected, setSelected] = useState<{ id: number; title: string; nonce: number } | null>(null);
  function notifyVisibility() {
    frame.current?.contentWindow?.postMessage({ type: 'registry-visibility', active }, location.origin);
  }
  useEffect(() => {
    notifyVisibility();
    if (!active) {
      setModulesCamera(null);
      setCardMap(null);
      setLiveUrl(null);
      setSelected(null);
    }
  }, [active]);

  useEffect(() => {
    function receive(event: MessageEvent) {
      if (!active || event.origin !== location.origin || event.source !== frame.current?.contentWindow) return;
      const message = event.data;
      if (message?.type === 'registry-map') {
        if (message.id === null) {
          setCardMap(null);
          return;
        }
        const host = frame.current?.contentDocument?.getElementById('registry-card-map');
        if (!host || !Number.isSafeInteger(message.id) || message.id < 1
            || host.dataset.cameraId !== String(message.id)) return;
        const { lat, lon } = message;
        const point: YandexPoint | null = Number.isFinite(lat) && Number.isFinite(lon)
          && Math.abs(lat) <= 90 && Math.abs(lon) <= 180 ? [lat, lon] : null;
        setCardMap({ host, id: message.id, point });
        return;
      }
      if (message?.type === 'registry-modules' && Number.isSafeInteger(message.id) && message.id > 0) {
        setModulesCamera({ id: message.id, nonce: Date.now() }); return;
      }
      if (message?.type === 'registry-live' && typeof message.url === 'string') {
        const url = new URL(message.url, location.origin);
        if (url.origin === location.origin && /^\/camera-registry\/cv\/\d+\/hls\/index\.m3u8$/.test(url.pathname)) setLiveUrl(url.href);
        return;
      }
      if (!canTrain || message?.type !== 'registry-training' || !Number.isSafeInteger(message.id) || message.id < 1) return;
      setSelected({ id: message.id, title: String(message.title || `Камера #${message.id}`), nonce: Date.now() });
    }
    window.addEventListener('message', receive);
    return () => window.removeEventListener('message', receive);
  }, [active, canTrain]);
  return <div className="camera-registry-page" hidden={!active}>
    {active && modulesCamera && <CameraModules key={modulesCamera.nonce} cameraId={modulesCamera.id} canManage={canManage} onChange={() => frame.current?.contentWindow?.postMessage(
      { type: 'registry-modules-changed' }, location.origin)} onClose={() => setModulesCamera(null)} />}
    {active && liveUrl && <Suspense fallback={<p>Загрузка плеера…</p>}><RegistryLivePlayer url={liveUrl} onClose={() => setLiveUrl(null)} /></Suspense>}
    <iframe ref={frame} className="camera-registry-frame" src={`/camera-registry/?v=${frameLoadId}`}
      onLoad={() => { setCardMap(null); notifyVisibility(); }} title="Учёт камер" />
    {active && cardMap && createPortal(
      <Suspense fallback={<div className="registry-card-map-controls" role="status">Загрузка карты…</div>}>
        <RegistryCardMap initialPoint={cardMap.point} canManage={canManage}
          onSave={point => saveMapPoint(cardMap.host, point)} />
      </Suspense>, cardMap.host, String(cardMap.id)
    )}
    {active && selected && capabilities?.enabled && <CameraTraining key={selected.nonce} cameraId={selected.id}
      title={selected.title} scope="registry-cameras" autoOpen readOnly={!canManage} capabilities={capabilities} onClose={() => setSelected(null)} />}
  </div>;
}
