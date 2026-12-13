import { RegistryDialogHeader } from './RegistryDialogHeader';
import { useEffect, useRef, useState } from 'react';
import { request } from '@/api/http';
import { Button, Field, Input, Select } from '@/components/UiKit';
import { navigate } from '@/router/routes';
import { useStore } from '@/store/useStore';

type Link = { module_code: string; name: string; enabled: boolean; state: string; parking_camera_id: number | null };
type Context = { name: string; city: string | null; lat: number | null; lon: number | null; resolution: string | null };
type Materials = { stream: { url: string; ready: boolean }; snapshot: { url: string }; archives: { job_id: string; kind: string; url: string | null }[] };

export default function CameraModules({ cameraId, canManage, onClose, onChange }: { cameraId: number; canManage: boolean; onClose: () => void; onChange: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [modules, setModules] = useState<{ code: string; name: string }[]>([]);
  const [links, setLinks] = useState<Link[]>([]);
  const [materials, setMaterials] = useState<Materials | null>(null);
  const [code, setCode] = useState('parking');
  const [title, setTitle] = useState('');
  const [address, setAddress] = useState('');
  const [width, setWidth] = useState('');
  const [height, setHeight] = useState('');
  const [lat, setLat] = useState('');
  const [lon, setLon] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const base = `/registry-cameras/${cameraId}`;
  async function refresh() {
    const [items, refs] = await Promise.all([request<Link[]>('GET', base+'/modules'), request<Materials>('GET', base+'/materials')]);
    setLinks(items); setMaterials(refs);
  }
  useEffect(() => {
    dialog.current?.showModal();
    let alive = true;
    Promise.all([request<Context>('GET', base+'/module-context'), request<{ code: string; name: string }[]>('GET', '/analysis-modules')])
      .then(async ([camera, list]) => {
        if (!alive) return;
        setModules(list); setCode(list[0]?.code || ""); setTitle(camera.name); setAddress([camera.city, camera.name].filter(Boolean).join(', '));
        setLat(camera.lat == null ? '' : String(camera.lat)); setLon(camera.lon == null ? '' : String(camera.lon));
        const size = camera.resolution?.match(/^(\d+)[x×](\d+)$/i);
        if (size) { setWidth(size[1]); setHeight(size[2]); }
        await refresh();
      }).catch(e => { if (alive) setError(String(e)); });
    return () => { alive = false; };
  }, [base]);
  async function act(fn: () => Promise<unknown>) {
    setBusy(true); setError(''); setNotice('');
    try { await fn(); onChange(); await refresh(); setNotice('Настройки сохранены'); }
    catch (e) { setError(String(e)); }
    finally { setBusy(false); }
  }
  function openParking(id: number) {
    useStore.getState().setCamera(String(id)); navigate('cameras');
  }
  return <dialog ref={dialog} onCancel={onClose} aria-labelledby="registry-modules-title" style={{ width: 'min(760px, 95vw)', maxHeight: '90vh', overflow: 'auto' }}>
    <RegistryDialogHeader title="Модули анализа" titleId="registry-modules-title" onClose={onClose} />
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    <p>Источник и обучающие материалы управляются в учёте камер. В анализе парковок настраиваются зоны и калибровка.</p>
    {links.map(link => <div className="registry-module-row" key={link.module_code}>
      <span><strong>{link.name}</strong> · {link.enabled ? 'Подключён' : link.state === 'SOURCE_CHANGED' ? 'Адрес изменён — подключите повторно' : 'Отключён'}</span>
      <div className="registry-module-actions">
      {link.parking_camera_id && <Button onClick={() => openParking(link.parking_camera_id!)}>Открыть анализ парковок</Button>}
      {canManage && link.enabled && <Button disabled={busy} onClick={() => act(() => request('DELETE', base+'/modules/'+link.module_code))}>Отключить модуль</Button>}
      </div>
    </div>)}
    {canManage && <form onSubmit={e => { e.preventDefault(); void act(() => request('PUT', base+'/modules/'+code,
      code === 'parking' ? { parking: { title, address, image_width: Number(width), image_height: Number(height), latitude: Number(lat), longitude: Number(lon) } } : {})); }}>
      <Field label="Модуль"><Select value={code} onChange={e => setCode(e.target.value)}>{modules.map(m => <option key={m.code} value={m.code}>{m.name}</option>)}</Select></Field>
      {code === 'parking' && <>
        <Field label="Название"><Input required maxLength={200} value={title} onChange={e => setTitle(e.target.value)} /></Field>
        <Field label="Адрес"><Input required maxLength={500} value={address} onChange={e => setAddress(e.target.value)} /></Field>
        <Field label="Ширина кадра"><Input required type="number" min={1} value={width} onChange={e => setWidth(e.target.value)} /></Field>
        <Field label="Высота кадра"><Input required type="number" min={1} value={height} onChange={e => setHeight(e.target.value)} /></Field>
        <Field label="Широта"><Input required type="number" step="any" min={-90} max={90} value={lat} onChange={e => setLat(e.target.value)} /></Field>
        <Field label="Долгота"><Input required type="number" step="any" min={-180} max={180} value={lon} onChange={e => setLon(e.target.value)} /></Field>
      </>}
      <Button type="submit" disabled={busy || !code}>{links.some(link => link.module_code === code) ? 'Подключить повторно' : 'Подключить модуль'}</Button>
    </form>}
    <h3>Общий живой источник</h3><p>Подключённые модули читают один HLS и текущий JPEG. Серверный модуль передаёт Bearer-токен и X-Analysis-Module со своим кодом. Сохранённые обучающие материалы доступны администратору в разделе «Задачи → Материалы».</p>
    {materials && <>
      <Field label={`HLS · ${materials.stream.ready ? 'готов' : 'подготавливается или отключён'}`}><Input readOnly value={materials.stream.url} /></Field>
      <Field label="Текущий JPEG"><Input readOnly value={materials.snapshot.url} /></Field>
      {materials.archives.filter(a => a.url).map(a => <Field key={a.job_id} label={`${a.kind} — ZIP`}><Input readOnly value={a.url!} /></Field>)}
    </>}
  </dialog>;
}
