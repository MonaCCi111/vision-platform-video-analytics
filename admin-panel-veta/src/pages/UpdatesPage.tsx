import { FormEvent, useEffect, useRef, useState } from 'react';
import { ApiRequestError } from '@/api/http';
import {
  ChangeValue, getUpdates, UpdateCursor, UpdateEvent, UpdateFilters, UpdatesPageResult,
  updateActions, updateCategories, updateEntities
} from '@/api/updates';
import { useSessionStore } from '@/auth/sessionStore';
import { Button, Input, Select } from '@/components/UiKit';
import './UpdatesPage.css';

const emptyFilters: UpdateFilters = {
  search: '', actor_id: '', action: '', category: '', entity_type: '', date_from: '', date_to: ''
};
const pollDelay = 15_000;
const requestDeadline = 8_000;
const dateTime = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'medium', timeStyle: 'medium' });
const fields: Record<string, string> = {
  title: 'Название', name: 'Название', city: 'Город', provider: 'Провайдер', source_type: 'Тип объекта',
  address: 'Адрес', image_width: 'Ширина кадра', image_height: 'Высота кадра',
  latitude: 'Широта', longitude: 'Долгота', lat: 'Широта', lon: 'Долгота',
  source: 'Адрес источника', stream_url: 'Адрес потока', embed_url: 'Адрес плеера',
  refresh_url: 'Адрес обновления', source_page: 'Страница источника',
  calib: 'Калибровка', geometry: 'Геометрия', image_polygon: 'Контур на кадре',
  is_active: 'Активность', capacity: 'Вместимость', pay: 'Стоимость', zone_type: 'Тип зоны',
  is_private: 'Частная зона', is_accessible: 'Доступность', location_type: 'Тип размещения',
  contact_email: 'Почта партнёра', contact_phone: 'Телефон партнёра', full_name: 'Имя',
  email: 'Почта', phone: 'Телефон', hashed_password: 'Пароль', global_role: 'Роль',
  legal_name: 'Название организации', slug: 'Код партнёра', user_role: 'Роль у партнёра',
  read_scope: 'Область просмотра', write_scope: 'Область изменения', delete_scope: 'Область удаления',
  user_id: 'ID пользователя', partner_id: 'ID партнёра', camera_id: 'ID камеры',
  registry_camera_id: 'ID в реестре', parking_camera_id: 'ID парковочной камеры', module_code: 'Модуль',
  enabled: 'Активность модуля', state: 'Состояние', notes: 'Заметка', label_note: 'Заметка разметки',
  needs_review: 'Требует проверки', roi: 'Область интереса', label_ids: 'ID меток',
  color: 'Цвет', is_exclusive: 'Исключающая метка', fingerprint: 'Содержимое видео',
  desired: 'Запрошенный режим', kind: 'Тип', duration_seconds: 'Длительность, с',
  interval_seconds: 'Интервал, с', starts_at: 'Начало по расписанию', ends_at: 'Конец по расписанию',
  export_request_id: 'Запрос экспорта', display_name: 'Название материала', wanted_running: 'Запрос запуска'
};
const values: Record<string, string> = {
  admin: 'Администратор', reviewer: 'Ревьюер', user: 'Пользователь',
  partner_admin: 'Администратор партнёра', partner_owner: 'Владелец партнёра',
  partner_manager: 'Менеджер партнёра', partner_analyst: 'Аналитик партнёра',
  partner_viewer: 'Наблюдатель партнёра', ACTIVE: 'Активно', DISABLED: 'Отключено',
  STOPPED: 'Остановлено', PAUSED: 'Приостановлено', SOURCE_CHANGED: 'Источник изменён',
  CAMERA_DELETED: 'Камера удалена', own: 'Свои объекты', all: 'Все объекты', none: 'Нет доступа',
  videos: 'Видеофайл', cameras: 'Поток камеры'
};

function formatValue(value: ChangeValue, field: string): string {
  if (value === null || value === '') return '—';
  if (typeof value === 'boolean') return value ? 'Да' : 'Нет';
  if (typeof value === 'number') return value.toLocaleString('ru-RU', { maximumFractionDigits: 8 });
  if (Array.isArray(value)) return value.length ? value.join(', ') : '—';
  if (field === 'starts_at' || field === 'ends_at') {
    const date = new Date(value);
    if (!Number.isNaN(date.valueOf())) return dateTime.format(date);
  }
  return Object.hasOwn(values, value) ? values[value] : value;
}

