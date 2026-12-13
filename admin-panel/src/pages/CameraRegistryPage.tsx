import { canUseTraining } from '@/auth/trainingAccess';
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { CameraTraining, useTrainingCapabilities } from '@/features/camera-training/CameraTraining';
import CameraModules from '@/features/camera-training/CameraModules';
import { useSessionStore } from '@/auth/sessionStore';

const RegistryLivePlayer = lazy(() => import('@/features/camera-training/RegistryLivePlayer'));

export default function CameraRegistryPage() {
  const [modulesCamera, setModulesCamera] = useState<{ id: number; nonce: number } | null>(null);
  const [liveUrl, setLiveUrl] = useState<string | null>(null);
  const frame = useRef<HTMLIFrameElement>(null);
  const capabilities = useTrainingCapabilities('registry-cameras');
  const canTrain = useSessionStore(s => canUseTraining(s.user));
  const canManage = useSessionStore(s => s.hasPermission('admin.camera_registry.manage'));
  const [selected, setSelected] = useState<{ id: number; title: string; nonce: number } | null>(null);
  useEffect(() => {
    function receive(event: MessageEvent) {
      if (event.origin !== location.origin || event.source !== frame.current?.contentWindow) return;
      const message = event.data;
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
  }, [canTrain]);
  return <>
    {modulesCamera && <CameraModules key={modulesCamera.nonce} cameraId={modulesCamera.id} canManage={canManage} onClose={() => setModulesCamera(null)} />}
    {liveUrl && <Suspense fallback={<p>Загрузка плеера…</p>}><RegistryLivePlayer url={liveUrl} onClose={() => setLiveUrl(null)} /></Suspense>}
    <iframe ref={frame} className="camera-registry-frame" src="/camera-registry/" title="Учёт камер" />
    {selected && capabilities?.enabled && <CameraTraining key={selected.nonce} cameraId={selected.id}
      title={selected.title} scope="registry-cameras" autoOpen readOnly={!canManage} capabilities={capabilities} />}
  </>;
}
