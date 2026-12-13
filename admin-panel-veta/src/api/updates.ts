import { buildQuery, request } from './http';

export const updateActions = {
  create: 'Создание',
  update: 'Изменение',
  delete: 'Удаление',
  enable: 'Включение',
  disable: 'Отключение',
  permission_change: 'Изменение прав',
  accepted: 'Запрос принят',
  started: 'Обработка началась',
  completed: 'Завершение',
  failed: 'Сбой'
};

export const updateCategories = {
  cameras: 'Камеры и парковки',
  registry: 'Учёт камер',
  zones: 'Зоны',
  users: 'Пользователи',
  permissions: 'Права доступа',
  partners: 'Партнёры',
  modules: 'Модули анализа',
  materials: 'Материалы и обучение'
};

export const updateEntities = {
  camera: 'Камера парковки',
  registry_camera: 'Камера из реестра',
  registry_label: 'Метка реестра',
  registry_video: 'Видеоисточник',
  registry_check: 'Пакетная проверка',
  registry_stream: 'Предпросмотр',
  zone: 'Зона',
  user: 'Пользователь',
  partner: 'Партнёр',
  partner_member: 'Участник партнёра',
  module: 'Модуль',
  module_attachment: 'Модуль камеры',
  training_job: 'Задание на сбор материалов',
  material_export: 'Экспорт материалов',
  material: 'Материал'
};

export type ChangeValue = string | number | boolean | number[] | null;
export type UpdateChange = { before: ChangeValue; after: ChangeValue; redacted: boolean };
export type UpdateEvent = {
  id: number;
  occurred_at: string;
  actor_name: string;
  actor_id: number | null;
  actor_type: 'user' | 'service' | 'system' | 'unknown';
  actor_role: string | null;
  source: string;
  action: keyof typeof updateActions;
  category: keyof typeof updateCategories;
  entity_type: keyof typeof updateEntities;
  entity_id: string;
  entity_name: string | null;
  description: string;
  changes: Record<string, UpdateChange>;
  metadata: Record<string, string | number>;
  operation_id: string;
};

export type UpdateCursor = { before_time: string; before_id: number };
export type UpdatesPageResult = { items: UpdateEvent[]; next_cursor: UpdateCursor | null };
export type UpdateFilters = {
  search: string;
  actor_id: string;
  action: string;
  category: string;
  entity_type: string;
  date_from: string;
  date_to: string;
};

export function localDateBoundary(date: string, nextDay = false): string | undefined {
  if (!date) return undefined;
  const boundary = new Date(date + 'T00:00:00');
  if (nextDay) boundary.setDate(boundary.getDate() + 1);
  return boundary.toISOString();
}

export function getUpdates(filters: UpdateFilters, cursor: UpdateCursor | null, signal: AbortSignal) {
  const params = buildQuery({
    ...filters,
    ...cursor,
    search: filters.search.trim(),
    date_from: localDateBoundary(filters.date_from),
    date_to: localDateBoundary(filters.date_to, true)
  });
  return request<UpdatesPageResult>('GET', '/admin/updates' + params, undefined, { signal, log: false });
}
