# Запуск vision-platform с Java-медиасервисом

Используйте ветку main в обоих репозиториях. По умолчанию открывается панель admin-panel-veta.

## Обычный запуск main без Java
Из vision-platform:
~~~powershell
docker compose -f docker-compose.yml up -d --build
~~~
Используется Dockerfile.app, существующие PostgreSQL/S3, JWT/API_TOKEN и настройки main.
Java SDK, токен и соседняя Java-папка этому режиму не нужны.
Учёт камер добавляет схему camera_registry в ту же БД; API ожидает обе цепочки миграций.
Локальные MP4/изображения сохраняют обычный direct-сценарий main.

## Первый запуск с медиасервисом
Нужны Docker Desktop с Linux containers, Compose с additional_contexts и две соседние папки.
Существующие .env с сервера не перезаписывайте чужими файлами. Впишите свои локальные пути:
~~~powershell
$javaRoot = 'F:/Java/parktrack-media-service'
$parkRoot = 'F:/Java/vision-platform'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$javaRoot/scripts/Prepare-Docker.ps1" -ParkTrackRoot $parkRoot
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$javaRoot/scripts/Start-Docker.ps1"
Set-Location -LiteralPath $parkRoot
docker compose -f docker-compose.yml -f compose.media.yaml up -d --build
~~~
Prepare-Docker сохраняет существующие секреты и согласует service token/сеть/путь SDK.
Java запускается отдельно. ParkTrack media overlay включает SDK в API, media-worker,
подключение к Java, генератор локального HLS и раздачу demo. Bootstrap overlay использует
этот HLS; обычный bootstrap main продолжает использовать локальный MP4.
Миграции выполняются автоматически: API до 25, каталог до 6; Java Flyway до V10.
Bootstrap использует DEMO_ADMIN_EMAIL/DEMO_ADMIN_PASSWORD из вашего .env.
Изменение env не меняет пароль уже существующего пользователя.

## Повторный запуск
После изменения кода пересоберите образы той же командой. Для уже собранных образов:
~~~powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$javaRoot/scripts/Start-Docker.ps1" -NoBuild
Set-Location -LiteralPath $parkRoot
docker compose -f docker-compose.yml -f compose.media.yaml up -d --no-build
~~~
Не запускайте worker на старой схеме. Не применяйте down -v для нужных данных.

## Адреса и связь
- Панель: http://127.0.0.1:5173, ParkTrack API: http://127.0.0.1:8000/api/v1.
- Учёт камер: вкладка панели, backend 8537.
- Java: http://127.0.0.1:8080; внутри общей сети http://java-media:8080.
- MEDIA_SERVICE_TOKEN совпадает в Java и ParkTrack.
- MEDIA_NETWORK задаёт общую Docker-сеть, MEDIA_REPOSITORY — папку Java SDK.
- CAMERA_REGISTRY_TOKEN совпадает с CONTROL_TOKEN каталога; по умолчанию используется общий service token.
- PostgreSQL/S3 и ключи авторизации main не заменяются Java-настройками.
- Видео/JPEG/ZIP лежат в Java files volume; БД Java хранит состояния и метаданные.
- Потоки и материалы передаются по HTTP соответствующего сервиса, отдельные порты для JPEG/MP4/ZIP не нужны.
- Адрес камеры не требует списка разрешённых хостов. Managed-вход: RTSP или прямой HLS .m3u8.

## Работа
Добавьте камеру в учёт, подключите «Модули анализа → parking».
Подготовка общего HLS выполняется автоматически. CV-диалог позволяет ручной просмотр/HLS/JPEG.
«Задачи → Материалы» содержит готовые JPEG/MP4, rename/delete и выбранные ZIP.
Файлы остаются после завершения задания. Удаление оригинала не удаляет независимую копию ZIP.
Training-функции доступны пользовательскому admin; reviewer и технический токен доступа не имеют.
Новый per-camera scheduler main использует source_view=analysis, поэтому получает общий HLS
для managed-камер, сохраняя индивидуальное планирование и обычный configured GET для интерфейса.

## Если не работает
~~~powershell
docker compose -f docker-compose.yml -f compose.media.yaml ps
docker compose -f docker-compose.yml -f compose.media.yaml logs --tail 80 api media-worker camera-registry
~~~
Java: аналогичные ps/logs с --env-file .env.docker -f compose.media.yaml в Java-папке.
Проверьте версии схем, совпадение токенов, общую сеть и актуальность кода в обеих папках.
503/HLS_UNAVAILABLE: проверьте реальную доступность входного URL из Java и статус HLS.
403 источника — отказ провайдера; thumbnail и health Java не подтверждают готовность камеры.
Не отключайте TLS verification ради публичной камеры. Секреты/дампы/материалы в Git не добавляйте.


## Автоматическое обновление ссылок и кадров

Сохраняйте страницу камеры и исходный URL в каталоге. Токен в HLS-ссылке может
меняться: media-worker получает текущий URL через адаптер каталога каждые 5 минут.
После ошибки подключения проверка ускоряется до 60 секунд. Обновление доступа
сохраняет Java source ID, привязки модулей, записи и расписания.

«Обновить превью» и периодический запуск получают кадр из общего живого HLS.
Готовый JPEG провайдера может оказаться старым даже при HTTP 200; он не заменяет
попытку получить свежий кадр. Неудачные кадры один раз запрашиваются повторно,
последовательно после основной очереди, с перечитыванием текущих настроек камер.
Старый кадр не выдаётся за успешно обновлённый. Интерфейс показывает этап повтора.

HLS запускается при просмотре, анализе или получении кадра. Временный потребитель
кадра освобождается после запроса; остановленный HLS без потребителей — обычное состояние.
Постоянные модули и ручной просмотр сохраняют свои независимые подписки.

Для небольшой ВМ задайте CAMERA_PREVIEW_MAX_CONCURRENT=1 в ParkTrack .env.
Допустимая параллельность — от 1 до 3, по умолчанию 3. Часовая очередь также
поддерживает одно рабочее место. Это ограничение проверки кадров, а не числа камер в БД.
Java отдельно поддерживает HLS_VIDEO_PRESET=ultrafast и HLS_ENCODER_THREADS=1
для ограничения нагрузки кодирования; настройки описаны в её DOCKER_PARKTRACK.md.

Страница каталога работает на HTTP без crypto.randomUUID: ID запросов генерируются
через getRandomValues, если нативный randomUUID недоступен. HTML каталога отдаётся
с no-store, а iframe панели получает версию при монтировании. Проверка сессии имеет таймаут.
