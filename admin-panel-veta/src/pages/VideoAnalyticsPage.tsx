import { useEffect, useRef, useState, type PointerEvent } from 'react';
import { videoAnalytics, type Dashboard, type Kind, type Run, type VideoCamera, type Zone } from '@/api/videoAnalytics';
import { ApiRequestError } from '@/api/http';
import { useSessionStore } from '@/auth/sessionStore';
import './VideoAnalyticsPage.css';

type Point = { x: number; y: number };
type Drag = { from: Point; to: Point };
const errors: Record<string, string> = {
  SOURCE_UNAVAILABLE: 'Поток не отдал ни одного кадра.',
  INSUFFICIENT_VIDEO: 'Получено меньше 40 кадров из 60. Попробуйте ещё раз.',
  PROCESSING_FAILED: 'Модуль не смог обработать видео.',
  WORKER_TIMEOUT: 'Модуль не ответил вовремя. Проверьте, запущен ли обработчик.',
  SOURCE_CHANGED: 'Источник камеры изменился. Обновите кадр и сохраните зоны.',
};
const errorText = (error: unknown) => error instanceof Error ? error.message : 'Запрос не выполнен';
const displayTime = (value: string) => new Date(value).toLocaleString('ru-RU', { timeZone: 'Europe/Moscow' });

function RunResult({ run }: { run: Run }) {
  if (run.status === 'failed') return <span>{errors[run.error ?? ''] ?? 'Обработка завершилась ошибкой.'}</span>;
  if (run.status !== 'done') return <span>{run.status === 'queued' ? 'В очереди' : 'Обработка видео'}</span>;
  if (!run.result) return <span>Кадр получен.</span>;
  return <div className="va-result">
    <strong>{run.result.frames} из {run.result.expected_frames} кадров обработано</strong>
    {run.result.zones.map((zone, index) => <div key={index}>
      <span>{zone.name} · заезды {zone.entries} · выезды {zone.exits}</span>
      {zone.occupied !== null && <span> · занято {zone.occupied} · свободно {zone.free}</span>}
      {zone.events.length > 0 && <details>
        <summary>Пересечения линии ({zone.events.length})</summary>
        <ul>{zone.events.map((event, eventIndex) => <li key={eventIndex}>
          {event.second.toLocaleString('ru-RU')} с · {event.direction === 'in' ? 'заезд' : 'выезд'}
        </li>)}</ul>
      </details>}
    </div>)}
  </div>;
}

