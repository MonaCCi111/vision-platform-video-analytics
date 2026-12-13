import { RegistryDialogHeader } from './RegistryDialogHeader';
import { useSessionStore } from '@/auth/sessionStore';
import { canUseTraining } from '@/auth/trainingAccess';
import { useEffect, useRef, useState } from 'react';
import { request, requestBlob } from '@/api/http';
import { Button, Field, Input, Select } from '@/components/UiKit';
import { generateId } from '@/utils/id';

type Capabilities = { enabled: boolean; max_recording_seconds: number; source_hosts_configured: boolean };
type Job = {
  id: string; kind: 'JPEG' | 'MP4'; duration_seconds: number; interval_seconds: number | null;
  desired: string; status: string; running_status: string | null; version: number;
  checked_at: string | null; stale: boolean; error_code: string | null;
  export_status: string | null; export_error: string | null;
};
export const labels: Record<string, string> = {
  PENDING: 'Ожидает отправки', ACTIVE: 'Расписание включено', PAUSED: 'Пауза', STOPPED: 'Остановлено',
  QUEUED: 'В очереди', RUNNING: 'Выполняется', FINALIZING: 'Сохранение файла', CANCELLING: 'Отмена',
  CANCELLED: 'Отменено', SUCCEEDED: 'Готово', COMPLETED: 'Расписание завершено', FAILED: 'Ошибка', UNKNOWN: 'Нет актуального статуса'
};
export const terminal = new Set(['SUCCEEDED', 'COMPLETED', 'FAILED', 'CANCELLED', 'STOPPED']);

export function useTrainingCapabilities(scope: "cameras" | "registry-cameras" = "cameras") {
  const allowed = useSessionStore(state => canUseTraining(state.user));
  const [value, setValue] = useState<Capabilities | null>(null);
  useEffect(() => {
    if (!allowed) { setValue(null); return; }
    let alive = true;
    request<Capabilities>('GET', `/${scope}/training-capabilities`).then(result => { if (alive) setValue(result); })
      .catch(() => { if (alive) setValue(null); });
    return () => { alive = false; };
  }, [scope, allowed]);
  return value;
}