function EventEntry({ event, onAuthor }: { event: UpdateEvent; onAuthor: (actorId: number) => void }) {
  const changes = Object.entries(event.changes);
  const target = updateEntities[event.entity_type];
  const actorId = event.actor_id;
  return (
    <li className="updates-event">
      <div className="updates-event-main">
        <time dateTime={event.occurred_at}>{dateTime.format(new Date(event.occurred_at))}</time>
        <span className="updates-action">{updateActions[event.action]}</span>
        <span className="muted">{updateCategories[event.category]}</span>
      </div>
      <p className="updates-event-description">
        <strong>{event.description}</strong> · {target} {event.entity_name ? '«' + event.entity_name + '»' : '#' + event.entity_id}
      </p>
      <div className="updates-event-author">
        {actorId === null ? event.actor_name : (
          <button type="button" className="updates-author-button" onClick={() => onAuthor(actorId)}>
            {event.actor_name}
          </button>
        )}
        {event.actor_role && <span className="muted"> · {formatValue(event.actor_role, 'global_role')}</span>}
      </div>
      <details>
        <summary>Подробности</summary>
        <p className="small">ID объекта {event.entity_id}
          {' · '}{event.source === 'camera_registry' ? 'Учёт камер' : event.source === 'media_worker' ? 'Медиасервис' : 'Основной API'}
          {typeof event.metadata.count === 'number' && ' · Камер: ' + event.metadata.count}
        </p>
        {changes.length > 0 && (
          <table className="updates-changes">
            <thead><tr><th>Поле</th><th>Было</th><th>Стало</th></tr></thead>
            <tbody>{changes.map(([field, change]) => (
              <tr key={field}>
                <th scope="row">{fields[field] ?? field}</th>
                {change.redacted ? <td colSpan={2}>Значения скрыты</td> : <>
                  <td>{formatValue(change.before, field)}</td><td>{formatValue(change.after, field)}</td>
                </>}
              </tr>
            ))}</tbody>
          </table>
        )}
      </details>
    </li>
  );
}

