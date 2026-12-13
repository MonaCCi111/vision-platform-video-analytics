import MaterialsLibrary from '@/features/camera-training/MaterialsLibrary';
import { useCallback, useEffect, useRef, useState } from 'react';
import { buildQuery, request, requestBlob } from '@/api/http';
import { Button, Field, Select } from '@/components/UiKit';
import { useSessionStore } from '@/auth/sessionStore';
import { generateId } from '@/utils/id';
import {
  labels as statusLabels,
  terminal as terminalStatuses,
  useTrainingCapabilities
} from '@/features/camera-training/CameraTraining';

type TaskJob = {
  id: string;
  camera_id: number;
  camera_title: string | null;
  kind: 'JPEG' | 'MP4';
  duration_seconds: number;
  interval_seconds: number | null;
  starts_at: string;
  ends_at: string | null;
  desired: string;
  status: string;
  running_status: string | null;
  version: number;
  checked_at: string | null;
  stale: boolean;
  error_code: string | null;
  export_status: string | null;
  export_error: string | null;
  archive_ready: boolean;
  can_export: boolean;
  created_at: string;
};

type TasksResponse = { items: TaskJob[]; total: number; offset: number; limit: number };

const PAGE_SIZE = 50;
const STATUS_OPTIONS = [
  '', 'PENDING', 'ACTIVE', 'PAUSED', 'QUEUED', 'RUNNING', 'FINALIZING',
  'SUCCEEDED', 'COMPLETED', 'FAILED', 'CANCELLED', 'STOPPED', 'UNKNOWN'
];

function formatDate(value?: string | null) {
  if (!value) return '—';
  try {
    return new Date(value).toLocaleString('ru-RU');
  } catch {
    return value;
  }
}

function statusPillClass(status: string) {
  if (status === 'RUNNING' || status === 'ACTIVE' || status === 'FINALIZING') return 'active';
  if (status === 'FAILED' || status === 'CANCELLED') return 'paused';
  return '';
}