function CameraEditor({ camera, canEdit, onComplete }: { camera: VideoCamera; canEdit: boolean; onComplete: () => void }) {
  const [zones, setZones] = useState<Zone[]>([]);
  const [frame, setFrame] = useState<string>();
  const [frameVersion, setFrameVersion] = useState(0);
  const [drag, setDrag] = useState<Drag>();
  const anchor = useRef<Point>();
  const [dirty, setDirty] = useState(false);
  const [review, setReview] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [runId, setRunId] = useState<string>();
  const [run, setRun] = useState<Run>();
  const [notice, setNotice] = useState('');

  useEffect(() => {
    let active = true;
    videoAnalytics.observation(camera.id).then(value => {
      if (!active) return;
      setZones(value.config?.zones ?? []);
      setReview(value.needs_review);
      setLoaded(true);
    }).catch(error => { if (active) setNotice(errorText(error)); });
    return () => { active = false; };
  }, [camera.id]);

  useEffect(() => {
    let active = true;
    let url: string | undefined;
    setFrame(undefined);
    videoAnalytics.frame(camera.id).then(blob => {
      if (!active) return;
      url = URL.createObjectURL(blob);
      setFrame(url);
    }).catch(error => {
      if (active && (!(error instanceof ApiRequestError) || error.status !== 404)) setNotice(errorText(error));
    });
    return () => { active = false; if (url) URL.revokeObjectURL(url); };
  }, [camera.id, frameVersion]);

  useEffect(() => {
    if (!runId) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const next = await videoAnalytics.run(runId!);
        if (!active) return;
        setRun(next);
        if (next.status === 'done' || next.status === 'failed') {
          setRunId(undefined);
          if (next.status === 'done') setFrameVersion(version => version + 1);
          if (next.kind === 'analysis') onComplete();
        } else {
          timer = setTimeout(poll, 1800);
        }
      } catch (error) {
        if (active) {
          setNotice(errorText(error));
          setRunId(undefined);
        }
      }
    }
    void poll();
    return () => { active = false; clearTimeout(timer); };
  }, [runId, onComplete]);

  function update(index: number, patch: Partial<Zone>) {
    setZones(current => current.map((zone, i) => i === index ? { ...zone, ...patch } : zone));
    setDirty(true);
  }

  async function save() {
    setNotice('');
    setBusy(true);
    try {
      const result = await videoAnalytics.save(camera.id, { zones });
      setZones(result.config?.zones ?? []);
      setDirty(false);
      setReview(false);
      setNotice('Настройки сохранены.');
    } catch (error) { setNotice(errorText(error)); }
    finally { setBusy(false); }
  }

  async function start(kind: Kind) {
    setNotice('');
    setBusy(true);
    setRun(undefined);
    try { setRunId((await videoAnalytics.enqueue(camera.id, kind)).id); }
    catch (error) { setNotice(errorText(error)); }
    finally { setBusy(false); }
  }

  function point(event: PointerEvent<SVGSVGElement>): Point {
    const rect = event.currentTarget.getBoundingClientRect();
    const clamp = (value: number) => Math.round(Math.max(0, Math.min(1, value)) * 1000) / 1000;
    return { x: clamp((event.clientX - rect.left) / rect.width), y: clamp((event.clientY - rect.top) / rect.height) };
  }

  function finishDrawing(event: PointerEvent<SVGSVGElement>) {
    if (!anchor.current) return;
    const a = anchor.current;
    const b = point(event);
    anchor.current = undefined;
    setDrag(undefined);
    if (Math.abs(a.x - b.x) < 0.05 || Math.abs(a.y - b.y) < 0.05) {
      setNotice('Ширина и высота зоны должны быть не меньше 5% кадра.');
      return;
    }
    setZones(current => [...current, {
      name: 'Зона ' + (current.length + 1),
      x1: Math.min(a.x, b.x), y1: Math.min(a.y, b.y), x2: Math.max(a.x, b.x), y2: Math.max(a.y, b.y),
      axis: 'vertical', gate: 0.5, reverse: false, capacity: null,
    }]);
    setDirty(true);
    setNotice('');
  }

  const editable = loaded && canEdit && !busy && !runId;
  return <div className="section-panel va-section">
    <div className="panel-heading"><h2>{camera.name}</h2><span>{camera.city}</span></div>
    <div className="va-actions">
      <button type="button" className="button ghost" disabled={!editable} onClick={() => void start('preview')}>Обновить кадр</button>
      <button type="button" className="button ghost" disabled={!editable || !dirty || !zones.length} onClick={() => void save()}>Сохранить зоны</button>
      <button type="button" className="button primary" disabled={!editable || dirty || review || !zones.length}
        onClick={() => void start('analysis')}>Анализ 20 секунд</button>
    </div>
    {review && <p role="status">Источник изменился или модуль отключён. Проверьте кадр и сохраните зоны заново.
      <button type="button" className="button ghost" disabled={!editable || !zones.length} onClick={() => void save()}>Подтвердить зоны</button>
    </p>}
    {notice && <p className="va-notice" role="status">{notice}</p>}
    {runId && !run && <p role="status">Задание отправлено</p>}
    {run && <div role="status" className="va-notice"><RunResult run={run} /></div>}
    <div className="va-editor">
      <div>
        {frame ? <div className="va-frame">
          <img src={frame} alt="Кадр выбранной камеры" draggable={false} />
          <svg viewBox="0 0 1000 1000" preserveAspectRatio="none" aria-label="Разметка кадра"
            className={editable && zones.length < 4 ? 'va-drawable' : ''}
            onPointerDown={event => {
              if (!editable || zones.length >= 4 || event.button !== 0) return;
              const from = point(event);
              event.currentTarget.setPointerCapture(event.pointerId);
              anchor.current = from;
              setDrag({ from, to: from });
            }}
            onPointerMove={event => {
              if (anchor.current) setDrag({ from: anchor.current, to: point(event) });
            }}
            onPointerUp={finishDrawing}
            onPointerCancel={() => { anchor.current = undefined; setDrag(undefined); }}>
            {zones.map((zone, index) => {
              const x = 1000 * (zone.x1 + (zone.x2 - zone.x1) * zone.gate);
              const y = 1000 * (zone.y1 + (zone.y2 - zone.y1) * zone.gate);
              return <g key={index}>
                <rect x={1000 * zone.x1} y={1000 * zone.y1} width={1000 * (zone.x2 - zone.x1)}
                  height={1000 * (zone.y2 - zone.y1)} />
                {zone.axis === 'vertical'
                  ? <line x1={x} y1={1000 * zone.y1} x2={x} y2={1000 * zone.y2} />
                  : <line x1={1000 * zone.x1} y1={y} x2={1000 * zone.x2} y2={y} />}
              </g>;
            })}
            {drag && <rect className="va-draft" x={Math.min(drag.from.x, drag.to.x) * 1000}
              y={Math.min(drag.from.y, drag.to.y) * 1000} width={Math.abs(drag.from.x - drag.to.x) * 1000}
              height={Math.abs(drag.from.y - drag.to.y) * 1000} />}
          </svg>
        </div> : <div className="va-empty">Чтобы разметить зоны, запросите кадр с камеры.</div>}
        {editable && <p className="small">Протяните прямоугольник по кадру или добавьте зону вручную. Жёлтая линия отмечает границу заезда.</p>}
      </div>
      <div className="va-zones">
        {zones.map((zone, index) => <fieldset key={index} disabled={!editable}>
          <legend>Зона {index + 1}</legend>
          <label>Название<input className="input" value={zone.name} maxLength={60} onChange={event => update(index, { name: event.target.value })} /></label>
          <details>
            <summary>Границы в процентах кадра</summary>
            <div className="va-coordinates">
              {([{ key: 'x1', label: 'Слева' }, { key: 'y1', label: 'Сверху' },
                { key: 'x2', label: 'Справа' }, { key: 'y2', label: 'Снизу' }] as const).map(({ key, label }) =>
                <label key={key}>{label}<input className="input" type="number" min="0" max="100" step="0.1"
                  value={Number((zone[key] * 100).toFixed(1))}
                  onChange={event => update(index, { [key]: Number(event.target.value) / 100 })} /></label>)}
            </div>
          </details>
          <label>Линия подсчёта<select className="select" value={zone.axis}
            onChange={event => update(index, { axis: event.target.value as Zone['axis'] })}>
            <option value="vertical">Вертикальная</option><option value="horizontal">Горизонтальная</option>
          </select></label>
          <label>Положение линии ({Math.round(zone.gate * 100)}%)<input type="range" min="15" max="85"
            value={Math.round(zone.gate * 100)} onChange={event => update(index, { gate: Number(event.target.value) / 100 })} /></label>
          <label className="va-check"><input type="checkbox" checked={zone.reverse}
            onChange={event => update(index, { reverse: event.target.checked })} />
            Заезд {zone.axis === 'vertical' ? (zone.reverse ? 'справа налево' : 'слева направо') : (zone.reverse ? 'снизу вверх' : 'сверху вниз')}
          </label>
          <label>Мест на парковке<input className="input" type="number" min="1" max="250" value={zone.capacity ?? ''}
            placeholder="Только подсчёт движения" onChange={event => update(index, { capacity: event.target.value ? Number(event.target.value) : null })} /></label>
          <button type="button" className="button ghost" onClick={() => { setZones(current => current.filter((_, i) => i !== index)); setDirty(true); }}>Убрать зону</button>
        </fieldset>)}
        {editable && zones.length < 4 && <button type="button" className="button ghost" onClick={() => {
          setZones(current => [...current, { name: 'Зона ' + (current.length + 1), x1: 0.15, y1: 0.2,
            x2: 0.85, y2: 0.8, axis: 'vertical', gate: 0.5, reverse: false, capacity: null }]);
          setDirty(true);
        }}>Добавить зону вручную</button>}
      </div>
    </div>
  </div>;
}

