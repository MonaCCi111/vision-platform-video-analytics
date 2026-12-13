# Публикация VETA Landing

## Docker service

```yaml
landing:
  build:
    context: ./veta-landing
  ports:
    - "127.0.0.1:8081:80"
  depends_on:
    api:
      condition: service_healthy
  restart: unless-stopped
```

Внешний reverse proxy направляет публичный hostname на `127.0.0.1:8081`.

## API

`nginx.conf` проксирует `/api/` в Docker service `api:8000`. Объекты и `zoneIds` задаются в `config.js`.

## Форма

Получатель заявок задаётся через `leadEmail` в `config.js`. Форма отправляет данные через FormSubmit. При первой отправке адрес получателя необходимо подтвердить по письму активации. Если используется собственный серверный обработчик, его URL можно указать в `formEndpoint`.

## Домен

Рекомендуемая схема:

- основной домен → лендинг;
- `app.` поддомен → `admin-panel-veta`.

DNS и TLS настраиваются на уровне внешнего reverse proxy.