function TrainingTasks() {
  const [scope, setScope] = useState<"cameras" | "registry-cameras">("registry-cameras");
  const capabilities = useTrainingCapabilities(scope);
  const readOnly = useSessionStore(state => scope === 'registry-cameras'
    ? !state.hasPermission('admin.camera_registry.manage')
    : state.user?.global_role !== 'admin');
  const [kind, setKind] = useState('');
  const [status, setStatus] = useState('');
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<TasksResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busyId, setBusyId] = useState<string | null>(null);
  const requestGeneration = useRef(0);
  const exportKeys = useRef<Record<string, string>>({});

  const enabled = capabilities?.enabled === true;

  const load = useCallback(async (silent = false) => {
    const generation = ++requestGeneration.current;
    if (!silent) setLoading(true);
    try {
      const query = buildQuery({
        kind: kind || undefined,
        status: status || undefined,
        offset,
        limit: PAGE_SIZE
      });
      const result = await request<TasksResponse>('GET', `/${scope}/training-jobs${query}`);
      if (generation !== requestGeneration.current) return;
      setData(result);
      setError('');
    } catch (e: any) {
      if (generation === requestGeneration.current) setError(String(e?.message || e));
    } finally {
      if (!silent && generation === requestGeneration.current) setLoading(false);
    }
  }, [kind, status, offset, scope]);

  useEffect(() => {
    setOffset(0);
  }, [kind, status]);

  useEffect(() => {
    if (enabled) void load();
  }, [enabled, load]);

  useEffect(() => {
    if (!enabled) return;
    const timer = window.setInterval(() => void load(true), 5000);
    return () => window.clearInterval(timer);
  }, [enabled, load]);

  async function control(job: TaskJob, action: 'pause' | 'resume' | 'stop') {
    setBusyId(job.id);
    setError('');
    setNotice('');
    try {
      await request('POST', `/${scope}/${job.camera_id}/training/${job.id}/control`, {
        action,
        version: job.version
      });
      await load(true);
    } catch (e: any) {
      setError(String(e?.message || e));
    } finally {
      setBusyId(null);
    }
  }

  async function buildArchive(job: TaskJob) {
    setBusyId(job.id);
    setError('');
    setNotice('');
    try {
      const requestId = exportKeys.current[job.id] ||= generateId();
      await request('POST', `/${scope}/${job.camera_id}/training/${job.id}/export`, {
        request_id: requestId
      });
      delete exportKeys.current[job.id];
      setNotice('Запрос на сборку ZIP отправлен. Архив появится после завершения.');
      await load(true);
    } catch (e: any) {
      setError(String(e?.message || e));
    } finally {
      setBusyId(null);
    }
  }

  async function download(job: TaskJob) {
    setBusyId(job.id);
    setError('');
    try {
      const { blob } = await requestBlob(`/${scope}/${job.camera_id}/training/${job.id}/archive`);
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `training-${job.id}.zip`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 30000);
    } catch (e: any) {
      setError(String(e?.message || e));
    } finally {
      setBusyId(null);
    }
  }

  if (capabilities === null) {
    return (
      <section className="page-stack">
        <div className="page-heading"><div><h1>Задачи</h1></div></div>
        <div className="section-panel"><div className="empty-state">Загрузка возможностей медиасервиса...</div></div>
      </section>
    );
  }

  if (!enabled) {
    return (
      <section className="page-stack">
        <div className="page-heading"><div><h1>Задачи</h1></div></div>
        <div className="section-panel">
          <div className="notice warning">
            Интеграция медиасервиса отключена. Задачи на сбор скриншотов и запись видео недоступны.
          </div>
        </div>
      </section>
    );
  }

  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const busy = busyId !== null;

  return (
    <section className="page-stack">
      <div className="page-heading">
        <div>
          <h1>Задачи</h1>
          <p>Сбор скриншотов и запись видео по всем камерам. Готовые материалы можно скачать ZIP-архивом.</p>
        </div>
        <div className="page-actions">
          <Button variant="ghost" onClick={() => load()} disabled={loading}>
            {loading ? 'Загрузка...' : 'Обновить'}
          </Button>
        </div>
      </div>

      <form
        className="filter-bar"
        onSubmit={e => {
          e.preventDefault();
          setOffset(0);
          void load();
        }}
      >
        <Field label="Раздел камер"><Select value={scope} onChange={e => { setScope(e.target.value as typeof scope); setOffset(0); setData(null); }}>
          <option value="cameras">Анализ парковок</option><option value="registry-cameras">Учёт камер</option>
        </Select></Field>
        <Field label="Формат">
          <Select value={kind} onChange={e => setKind(e.target.value)}>
            <option value="">Все</option>
            <option value="JPEG">Скриншоты JPEG</option>
            <option value="MP4">Видео MP4</option>
          </Select>
        </Field>
        <Field label="Статус">
          <Select value={status} onChange={e => setStatus(e.target.value)}>
            {STATUS_OPTIONS.map(value => (
              <option key={value || 'all'} value={value}>
                {value ? (statusLabels[value] || value) : 'Все'}
              </option>
            ))}
          </Select>
        </Field>
        <Button type="submit" variant="ghost" disabled={loading}>Применить</Button>
      </form>

      {error && <div className="notice error" role="alert">{error}</div>}
      {notice && <div className="notice" role="status">{notice}</div>}

      <div className="section-panel">
        <div className="panel-heading">
          <h2>Список задач</h2>
          <span className="small">{total} шт.</span>
        </div>

        {!items.length && !loading && (
          <div className="empty-state">Задач пока нет. Запустите сбор на вкладке «Камеры».</div>
        )}

        {items.length > 0 && (
          <div className="table-scroll">
            <table className="tasks-table" style={{ width: '100%', borderCollapse: 'collapse' }}>
              <thead>
                <tr>
                  <th style={thStyle}>Камера</th>
                  <th style={thStyle}>Формат</th>
                  <th style={thStyle}>Режим</th>
                  <th style={thStyle}>Статус</th>
                  <th style={thStyle}>Расписание</th>
                  <th style={thStyle}>Создано</th>
                  <th style={thStyle}>Архив</th>
                  <th style={thStyle}>Действия</th>
                </tr>
              </thead>
              <tbody>
                {items.map(job => {
                  const isTerminal = terminalStatuses.has(job.status);
                  const rowBusy = busyId === job.id;
                  const exportPending = ['PENDING', 'QUEUED', 'RUNNING', 'UNKNOWN'].includes(job.export_status || '');
                  return (
                    <tr key={job.id} style={{ borderTop: '1px solid #8883' }}>
                      <td style={tdStyle}>
                        <strong>{job.camera_title || `Камера #${job.camera_id}`}</strong>
                        <div className="small">ID: {job.camera_id}</div>
                      </td>
                      <td style={tdStyle}>{job.kind === 'JPEG' ? 'Скриншоты' : 'Видео'}</td>
                      <td style={tdStyle}>
                        {job.interval_seconds ? `каждые ${job.interval_seconds} с` : 'разово'}
                        {job.kind === 'MP4' && job.duration_seconds ? <div className="small">{job.duration_seconds} с</div> : null}
                      </td>
                      <td style={tdStyle}>
                        <span className={`status-pill ${statusPillClass(job.status)}`}>
                          {statusLabels[job.status] || job.status}
                        </span>
                        {job.running_status && (
                          <div className="small">{statusLabels[job.running_status] || job.running_status}</div>
                        )}
                        {!isTerminal && job.desired !== job.status && (
                          <div className="small">запрошено: {statusLabels[job.desired] || job.desired}</div>
                        )}
                        {job.stale && !isTerminal && <div className="small">данные устарели</div>}
                        {job.error_code && <div className="small">{job.error_code}</div>}
                      </td>
                      <td style={tdStyle}>
                        <div className="small">{formatDate(job.starts_at)}</div>
                        {job.ends_at && <div className="small">до {formatDate(job.ends_at)}</div>}
                      </td>
                      <td style={tdStyle}><span className="small">{formatDate(job.created_at)}</span></td>
                      <td style={tdStyle}>
                        {job.export_status ? (
                          <span className="small">{statusLabels[job.export_status] || job.export_status}</span>
                        ) : (
                          <span className="small">—</span>
                        )}
                        {job.export_error && <div className="small" role="alert">{job.export_error}</div>}
                        {!readOnly && (
                          <div className="action-row" style={{ marginTop: 4 }}>
                            <Button
                              variant="ghost"
                              disabled={busy || !job.can_export || exportPending}
                              onClick={() => buildArchive(job)}
                            >
                              Собрать ZIP
                            </Button>
                            {job.archive_ready && (
                              <Button variant="ghost" disabled={busy} onClick={() => download(job)}>
                                Скачать ZIP
                              </Button>
                            )}
                          </div>
                        )}
                        {readOnly && job.archive_ready && (
                          <div className="action-row" style={{ marginTop: 4 }}>
                            <Button variant="ghost" disabled={busy} onClick={() => download(job)}>
                              Скачать ZIP
                            </Button>
                          </div>
                        )}
                      </td>
                      <td style={tdStyle}>
                        {!readOnly && !isTerminal && job.desired !== 'STOPPED' ? (
                          <div className="action-row">
                            {job.interval_seconds && (
                              <Button
                                variant="ghost"
                                disabled={busy}
                                onClick={() => control(job, job.desired === 'PAUSED' ? 'resume' : 'pause')}
                              >
                                {job.desired === 'PAUSED' ? 'Возобновить' : 'Пауза'}
                              </Button>
                            )}
                            <Button
                              variant="ghost"
                              disabled={
                                rowBusy ||
                                (!job.interval_seconds && job.status === 'FINALIZING') ||
                                (!job.interval_seconds && job.kind === 'JPEG' && job.status === 'RUNNING')
                              }
                              onClick={() => control(job, 'stop')}
                            >
                              {job.interval_seconds ? 'Остановить' : 'Отменить'}
                            </Button>
                          </div>
                        ) : (
                          <span className="small">—</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        {total > PAGE_SIZE && (
          <div className="action-row" style={{ marginTop: 12 }}>
            <Button variant="ghost" disabled={loading || offset === 0} onClick={() => setOffset(prev => Math.max(0, prev - PAGE_SIZE))}>
              Назад
            </Button>
            <span className="small">{offset + 1}–{Math.min(offset + PAGE_SIZE, total)} из {total}</span>
            <Button variant="ghost" disabled={loading || offset + PAGE_SIZE >= total} onClick={() => setOffset(prev => prev + PAGE_SIZE)}>
              Вперёд
            </Button>
          </div>
        )}
      </div>
    </section>
  );
}

const thStyle: React.CSSProperties = {
  textAlign: 'left',
  padding: '8px 10px',
  fontSize: 12,
  textTransform: 'uppercase',
  letterSpacing: '0.04em',
  opacity: 0.7,
  whiteSpace: 'nowrap'
};

const tdStyle: React.CSSProperties = {
  padding: '10px',
  verticalAlign: 'top'
};

export default function TasksPage() {
  const [mode, setMode] = useState<'tasks' | 'materials'>('tasks');
  return <>
    <div className="page-actions" role="group" aria-label="Раздел задач">
      <Button variant={mode === 'tasks' ? 'primary' : 'ghost'} onClick={() => setMode('tasks')}>Задания</Button>
      <Button variant={mode === 'materials' ? 'primary' : 'ghost'} onClick={() => setMode('materials')}>Материалы</Button>
    </div>
    {mode === 'tasks' ? <TrainingTasks /> : <MaterialsLibrary />}
  </>;
}