function day(offset: number) {
  const date = new Date();
  const today = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Europe/Moscow', dateStyle: 'short' }).format(date);
  const shifted = new Date(today + 'T12:00:00+03:00');
  shifted.setUTCDate(shifted.getUTCDate() + offset);
  return shifted.toISOString().slice(0, 10);
}

function History({ selected, revision }: { selected?: VideoCamera; revision: number }) {
  const [start, setStart] = useState(() => day(-6));
  const [end, setEnd] = useState(() => day(0));
  const [city, setCity] = useState('');
  const [cameraOnly, setCameraOnly] = useState(false);
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<Dashboard>();
  const [notice, setNotice] = useState('');

  useEffect(() => {
    let active = true;
    setData(undefined);
    setNotice('');
    if (!start || !end || start > end) {
      setNotice('Укажите корректные даты начала и окончания.');
      return;
    }
    const afterEnd = new Date(end + 'T00:00:00+03:00').getTime() + 86400000;
    videoAnalytics.dashboard({ start: start + 'T00:00:00+03:00', end: new Date(afterEnd).toISOString(),
      city: cameraOnly && selected ? '' : city, camera_id: cameraOnly ? selected?.id : undefined, offset })
      .then(result => { if (active) setData(result); })
      .catch(error => { if (active) setNotice(errorText(error)); });
    return () => { active = false; };
  }, [start, end, city, cameraOnly, selected?.id, offset, revision]);

  const entries = data?.daily.reduce((sum, item) => sum + item.entries, 0) ?? 0;
  const exits = data?.daily.reduce((sum, item) => sum + item.exits, 0) ?? 0;
  const max = Math.max(1, ...data?.daily.map(item => Math.max(item.entries, item.exits)) ?? []);
  return <div className="section-panel va-section">
    <div className="panel-heading"><h2>История наблюдений</h2><span className="small">Московское время</span></div>
    <div className="va-filters">
      <label>С даты<input className="input" type="date" value={start} onChange={event => { setStart(event.target.value); setOffset(0); }} /></label>
      <label>По дату<input className="input" type="date" value={end} onChange={event => { setEnd(event.target.value); setOffset(0); }} /></label>
      <label>Город<select className="select" value={city} disabled={cameraOnly && !!selected}
        onChange={event => { setCity(event.target.value); setOffset(0); }}>
        <option value="">Все города</option>
        {(data?.cities ?? (city ? [city] : [])).map(name => <option key={name}>{name}</option>)}
      </select></label>
      <label className="va-check"><input type="checkbox" checked={cameraOnly} disabled={!selected}
        onChange={event => { setCameraOnly(event.target.checked); setOffset(0); }} />Только выбранная камера</label>
    </div>
    {notice ? <p role="status">{notice}</p> : !data ? <p role="status">Загрузка истории…</p> : <>
      {(data.totals.completed > 0 || data.totals.failed > 0) && <div className="metric-grid va-metrics">
        {[
          ['Заезды', entries], ['Выезды', exits], ['Сеансы анализа', data.totals.completed],
          ['Кадры', data.totals.frames],
        ].map(([label, value]) => <div className="metric-card" key={label}>
          <div className="metric-label">{label}</div><div className="metric-value">{value}</div>
        </div>)}
      </div>}
      {data.totals.failed > 0 && <p>Сеансы с ошибкой – {data.totals.failed}</p>}
      {data.parking && <p className="va-notice">По последним наблюдениям за период занято {data.parking.occupied} мест,
        свободно {data.parking.free}. Камер с оценкой – {data.parking.cameras}.</p>}
      {data.daily.length > 0 && <div className="va-chart" aria-label="Заезды и выезды по дням">
        <p className="small">Пересечения за обработанные фрагменты · заезды / выезды</p>
        {data.daily.map(item => <div className="va-chart-row" key={item.day}>
          <span>{item.day.slice(8)}.{item.day.slice(5, 7)}</span>
          <div className="va-bars" aria-hidden="true">
            <div style={{ width: item.entries / max * 100 + '%' }} /><div style={{ width: item.exits / max * 100 + '%' }} />
          </div>
          <span>{item.entries} / {item.exits}</span>
        </div>)}
      </div>}
      {!data.runs.length && !offset && <p className="va-empty">За этот период наблюдений пока нет.</p>}
      {data.runs.slice(0, 20).map(run => <details className="va-history-row" key={run.id}>
        <summary>{displayTime(run.queued_at)} · {run.camera_name}</summary>
        <RunResult run={run} />
      </details>)}
      {(offset > 0 || data.runs.length > 20) && <div className="va-actions">
        <button type="button" className="button ghost" disabled={offset === 0} onClick={() => setOffset(offset - 20)}>Назад</button>
        <button type="button" className="button ghost" disabled={data.runs.length <= 20} onClick={() => setOffset(offset + 20)}>Далее</button>
      </div>}
    </>}
  </div>;
}

