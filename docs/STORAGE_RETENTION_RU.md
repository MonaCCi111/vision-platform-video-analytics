# ParkTrack: безопасное обслуживание снимков и логов

## Назначение

Основной потребитель диска по диагностике 07.11.2026 — снимки RustFS (~3,8 ГБ в `parktrack-snapshots/camera-snapshots`). PostgreSQL ~85 МБ, RustFS logs ~18 МБ. HTTP 500 может иметь и другие причины, помимо заполнения диска.

Реализована CLI-утилита в образе API: `python -m src.maintenance.snapshot_cleanup`. **По умолчанию только просмотр (`dry-run`)**. Никаких удалений при деплое. Изменение данных происходит **только с `--apply`**.

## Что удаляется

- У каждого `camera_id` сохраняются минимум **две последние полные тройки** `raw`, `annotated`, `labels`, даже если записи повторены для нескольких парковочных зон.
- Снимки моложе 24 часов не удаляются, даже если не входят в две последние тройки.
- Старые тройки удаляются из `metadata.snapshots` в PostgreSQL **без удаления самих наблюдений**; затем S3 API удаляет три объекта.
- Устаревшие S3-объекты, не упоминаемые ни одной записью `metadata.snapshots`, выявляются отдельной проверкой и удаляются только с `--apply` после того же 24-часового периода.
- Строки без `camera_id`, неполные тройки или ссылки на неожиданный bucket/prefix не удаляются как тройки. Ссылки на старые неполные тройки могут мешать уборке: их нужно рассматривать отдельно.
- За один запуск лимит **100 троек и 100 объектов-сирот**. Можно переопределить `--max-delete`.

**Оговорки**: старые снимки в истории перестанут открываться (поля URL будут пустыми), но метрики наблюдения сохранятся. Очистка S3 и PostgreSQL не атомарна: при аварии между шагами временно остаются объекты-сироты, которые следующий запуск удалит. Не включайте на продакшене без проверки `dry-run` и резервной копии БД. Если включено S3 versioning, удаление ключа не гарантирует освобождения всех версий. Для RustFS/audit logs нужна отдельная политика после проверки формата и ротации.

## Развёртывание

1. Изменения поместить в GitHub (`main`) и запустить существующий manual workflow. Он пересобирает **только `api` и `admin-panel`**, другие контейнеры не перезапускает.
2. На сервере (не печатая `.env`):

   ```bash
   cd /home/elli_pk/ParkTrack-local
   sudo docker compose exec -T api python -m src.maintenance.snapshot_cleanup
   ```

   Проверить отчёт `DRY_RUN`, `eligible_groups`, `safe_groups`, `Old unreferenced objects`. Первый просмотр может занять время при большом числе S3-объектов.
3. Проверить резервные копии PostgreSQL и RustFS, а также работу Admin Panel и последних снимков.
4. **Только после проверки отчёта** разрешить применение небольшими порциями:

   ```bash
   sudo docker compose exec -T api python -m src.maintenance.snapshot_cleanup --apply --max-delete 10
   ```

5. Повторить `dry-run` и проверить диск `df -h`, снимки, API `/api/v1/health` и контейнеры `sudo docker compose ps`.

## Автоматический запуск после приёмки

Добавьте на сервере root-owned systemd timer (см. `deploy/storage/parktrack-storage-cleanup.service` и `.timer`). По умолчанию service оставлен **в dry-run**, чтобы сначала наблюдать результаты. После полной приёмки можно заменить `ExecStart` на команду с `--apply --max-delete 100`, затем `systemctl daemon-reload`. Файлы unit-ов должны принадлежать root. Не включайте до оценки фактических показателей и проверки резервных копий.

Логи Docker ограничены `json-file` с `max-size: 10m`, `max-file: 3` в `docker-compose.yml`. Параметры применяются **только при пересоздании конкретного контейнера**. Текущий workflow пересоздаёт `api` и `admin-panel`; `detector`, `postgres`, `minio` не трогает. Не запускайте `docker compose up` для всех сервисов лишь ради логирования.

Кеш сборок Docker отдельно проверяется командой `sudo docker builder du`; после оценки допустимо `sudo docker builder prune --filter until=168h` (без удаления томов). Автоматическую очистку кеша лучше включать отдельно от ретенции снимков.

## Мониторинг

- `df -h /` — свободное место, предупреждать при ≥ 85%.
- `sudo docker system df` — Docker images/cache/volumes.
- `sudo docker compose ps` — состояние контейнеров.
- `sudo docker compose exec -T api python -m src.maintenance.snapshot_cleanup` — безопасный отчёт.
- `sudo journalctl -u parktrack-storage-cleanup.service --no-pager -n 80` — журнал автоматизации, если timer включён.

Утилита не удаляет PostgreSQL volume, MinIO volume целиком и Docker-образы.
