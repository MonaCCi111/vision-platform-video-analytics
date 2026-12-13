# camera-registry — учёт камер

Реестр всех камер платформы: добавление, редактирование, удаление, техническая проверка потока
и метки пригодности (парковка, остановка, дорога и любые новые). Открывается вкладкой
«Учёт камер» в админ-панели ParkTrack. Отдельно запускать не нужно: сервис стартует вместе
с ParkTrack (`docker compose up -d --build`).

## Как устроено

```
браузер → admin-panel (nginx) → /camera-registry/ → этот сервис (FastAPI, порт 8537)
                                                      ├─ PostgreSQL ParkTrack, схема camera_registry
                                                      ├─ ParkTrack API: проверка входа и прав
                                                      └─ видеобэкенд (необязательно): CV-трансляции
```

| Файл | Что делает |
|---|---|
| `app/main.py` | камеры: список и фильтры, CRUD, статистика, выгрузка |
| `app/labels.py` | справочник меток и их назначение камерам |
| `app/access.py` | вход через сессию ParkTrack |
| `app/checker.py`, `app/providers.py` | проверка потоков и превью, адаптеры провайдеров |
| `app/integration.py` | связь с Java-медиабэкендом parktrack-media-service |
| `app/static/` | интерфейс |
| `migrations/` | таблицы и начальный список камер |

## База данных

Схема `camera_registry` в базе ParkTrack. В ParkTrack уже есть своя таблица `public.cameras`
(камеры анализа парковок) с другими обязательными полями, поэтому таблицы не смешиваются.

- `cameras` — камеры: адрес, ссылки, координаты, результат проверки.
- `labels` — справочник меток: название, цвет, порядок, `is_exclusive` (метка не сочетается с другими).
- `camera_labels` — связь «многие ко многим» между камерами и метками.
- `media_links`, `media_events`, `integration_config` — состояние CV-трансляций.

Миграции применяет сервис `camera-registry-migrate` (golang-migrate, своя таблица версий
`camera_registry_migrations`, нумерация не пересекается с `api-server/migrations`).
Новая миграция — следующий номер в `migrations/`. Начальные 37 камер загружает миграция
`000002_seed_cameras` один раз; дальше источник правды — база, Excel сервису не нужен.

## Доступ

Права устроены как у остальных разделов панели:

- `admin.camera_registry.view` — открыть вкладку, смотреть камеры, метки и выгрузки;
- `admin.camera_registry.manage` — добавлять, изменять и удалять камеры и метки, запускать проверку.

Оба права есть у глобального администратора. Ревьюер получает только `view`: кнопки изменения
скрыты, а сервис отвечает 403 на любой изменяющий запрос. Остальным права выдаются через
`user_permissions`. В реестре лежат ссылки на потоки всех камер, поэтому партнёрским ролям
права по умолчанию не выданы.

Страница берёт токен ParkTrack из браузера и обменивает его на cookie на 15 минут
(`POST /api/session`), она продлевается автоматически. Уровень доступа (`view` или `manage`)
записан в cookie и защищён подписью. Другим сервисам можно задать
`CONTROL_TOKEN` и ходить с заголовком `Authorization: Bearer <токен>`.

## Настройки

| Переменная | Назначение |
|---|---|
| `DATABASE_URL` | PostgreSQL ParkTrack |
| `PARKTRACK_API_URL` | адрес ParkTrack API, например `http://api:8000/api/v1` |
| `CAMERA_REGISTRY_SECRET` | подпись cookie и ссылок на материалы (в compose — `JWT_SECRET`) |
| `PATH_PREFIX` | префикс за nginx, `/camera-registry` |
| `CAMERA_AUTOCHECK` | `1` — при старте проверять непроверенные камеры, `0` — нет |
| `MEDIA_BACKEND_URL` | Java-медиабэкенд; в Compose подключён к http://java-media:8080 |
| `MEDIA_SERVICE_TOKEN` | общий bearer-токен Java, совпадает с API/worker |
| `CONTROL_TOKEN` | токен для других сервисов; пусто — такого входа нет |
| `PUBLIC_BASE_URL` | внешний адрес для ссылок на HLS, если он отличается от адреса запроса |

## API

Полный список — Swagger на `/camera-registry/docs` (после входа в панель).

- `GET/POST /api/cameras`, `GET/PUT/PATCH/DELETE /api/cameras/{id}` — камеры.
  Фильтр по меткам: `?has=1&has=2&not=3`, `has=unset` — камеры без меток.
- `GET/POST /api/labels`, `PUT/DELETE /api/labels/{id}` — справочник меток.
- `PATCH /api/cameras/{id}` с `{"label_ids": [1, 2]}` — назначить камере метки.
- `POST /api/cameras/{id}/check`, `POST /api/check` — проверка потоков.
- `GET /api/export.csv?label=1&fmt=xlsx`, `GET /api/export_filtered.csv` — выгрузка.

## Проверка потоков вручную

```bash
docker compose exec camera-registry python -m app.checker --all
```

## Тесты

Нужна пустая база PostgreSQL:

```bash
TEST_DATABASE_URL=postgresql://user:pass@127.0.0.1:5432/db python -m pytest tests
```

## Медиафункции после объединения

Кнопка «Материалы для обучения» открывает общий модуль JPEG/MP4 и расписаний. В диалоге CV доступен HLS-плеер. Каталог подключается к тому же Java и сервисному токену, что media-worker. Подробности в [документе объединения](../docs/CAMERA_REGISTRY_MEDIA_MERGE.md).

[Модули анализа и API ссылок на материалы](../docs/CAMERA_MODULES_AND_MATERIALS.md).
