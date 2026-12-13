import { useCallback, useEffect, useRef, useState } from 'react';
import { buildQuery, request, requestBlob, downloadFile } from '@/api/http';
import { Button, Field, Input, Select } from '@/components/UiKit';
import { generateId } from '@/utils/id';

type Camera = { id: number; scope: string; title: string };
type Material = {
  id: string; camera_id: number; camera_scope: string; camera_title: string;
  collection_id: string; collection_name: string; display_name: string; version: number;
  kind: 'JPEG' | 'MP4'; state: string; captured_at: string; size_bytes: number;
  duration_seconds: number; actual_duration: number | null; width: number; height: number;
};
type Page = { items: Material[]; total: number; limit: number; offset: number };
type Export = { id: string; status: string; itemCount?: number; errorCode?: string };
const PAGE_SIZE = 50;
const date = (value: string) => new Date(value).toLocaleString('ru-RU');
const size = (bytes: number) => bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} МБ` : `${Math.ceil(bytes / 1024)} КБ`;
const states: Record<string, string> = { READY: 'Готов', MISSING: 'Файл отсутствует', DELETING: 'Удаляется', DELETED: 'Удалён' };
const exportStates: Record<string, string> = { PENDING: 'Ожидает повтора запроса', QUEUED: 'В очереди', RUNNING: 'Собирается', FINALIZING: 'Сохраняется', SUCCEEDED: 'Готов', FAILED: 'Ошибка', DELETING: 'Удаляется', DELETED: 'Удалён', UNKNOWN: 'Сервис недоступен' };

const save = downloadFile;

export default function MaterialsLibrary() {
  const [cameras, setCameras] = useState<Camera[]>([]);
  const [camera, setCamera] = useState('');
  const [collection, setCollection] = useState('');
  const [kind, setKind] = useState('');
  const [name, setName] = useState('');
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [state, setState] = useState('READY');
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<Page | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [exports, setExports] = useState<Export[]>([]);
  const [preview, setPreview] = useState<{ url: string; item: Material } | null>(null);
  const [renaming, setRenaming] = useState<Material | null>(null);
  const [newName, setNewName] = useState('');
  const [deleting, setDeleting] = useState<Material | null>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const generation = useRef(0);
  const previewGeneration = useRef(0);
  const exportKey = useRef<{ selection: string; id: string } | null>(null);

  const load = useCallback(async () => {
    const current = ++generation.current; setLoading(true);
    try {
      const query = buildQuery({ camera_id: camera || undefined, collection_id: collection || undefined,
        kind: kind || undefined, name: name || undefined, state,
        from_time: from ? new Date(from).toISOString() : undefined,
        to_time: to ? new Date(to).toISOString() : undefined, limit: PAGE_SIZE, offset });
      const result = await request<Page>('GET', '/training-materials' + query);
      if (current === generation.current) { setPage(result); setError(''); }
    } catch (e: any) { if (current === generation.current) setError(e.message || String(e)); }
    finally { if (current === generation.current) setLoading(false); }
  }, [camera, collection, kind, name, state, from, to, offset]);
  const loadExports = useCallback(async () => {
    const result = await request<Export[]>('GET', '/training-materials/exports');
    setExports(result);
  }, []);
  useEffect(() => {
    request<Camera[]>('GET', '/training-materials/cameras').then(setCameras).catch(e => setError(String(e)));
    void loadExports().catch(e => setError(String(e)));
    const timer = window.setInterval(() => void loadExports().catch(() => {}), 5000);
    return () => { window.clearInterval(timer); generation.current++; previewGeneration.current++; };
  }, [loadExports]);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => () => { if (preview) URL.revokeObjectURL(preview.url); }, [preview]);
  function filter(fn: () => void) { generation.current++; setOffset(0); setPage(null); setSelected(new Set()); fn(); }
  function toggle(id: string) { setSelected(previous => { const next = new Set(previous); if (next.has(id)) next.delete(id); else next.add(id); return next; }); }
  async function action(fn: () => Promise<unknown>, message?: string) {
    setBusy(true); setError(''); setNotice('');
    try { await fn(); if (message) setNotice(message); await load(); await loadExports(); }
    catch (e: any) { setError(e.message || String(e)); }
    finally { setBusy(false); }
  }
  async function show(item: Material) {
    const current = ++previewGeneration.current;
    if (item.kind === 'MP4' && item.size_bytes > 128 * 1048576) {
      setNotice('Это видео больше 128 МБ. Скачайте файл для просмотра, чтобы не загружать его целиком в память браузера.'); return;
    }
    setBusy(true); setError('');
    try {
      const { blob } = await requestBlob(`/training-materials/${item.id}/content`);
      if (current === previewGeneration.current) setPreview({ url: URL.createObjectURL(blob), item });
    } catch (e: any) { if (current === previewGeneration.current) setError(e.message || String(e)); }
    finally { if (current === previewGeneration.current) setBusy(false); }
  }
  async function createExport() {
    const ids = [...selected].sort(); const selection = ids.join(',');
    if (exportKey.current?.selection !== selection) exportKey.current = { selection, id: generateId() };
    await request('POST', '/training-materials/exports', { request_id: exportKey.current.id, artifact_ids: ids, camera_id: camera ? Number(camera) : undefined });
    exportKey.current = null;
  }
  const groups = new Map<string, { title: string; collections: Map<string, Material[]> }>();
  for (const item of page?.items || []) {
    const key = `${item.camera_scope}:${item.camera_id}`;
    if (!groups.has(key)) groups.set(key, { title: item.camera_title, collections: new Map() });
    const group = groups.get(key)!;
    if (!group.collections.has(item.collection_id)) group.collections.set(item.collection_id, []);
    group.collections.get(item.collection_id)!.push(item);
  }
  return <section className="page-stack">
    <div className="page-heading"><div><h1>Сохранённые материалы</h1>
      <p>Камера → коллекция → JPEG / MP4. Файлы остаются здесь после завершения задания. Удаление файла не останавливает расписание.</p></div>
      <Button variant="ghost" disabled={loading || busy} onClick={() => void load()}>Обновить</Button></div>
    <form className="filter-bar" onSubmit={e => { e.preventDefault(); setOffset(0); void load(); }}>
      <Field label="Камера"><Select value={camera} onChange={e => filter(() => { setCamera(e.target.value); setCollection(''); })}>
        <option value="">Все камеры</option>{cameras.filter(c => c.scope === 'REGISTRY').map(c => <option key={`${c.scope}:${c.id}`} value={c.id}>{c.title}</option>)}
      </Select></Field>
      <Field label="Тип"><Select value={kind} onChange={e => filter(() => setKind(e.target.value))}><option value="">Все</option><option value="JPEG">JPEG</option><option value="MP4">MP4 / H.264</option></Select></Field>
      <Field label="Название"><Input maxLength={200} value={name} onChange={e => filter(() => setName(e.target.value))} /></Field>
      <Field label="С"><Input type="datetime-local" value={from} onChange={e => filter(() => setFrom(e.target.value))} /></Field>
      <Field label="До"><Input type="datetime-local" value={to} onChange={e => filter(() => setTo(e.target.value))} /></Field>
      <Field label="Состояние"><Select value={state} onChange={e => filter(() => setState(e.target.value))}>{Object.entries(states).map(([key, text]) => <option key={key} value={key}>{text}</option>)}</Select></Field>
      {collection && <Button variant="ghost" onClick={() => filter(() => setCollection(''))}>Все коллекции</Button>}
    </form>
    {error && <p className="notice error" role="alert">{error}</p>}{notice && <p className="notice" role="status">{notice}</p>}
    <div className="page-actions">
      <Button disabled={busy || selected.size === 0} onClick={() => void action(createExport, 'Выборка зафиксирована для ZIP. Результат появится ниже.')}>Собрать ZIP · {selected.size} файлов</Button>
      <Button variant="ghost" disabled={!selected.size || busy} onClick={() => setSelected(new Set())}>Снять выбор</Button>
      <span className="small">Выбираются конкретные файлы; новые результаты активной записи в этот ZIP не попадут.</span>
    </div>
    {loading && <p role="status">Загрузка материалов…</p>}
    {!loading && page?.total === 0 && <div className="empty-state">Материалов с такими фильтрами пока нет.</div>}
    {[...groups.entries()].map(([key, group]) => <section className="section-panel" key={key}>
      <h2>{group.title}</h2>
      {[...group.collections.entries()].map(([id, items]) => <div key={id}>
        <div className="panel-heading"><h3>{items[0].collection_name}</h3><Button variant="ghost" onClick={() => filter(() => setCollection(id))}>Только эта коллекция</Button></div>
        <div style={{ overflowX: 'auto' }}><table style={{ width: '100%', borderCollapse: 'collapse' }}>
          <thead><tr><th>Выбор</th><th>Имя</th><th>Снято</th><th>Формат / размер</th><th>Состояние</th><th>Действия</th></tr></thead>
          <tbody>{items.map(item => <tr key={item.id}>
            <td><input type="checkbox" aria-label={`Выбрать ${item.display_name}`} disabled={item.state !== 'READY' || busy} checked={selected.has(item.id)} onChange={() => toggle(item.id)} /></td>
            <td>{item.display_name}</td><td>{date(item.captured_at)}</td>
            <td>{item.kind} · {size(item.size_bytes)} · {item.width}×{item.height}{item.duration_seconds > 0 ? ` · ${(item.actual_duration ?? item.duration_seconds).toFixed(1)} с` : ''}</td>
            <td>{states[item.state] || item.state}</td><td>{item.state === 'READY' && <>
              <Button variant="ghost" disabled={busy} onClick={() => void show(item)}>Посмотреть</Button>
              <Button variant="ghost" disabled={busy} onClick={() => void action(() => save(`/training-materials/${item.id}/content`, item.display_name + (item.display_name.toLowerCase().endsWith(item.kind === 'MP4' ? '.mp4' : '.jpg') ? '' : item.kind === 'MP4' ? '.mp4' : '.jpg')))}>Скачать</Button>
              <Button variant="ghost" disabled={busy} onClick={() => { setRenaming(item); setNewName(item.display_name); }}>Переименовать</Button>
            </>}{['READY', 'MISSING'].includes(item.state) && <Button variant="danger" disabled={busy} onClick={() => setDeleting(item)}>Удалить</Button>}</td>
          </tr>)}</tbody></table></div>
      </div>)}
    </section>)}
    <div className="page-actions"><Button variant="ghost" disabled={offset === 0 || loading} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>Назад</Button>
      <span>{page?.total ? `${offset + 1}–${Math.min(offset + PAGE_SIZE, page.total)} из ${page.total}` : '0 файлов'}</span>
      <Button variant="ghost" disabled={loading || offset + PAGE_SIZE >= (page?.total || 0)} onClick={() => setOffset(offset + PAGE_SIZE)}>Далее</Button></div>
    <section className="section-panel"><h2>Последние ZIP-архивы</h2><p>Удаление ZIP освобождает архив, сохраняя исходные материалы.</p>
      {exports.filter(job => job.status !== 'DELETED').map(job => <div key={job.id} className="page-actions">
        <span>{job.id.slice(0, 8)} · {exportStates[job.status] || job.status}{job.itemCount ? ` · ${job.itemCount} файлов` : ''}</span>
        {job.status === 'PENDING' && <Button disabled={busy} onClick={() => void action(() => request('GET', `/training-materials/exports/${job.id}`))}>Повторить подготовку</Button>}
        {job.status === 'SUCCEEDED' && <Button disabled={busy} onClick={() => void action(() => save(`/training-materials/exports/${job.id}/content`, `training-${job.id}.zip`))}>Скачать ZIP</Button>}
        {['SUCCEEDED', 'FAILED'].includes(job.status) && <Button variant="danger" disabled={busy} onClick={() => void action(() => request('DELETE', `/training-materials/exports/${job.id}`))}>Удалить ZIP</Button>}
      </div>)}
    </section>
    {preview && <dialog open aria-label="Просмотр материала" style={{ position: 'fixed', inset: 0, zIndex: 1000, maxWidth: '90vw', maxHeight: '90vh', overflow: 'auto' }}>
      <Button onClick={() => { previewGeneration.current++; setPreview(null); }}>Закрыть</Button><h2>{preview.item.display_name}</h2>
      {preview.item.kind === 'MP4' ? <video controls autoPlay src={preview.url} style={{ maxWidth: '80vw', maxHeight: '70vh' }} /> : <img src={preview.url} alt={preview.item.display_name} style={{ maxWidth: '80vw', maxHeight: '70vh' }} />}
    </dialog>}
    {renaming && <dialog open style={{ position: 'fixed', inset: 0, zIndex: 1000 }}><form onSubmit={e => { e.preventDefault(); const item = renaming; setRenaming(null); void action(() => request('PATCH', `/training-materials/${item.id}`, { display_name: newName, version: item.version })); }}>
      <h2>Переименовать материал</h2><Field label="Название"><Input required maxLength={200} value={newName} onChange={e => setNewName(e.target.value)} /></Field>
      <Button type="submit">Сохранить</Button><Button type="button" variant="ghost" onClick={() => setRenaming(null)}>Отмена</Button>
    </form></dialog>}
    {deleting && <dialog open style={{ position: 'fixed', inset: 0, zIndex: 1000 }}><h2>Удалить материал?</h2><p>«{deleting.display_name}» будет удалён без восстановления. Начатые скачивания и ZIP завершатся; готовые ZIP сохранят свои копии. Расписание продолжит сбор новых файлов.</p>
      <Button variant="danger" onClick={() => { const item = deleting; setDeleting(null); void action(async () => { await request('DELETE', `/training-materials/${item.id}?version=${item.version}`); setSelected(previous => { const next = new Set(previous); next.delete(item.id); return next; }); }, 'Доступ закрыт. Физическая очистка выполняется в фоне.'); }}>Удалить</Button>
      <Button variant="ghost" onClick={() => setDeleting(null)}>Отмена</Button></dialog>}
  </section>;
}