export function TrainingFilter({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return <Field label="Сбор для обучения"><Select value={value} onChange={e => onChange(e.target.value)}>
    <option value="">Все камеры</option>
    <option value="JPEG">Включён сбор скриншотов</option><option value="MP4">Включена запись видео</option>
    <option value="ANY">Включён любой сбор</option><option value="BOTH">Включены оба вида</option>
    <option value="RUNNING_JPEG">Скриншот выполняется сейчас</option><option value="RUNNING_MP4">Видео записывается сейчас</option>
    <option value="RUNNING_ANY">Любая операция сейчас</option><option value="UNKNOWN">Статус неизвестен</option>
  </Select></Field>;
}

function localNow() {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

export function CameraTraining({ cameraId, title, readOnly, capabilities, scope = "cameras", autoOpen = false, onClose }: {
  cameraId: number; title: string; readOnly: boolean; capabilities: Capabilities; scope?: "cameras" | "registry-cameras"; autoOpen?: boolean; onClose?: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(autoOpen);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [media, setMedia] = useState<{ mode: string; status: string; stale: boolean; owner_scope?: string } | null>(null);
  const [kind, setKind] = useState<'JPEG' | 'MP4'>('JPEG');
  const [scheduled, setScheduled] = useState(false);
  const [duration, setDuration] = useState(60);
  const [interval, setIntervalSeconds] = useState(3600);
  const [starts, setStarts] = useState(localNow);
  const [ends, setEnds] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const submission = useRef<{ fingerprint: string; id: string; payload: object } | null>(null);
  const exportKeys = useRef<Record<string, string>>({});
  const path = `/${scope}/${cameraId}/training`;
  function closeDialog() { setOpen(false); onClose?.(); }
  async function refresh() { setJobs(await request<Job[]>('GET', path)); }
  useEffect(() => {
    if (!open) return;
    dialog.current?.showModal();
    let alive = true;
    async function poll() {
      try {
        const [result, state] = await Promise.all([request<Job[]>('GET', path),
          request<{ mode: string; status: string; stale: boolean; owner_scope?: string }>('GET', `/${scope}/${cameraId}/media-state`)]);
        if (alive) { setJobs(result); setMedia(state); }
      }
      catch { if (alive) setError('Не удалось обновить состояние. Последние данные могут быть устаревшими.'); }
    }
    void poll();
    const timer = window.setInterval(poll, 5000);
    return () => { alive = false; window.clearInterval(timer); dialog.current?.close(); };
  }, [open, path]);
  async function submit(e: React.FormEvent) {
    e.preventDefault(); setError(''); setBusy(true); setNotice('');
    try {
      const fingerprint = JSON.stringify({ kind, scheduled, duration, interval, starts, ends });
      if (submission.current?.fingerprint !== fingerprint) {
        const id = generateId();
        submission.current = { fingerprint, id, payload: { request_id: id, kind,
          duration_seconds: kind === 'MP4' ? duration : 0, interval_seconds: scheduled ? interval : null,
          starts_at: scheduled ? new Date(starts).toISOString() : new Date().toISOString(),
          ends_at: scheduled && ends ? new Date(ends).toISOString() : null } };
      }
      await request<Job>('POST', path, submission.current.payload);
      submission.current = null;
      setNotice('Задание принято. Закрытие окна не отменяет сбор.');
      await refresh();
    } catch (err) { setError(String(err)); }
    finally { setBusy(false); }
  }
  async function control(job: Job, action: string) {
    setBusy(true); setError('');
    try { await request('POST', `${path}/${job.id}/control`, { action, version: job.version }); await refresh(); }
    catch (err) { setError(String(err)); }
    finally { setBusy(false); }
  }
  async function buildArchive(job: Job) {
    setBusy(true); setError('');
    try {
      const requestId = exportKeys.current[job.id] ||= generateId();
      await request('POST', `${path}/${job.id}/export`, { request_id: requestId });
      delete exportKeys.current[job.id];
      await refresh();
    } catch (err) { setError(String(err)); }
    finally { setBusy(false); }
  }
  async function download(job: Job) {
    setBusy(true); setError('');
    try {
      const { blob } = await requestBlob(`${path}/${job.id}/archive`);
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a'); link.href = url; link.download = `training-${job.id}.zip`;
      document.body.appendChild(link); link.click(); link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 30000);
    } catch (err) { setError(String(err)); }
    finally { setBusy(false); }
  }
  return <>
    {!autoOpen && <Button variant="ghost" onClick={() => setOpen(true)}>Материалы для обучения</Button>}
    {open && <dialog ref={dialog} onCancel={closeDialog} aria-labelledby="training-title"
      style={{ width: 'min(760px, 94vw)', maxHeight: '85vh', overflow: 'auto', padding: 24, borderRadius: 12 }}>
      {scope === 'registry-cameras'
        ? <RegistryDialogHeader title={<>Материалы: {title}</>} titleId="training-title" onClose={closeDialog} />
        : <h2 id="training-title">Материалы: {title}</h2>}
      {media?.owner_scope === "REGISTRY" && <p>Общие материалы исходной камеры из учёта. Они доступны подключённым модулям с соответствующими правами.</p>}
      <p>JPEG — исходный кадр; MP4 — H.264 без звука. Разметка и снимки распознавания сохраняются отдельно.</p>
      {media && <p>Источник: {media.mode === 'LEGACY' ? 'существующий, без переключения распознавания' :
        `общий HLS · ${media.status}${media.stale ? ' · состояние устарело' : ''}`}</p>}
      {error && <div className="notice error" role="alert">{error}</div>}
      {notice && <p role="status">{notice}</p>}
      {!readOnly && <form onSubmit={submit}>
        <Field label="Формат"><Select value={kind} onChange={e => setKind(e.target.value as 'JPEG' | 'MP4')}>
          <option value="JPEG">Скриншоты JPEG</option><option value="MP4">Видео MP4</option>
        </Select></Field>
        <Field label="Режим"><Select value={scheduled ? 'schedule' : 'once'} onChange={e => setScheduled(e.target.value === 'schedule')}>
          <option value="once">Один раз</option><option value="schedule">По расписанию</option>
        </Select></Field>
        {kind === 'MP4' && <Field label="Длительность записи, секунд"><Input type="number" required min={1}
          max={capabilities.max_recording_seconds} value={duration} onChange={e => setDuration(Number(e.target.value))} /></Field>}
        {scheduled && <>
          <Field label="Интервал между началами, секунд"><Input type="number" required min={kind === 'MP4' ? duration + 1 : 1}
            value={interval} onChange={e => setIntervalSeconds(Number(e.target.value))} /></Field>
          <Field label="Начало (ваше местное время)"><Input type="datetime-local" required value={starts} onChange={e => setStarts(e.target.value)} /></Field>
          <Field label="Окончание, необязательно"><Input type="datetime-local" value={ends} onChange={e => setEnds(e.target.value)} /></Field>
          <p>Часовой пояс: {Intl.DateTimeFormat().resolvedOptions().timeZone}. Для камеры допускается один незавершённый план каждого формата.</p>
        </>}
        {!capabilities.source_hosts_configured && <p>Администратору сервера нужно настроить разрешённые адреса источников.</p>}
        <Button type="submit" disabled={busy || !capabilities.source_hosts_configured}>{busy ? 'Отправка…' : 'Начать сбор'}</Button>
      </form>}
      <h3>Задания</h3>
      {!jobs.length && <p>Заданий пока нет.</p>}
      {jobs.map(job => <article key={job.id} style={{ borderTop: '1px solid #8885', padding: '12px 0' }}>
        <strong>{job.kind} · {job.interval_seconds ? `каждые ${job.interval_seconds} с` : 'разово'}</strong>
        <p>{labels[job.status] || job.status}{job.running_status ? ` · ${labels[job.running_status] || job.running_status}` : ''}
          {job.desired !== job.status && !terminal.has(job.status) ? ` · запрошено: ${labels[job.desired] || job.desired}` : ''}</p>
        <p className="small">Проверено: {job.checked_at ? new Date(job.checked_at).toLocaleString() : 'ещё не проверено'}
          {job.stale && !terminal.has(job.status) ? ' · данные устарели' : ''}{job.error_code ? ` · ${job.error_code}` : ''}</p>
        {!readOnly && !terminal.has(job.status) && job.desired !== 'STOPPED' && <>
          {job.interval_seconds && <Button variant="ghost" disabled={busy} onClick={() => control(job, job.desired === 'PAUSED' ? 'resume' : 'pause')}>
            {job.desired === 'PAUSED' ? 'Возобновить' : 'Пауза'}</Button>}
          <Button variant="ghost" disabled={busy || (!job.interval_seconds && job.status === 'FINALIZING') ||
            (!job.interval_seconds && job.kind === 'JPEG' && job.status === 'RUNNING')}
            onClick={() => control(job, 'stop')}>{job.interval_seconds ? 'Остановить план' : 'Отменить'}</Button>
        </>}
        {!readOnly && <>
          <Button variant="ghost" disabled={busy || ['PENDING', 'QUEUED', 'RUNNING', 'UNKNOWN'].includes(job.export_status || '')}
            onClick={() => buildArchive(job)}>Собрать ZIP</Button>
          {job.export_status === 'SUCCEEDED' && <Button variant="ghost" disabled={busy} onClick={() => download(job)}>Скачать ZIP</Button>}
          {job.export_status && <span>Архив: {labels[job.export_status] || job.export_status}</span>}
          {job.export_error && <span role="alert"> · {job.export_error}</span>}
        </>}
      </article>)}
      {jobs.length === 100 && <p>Показаны последние 100 заданий.</p>}
      {scope !== 'registry-cameras' && <Button variant="ghost" onClick={closeDialog}>Закрыть</Button>}
    </dialog>}
  </>;
}