export default function UpdatesPage() {
  const token = useSessionStore(state => state.accessToken);
  const [draft, setDraft] = useState(emptyFilters);
  const [filters, setFilters] = useState(emptyFilters);
  const [pages, setPages] = useState<Array<UpdateCursor | null>>([null]);
  const [result, setResult] = useState<UpdatesPageResult>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [filterError, setFilterError] = useState<string>();
  const [filtersExpanded, setFiltersExpanded] = useState(false);
  const retry = useRef<() => void>(() => undefined);
  const cursor = pages[pages.length - 1];

  useEffect(() => {
    if (!token) return;
    let activeRequest: AbortController | undefined;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    let polling = true;

    async function load(visible: boolean) {
      if (activeRequest || disposed) return;
      clearTimeout(timer);
      const controller = new AbortController();
      activeRequest = controller;
      const deadline = setTimeout(() => controller.abort(), requestDeadline);
      if (visible) setBusy(true);
      try {
        const data = await getUpdates(filters, cursor, controller.signal);
        if (!disposed) {
          setResult(data);
          setError(undefined);
          polling = true;
        }
      } catch (reason) {
        if (disposed) return;
        const denied = reason instanceof ApiRequestError && (reason.status === 401 || reason.status === 403);
        if (denied) {
          setResult(undefined);
          polling = false;
        }
        setError(denied ? 'Доступ к журналу ограничен.' : 'Не удалось загрузить обновления. Повторите запрос.');
      } finally {
        clearTimeout(deadline);
        activeRequest = undefined;
        if (!disposed) {
          setBusy(false);
          if (polling) timer = setTimeout(() => void load(false), pollDelay);
        }
      }
    }

    retry.current = () => void load(true);
    setResult(undefined);
    setError(undefined);
    void load(true);
    return () => {
      disposed = true;
      activeRequest?.abort();
      clearTimeout(timer);
    };
  }, [token, filters, cursor]);

  function apply(next: UpdateFilters) {
    setFilters({ ...next });
    setPages([null]);
    setFilterError(undefined);
  }
  function submit(e: FormEvent) {
    e.preventDefault();
    if (draft.date_from && draft.date_to && draft.date_from > draft.date_to) {
      setFilterError('Дата окончания должна быть не раньше даты начала.');
      return;
    }
    apply(draft);
    setFiltersExpanded(false);
  }
  function setField(key: keyof UpdateFilters, value: string) {
    setDraft(current => ({ ...current, [key]: value }));
  }
  function filterByAuthor(actorId: number) {
    const next = { ...filters, actor_id: String(actorId) };
    setDraft(next);
    apply(next);
  }
  const filtered = Object.values(filters).some(Boolean);

  return (
    <div className="page-stack updates-page">
      <div className="page-heading">
        <div><h1>Обновления</h1><p>История изменений платформы</p></div>
        <Button type="button" variant="ghost" onClick={() => retry.current()} disabled={busy}>Обновить</Button>
      </div>
      <Button type="button" className="updates-filter-toggle" variant="ghost"
        aria-controls="updates-filters" aria-expanded={filtersExpanded}
        onClick={() => setFiltersExpanded(expanded => !expanded)}>
        {filtersExpanded ? 'Свернуть фильтры' : filtered ? 'Фильтры применены' : 'Фильтры'}
      </Button>
      <form id="updates-filters" className="section-panel updates-filters"
        data-expanded={filtersExpanded} onSubmit={submit}>
        <label>Поиск<Input type="search" value={draft.search} maxLength={120} placeholder="Имя, объект или ID"
          onChange={e => setField('search', e.target.value)} /></label>
        <label>ID автора<Input type="number" value={draft.actor_id} min={1} max={2147483647}
          onChange={e => setField('actor_id', e.target.value)} /></label>
        <label>Действие<Select value={draft.action} onChange={e => setField('action', e.target.value)}>
          <option value="">Все действия</option>
          {Object.entries(updateActions).map(([key, title]) => <option key={key} value={key}>{title}</option>)}
        </Select></label>
        <label>Категория<Select value={draft.category} onChange={e => setField('category', e.target.value)}>
          <option value="">Все категории</option>
          {Object.entries(updateCategories).map(([key, title]) => <option key={key} value={key}>{title}</option>)}
        </Select></label>
        <label>Тип объекта<Select value={draft.entity_type} onChange={e => setField('entity_type', e.target.value)}>
          <option value="">Все типы</option>
          {Object.entries(updateEntities).map(([key, title]) => <option key={key} value={key}>{title}</option>)}
        </Select></label>
        <label>С даты<Input type="date" value={draft.date_from} onChange={e => setField('date_from', e.target.value)} /></label>
        <label>По дату<Input type="date" value={draft.date_to} onChange={e => setField('date_to', e.target.value)} /></label>
        <div className="updates-buttons">
          <Button type="submit">Найти</Button>
          <Button type="button" variant="ghost" onClick={() => { setDraft(emptyFilters); apply(emptyFilters); }}>Сбросить</Button>
        </div>
        {filterError && <p className="notice error" role="alert">{filterError}</p>}
      </form>
      {error && <div className="notice error" role="alert">{error}</div>}
      <section className="section-panel updates-feed" aria-label="События журнала">
        {!result && !error && <div className="empty-state" role="status">Загрузка обновлений…</div>}
        {result && result.items.length === 0 && (
          <div className="empty-state">{filtered ? 'По выбранным условиям ничего не найдено.' :
            'История пока пуста. События появятся автоматически после административных операций.'}</div>
        )}
        {result && result.items.length > 0 && (
          <ol className="updates-events">
            {result.items.map(event => <EventEntry key={event.id} event={event} onAuthor={filterByAuthor} />)}
          </ol>
        )}
        {(pages.length > 1 || result?.next_cursor) && (
          <nav className="updates-pagination" aria-label="Страницы журнала">
            <Button type="button" variant="ghost" disabled={pages.length === 1 || busy}
              onClick={() => setPages(current => current.slice(0, -1))}>Назад</Button>
            <span>Страница {pages.length}</span>
            <Button type="button" variant="ghost" disabled={!result?.next_cursor || busy}
              onClick={() => { if (result?.next_cursor) setPages(current => [...current, result.next_cursor]); }}>Далее</Button>
          </nav>
        )}
      </section>
    </div>
  );
}