export default function VideoAnalyticsPage() {
  const canEdit = useSessionStore(state => state.hasPermission('admin.camera_registry.manage'));
  const [query, setQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const [cameras, setCameras] = useState<VideoCamera[]>([]);
  const [selected, setSelected] = useState<VideoCamera>();
  const [revision, setRevision] = useState(0);
  const refresh = useRef(() => setRevision(version => version + 1)).current;
  const [notice, setNotice] = useState('');

  useEffect(() => {
    let active = true;
    videoAnalytics.cameras(query, offset).then(result => {
      if (active) {
        setCameras(result);
        setNotice(result.length ? '' : 'Камеры не найдены.');
      }
    }).catch(error => { if (active) setNotice(errorText(error)); });
    return () => { active = false; };
  }, [query, offset]);

  return <section className="page-stack va-page">
    <div className="page-heading"><div><h1>Видеоаналитика</h1>
      <p>Наблюдения по камерам реестра, движение транспорта и загрузка парковки</p></div></div>
    <div className="section-panel va-section">
      <div className="panel-heading"><h2>Камера из реестра</h2><a href="#/camera-registry">Открыть учёт камер</a></div>
      <div className="va-filters">
        <label>Поиск по названию или городу<input className="input" type="search" value={query} maxLength={100}
          onChange={event => { setQuery(event.target.value); setOffset(0); }} /></label>
        <label>Камера<select className="select" value={selected?.id ?? ''} onChange={event => {
          setSelected(cameras.find(item => item.id === Number(event.target.value)));
        }}>
          <option value="">Выберите камеру</option>
          {selected && !cameras.slice(0, 50).some(item => item.id === selected.id) &&
            <option value={selected.id}>{selected.name}</option>}
          {cameras.slice(0, 50).map(item => <option key={item.id} value={item.id}>
            {[item.city, item.name, item.configured ? 'Настроена' : null].filter(Boolean).join(' · ')}
          </option>)}
        </select></label>
        {(offset > 0 || cameras.length > 50) && <div className="va-actions">
          <button type="button" className="button ghost" disabled={offset === 0} onClick={() => setOffset(offset - 50)}>Назад</button>
          <button type="button" className="button ghost" disabled={cameras.length <= 50} onClick={() => setOffset(offset + 50)}>Далее</button>
        </div>}
      </div>
      {notice && <p role="status">{notice}</p>}
    </div>
    {selected && <CameraEditor key={selected.id} camera={selected} canEdit={canEdit} onComplete={refresh} />}
    <History key={selected?.id ?? 'all'} selected={selected} revision={revision} />
  </section>;
}
