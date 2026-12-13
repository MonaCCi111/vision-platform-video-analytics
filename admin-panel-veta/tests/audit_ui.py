"""Локальная браузерная приёмка с реальными PostgreSQL, API и реестром."""
import json
import os
import re
import secrets
from base64 import b64decode
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from time import monotonic
from urllib.parse import urlparse

import psycopg
import requests
from passlib.hash import pbkdf2_sha256
from playwright.sync_api import expect, sync_playwright

SITE = "http://127.0.0.1:5173"
API = "http://127.0.0.1:8000/api/v1"
REGISTRY = "http://127.0.0.1:8537"
UPDATES = "/admin/updates"
SCREENSHOTS = Path(os.environ["VETA_UI_SCREENSHOTS"])
PASSWORD = secrets.token_urlsafe(24)
ADMIN_A = "Анна Орлова"
ADMIN_B = "Илья Соколов"
SOURCE = SITE + "/audit-fixture.gif"
GIF = b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7")


def verify(response, code):
    assert response.status_code == code, f"Ожидался HTTP {code}, получен {response.status_code}"
    return response.json() if response.content else None


def seed_accounts():
    accounts = {
        "anna": (ADMIN_A, "admin"),
        "ilya": (ADMIN_B, "admin"),
        "user": ("Мария Белова", "user"),
        "reviewer": ("Виктор Смирнов", "reviewer"),
        "partner": ("Олег Тихонов", "user"),
    }
    hashed = pbkdf2_sha256.hash(PASSWORD)
    with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
        database = connection.execute("SELECT current_database()").fetchone()[0]
        if not database.startswith("vision_test_"):
            raise RuntimeError("Приёмке требуется отдельная база vision_test_*")
        assert connection.execute("SELECT count(*) FROM public.audit_events").fetchone()[0] == 0
        for login, (name, role) in accounts.items():
            connection.execute(
                "INSERT INTO public.users (email, full_name, hashed_password, global_role) VALUES (%s,%s,%s,%s)",
                (login + "@example.org", name, hashed, role),
            )


def browser_context(browser, *, viewport=None):
    context = browser.new_context(
        viewport=viewport or {"width": 1440, "height": 900}, locale="ru-RU",
        timezone_id="Europe/Moscow", service_workers="block", color_scheme="light",
    )

    def route_local(route):
        url = route.request.url
        if url == SOURCE:
            route.fulfill(content_type="image/gif", body=GIF)
        elif url.startswith((SITE + "/", API + "/", REGISTRY + "/")):
            route.continue_()
        else:
            route.abort()

    context.route("**/*", route_local)
    context.set_default_timeout(8_000)
    return context


def login(page, name):
    page.goto(SITE + "/#/login")
    page.locator("input[type=email]").fill(name + "@example.org")
    page.locator("input[type=password]").fill(PASSWORD)
    with page.expect_response(lambda response: response.url == API + "/auth/login") as logged_in:
        page.get_by_role("button", name="Войти", exact=True).click()
    response = logged_in.value
    assert response.ok
    expect(page.get_by_role("button", name="Выйти", exact=True)).to_be_visible(timeout=15_000)
    return {"Authorization": "Bearer " + response.json()["access_token"]}


def open_updates(page):
    page.get_by_role("button", name="Обновления", exact=True).click()
    expect(page.get_by_role("heading", name="Обновления", exact=True)).to_be_visible()


def refresh(page):
    page.get_by_role("button", name="Обновить", exact=True).click()


def row(page, name, action=None):
    candidates = page.locator(".updates-event").filter(has_text=name)
    if action:
        candidates = candidates.filter(has=page.locator(".updates-action").get_by_text(action, exact=True))
    return candidates


def safe_capture(page, file):
    # Все скриншоты делаются с отключёнными журналом сетевых запросов и диалогами входа.
    expect(page.get_by_role("heading", name="Обновления", exact=True)).to_be_visible()
    page.screenshot(path=str(SCREENSHOTS / file), animations="disabled")


def after_write(page, method, path, action):
    with page.expect_response(lambda response: response.request.method == method
                              and urlparse(response.url).path == path, timeout=15_000) as change:
        action()
    assert change.value.ok, f"{method} завершился HTTP {change.value.status}"
    return change.value


def note(message):
    print("PASS " + message, flush=True)


def check_layout(page):
    for width, height in ((1920, 1080), (1440, 900), (1280, 720), (390, 844)):
        page.set_viewport_size({"width": width, "height": height})
        page.locator(".updates-page h1").scroll_into_view_if_needed()
        assert page.evaluate("""() => {
            const main = document.querySelector('main');
            const feed = document.querySelector('.updates-feed');
            return document.documentElement.scrollWidth <= innerWidth
                && main.scrollWidth <= main.clientWidth + 1
                && feed.scrollWidth <= feed.clientWidth + 1;
        }"""), f"Горизонтальное переполнение на {width}×{height}"
        expect(page.get_by_role("heading", name="Обновления", exact=True)).to_be_visible()
        if width == 390:
            expect(page.locator(".updates-filters")).to_be_hidden()
            page.get_by_role("button", name=re.compile("^Фильтры")).click()
            expect(page.get_by_role("searchbox", name="Поиск")).to_be_visible()
            page.get_by_role("button", name="Свернуть фильтры").click()
        else:
            expect(page.get_by_role("searchbox", name="Поиск")).to_be_visible()
        if width == 1440:
            continue
        safe_capture(page, f"viewport-{width}x{height}.png")
    page.set_viewport_size({"width": 1440, "height": 900})


def run():
    SCREENSHOTS.mkdir(parents=True, exist_ok=True)
    seed_accounts()
    network = requests.Session()
    network.trust_env = False
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.environ.get("CHROMIUM_EXECUTABLE") or None,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-background-networking"],
        )
        print(f"Chromium {browser.version}", flush=True)
        a_context = browser_context(browser)
        b_context = browser_context(browser)
        a, b = a_context.new_page(), b_context.new_page()
        anna, ilya = login(a, "anna"), login(b, "ilya")
        assert anna != ilya
        held_requests = []
        b.route("**/admin/updates*", lambda route: held_requests.append(route))
        open_updates(b)
        expect(b.get_by_role("status").get_by_text("Загрузка обновлений…")).to_be_visible()
        # Первое соединение остаётся намеренно подвешенным. Дедлайн должен освободить интерфейс.
        expect(b.locator(".updates-page > .notice.error")).to_contain_text(
            "Не удалось загрузить обновления.", timeout=11_000)
        assert held_requests
        for held in held_requests:
            held.abort()
        b.unroute("**/admin/updates*")
        refresh(b)
        expect(b.get_by_text("История пока пуста.", exact=False)).to_be_visible()
        safe_capture(b, "00-poll-before.png")
        note("Первичная загрузка, пустая история, дедлайн зависшего запроса и повтор")

        a.get_by_role("button", name="Камеры", exact=True).click()
        a.get_by_role("button", name=re.compile("Добавить камеру")).click()
        form = a.locator(".add-camera-form")
        form.get_by_label("Адрес камеры").fill("Учебный корпус")
        form.get_by_placeholder("Название камеры").fill("Камера у входа")
        form.get_by_placeholder("https://... или rtsp://...").fill(SOURCE)
        form.locator('input[step="any"]').nth(0).fill("55.75")
        form.locator('input[step="any"]').nth(1).fill("37.62")
        b_survey = []
        b.on("response", lambda r: b_survey.append(r.url) if "/admin/updates" in r.url and r.request.method == "GET" else None)
        saved = after_write(a, "POST", "/api/v1/cameras/new",
                            lambda: form.get_by_role("button", name="Создать", exact=True).click())
        first_id = saved.json()["camera_id"]
        since = monotonic()
        incoming = row(b, "Камера у входа", "Создание")
        frames_path = os.environ.get("VETA_UI_VIDEO_FRAMES")
        if frames_path:
            frames = Path(frames_path)
            frames.mkdir(parents=True, exist_ok=True)
            index = 0
            while not incoming.is_visible() and monotonic() - since < 17.5:
                b.screenshot(path=str(frames / f"{index:04d}.png"))
                index += 1
                b.wait_for_timeout(500)
            expect(incoming.get_by_text(ADMIN_A, exact=True)).to_be_visible(timeout=1000)
            wait_b = monotonic() - since
            for index in range(index, index + 6):
                b.screenshot(path=str(frames / f"{index:04d}.png"))
        else:
            expect(incoming.get_by_text(ADMIN_A, exact=True)).to_be_visible(timeout=17_500)
            wait_b = monotonic() - since
        created_at = datetime.fromisoformat(incoming.locator("time").get_attribute("datetime"))
        assert abs((datetime.now(created_at.tzinfo) - created_at).total_seconds()) < 35
        assert b_survey
        safe_capture(b, "01-poll-after.png")
        note(f"Создание камеры в браузере Анны → лента Ильи за {wait_b:.2f} с")

        camera_detail = a.locator(".camera-settings-grid")
        if not camera_detail.is_visible():
            a.get_by_text("Камера у входа", exact=True).first.click()
        camera_detail.get_by_placeholder("Название камеры").fill("Камера у главного входа")
        camera_detail.locator('input[type="number"]').first.fill("1280")
        after_write(a, "PUT", f"/api/v1/cameras/{first_id}",
                    lambda: a.get_by_role("button", name="Сохранить настройки").click())

        # Зону создаём и редактируем через настоящий API с JWT, полученным при входе Ильи в этой сессии.
        # Цель браузерной приёмки для зоны — её отображение в журнале.
        zone = verify(network.post(API + "/zones/new", headers=ilya, json={
            "title": "Учебная парковка", "camera_id": first_id, "capacity": 4,
        }, timeout=5), 201)
        zone_id = zone["zone_id"]
        verify(network.put(API + f"/zones/{zone_id}", headers=ilya, json={"capacity": 6}, timeout=5), 200)
        open_updates(a)
        expect(row(a, "Учебная парковка", "Изменение").get_by_text(ADMIN_B, exact=True)).to_be_visible()
        safe_capture(a, "02-two-admins.png")
        event = row(a, "Камера у главного входа", "Изменение")
        event.locator("summary").click()
        expect(event.get_by_role("cell", name="Камера у входа", exact=True)).to_be_visible()
        expect(event.get_by_role("cell", name="1 280", exact=True)).to_be_visible()
        time_value = event.locator("time").get_attribute("datetime")
        assert datetime.fromisoformat(time_value).tzinfo is not None
        safe_capture(a, "03-change-details.png")
        event.locator("summary").click()
        note("Авторы, время, категории и безопасное сравнение полей камеры и зоны")

        a.get_by_text("С даты", exact=True).locator("input").fill("2026-03-03")
        a.get_by_text("По дату", exact=True).locator("input").fill("2026-03-02")
        a.get_by_role("button", name="Найти", exact=True).click()
        expect(a.get_by_role("alert").get_by_text("Дата окончания должна быть не раньше даты начала.")).to_be_visible()
        a.get_by_role("button", name="Сбросить", exact=True).click()
        a.get_by_role("searchbox", name="Поиск").fill("Учебная парковка")
        a.get_by_role("combobox", name="Категория", exact=True).select_option("zones")
        a.get_by_role("combobox", name="Действие", exact=True).select_option("update")
        a.get_by_role("combobox", name="Тип объекта", exact=True).select_option("zone")
        today = datetime.now(ZoneInfo("Europe/Moscow")).date().isoformat()
        a.get_by_label("С даты", exact=True).fill(today)
        a.get_by_label("По дату", exact=True).fill(today)
        a.get_by_role("button", name="Найти", exact=True).click()
        expect(a.locator(".updates-event")).to_have_count(1)
        safe_capture(a, "04-filters.png")
        expect(a.get_by_role("searchbox", name="Поиск")).to_have_value("Учебная парковка")
        a.get_by_role("button", name=ADMIN_B, exact=True).click()
        assert int(a.get_by_label("ID автора").input_value()) > 0
        expect(a.locator(".updates-event")).to_have_count(1)
        a.get_by_role("searchbox", name="Поиск").fill("Несуществующее название")
        a.get_by_role("button", name="Найти", exact=True).click()
        expect(a.get_by_text("По выбранным условиям ничего не найдено.")).to_be_visible()
        a.get_by_role("button", name="Сбросить", exact=True).click()
        expect(a.locator(".updates-event").first).to_be_visible()
        note("Поиск, фильтрация по автору, действию, категории, типу, проверка периода и сброс")

        b.get_by_role("button", name="Учёт камер", exact=True).click()
        frame = b.frame_locator('iframe[title="Учёт камер"]')
        frame.locator("#add-camera").click(timeout=15_000)
        assert any(cookie["httpOnly"] and cookie["sameSite"] == "Strict"
                   and cookie["path"] == "/camera-registry" for cookie in b_context.cookies())
        frame.locator("#camera-form [name=name]").fill("Камера реестра у шлагбаума")
        frame.locator("#camera-form [name=stream_url]").fill("rtsp://127.0.0.1:65530/fixture")
        start = monotonic()
        new_card = after_write(b, "POST", "/camera-registry/api/cameras", lambda: frame.locator("#camera-save").click())
        registry_id = new_card.json()["id"]
        target = row(a, "Камера реестра у шлагбаума", "Создание")
        expect(target.get_by_text(ADMIN_B, exact=True)).to_be_visible(timeout=17_500)
        wait_a = monotonic() - start
        target.locator("summary").click()
        expect(target.get_by_text(re.compile("ID объекта.*Учёт камер"))).to_be_visible()
        safe_capture(a, "05-camera-registry.png")
        card = frame.locator(f'[data-camera-id="{registry_id}"]')
        card.get_by_role("button", name="изменить", exact=True).click()
        frame.locator("#camera-form [name=name]").fill("Камера реестра у ворот")
        after_write(b, "PUT", f"/camera-registry/api/cameras/{registry_id}",
                    lambda: frame.locator("#camera-save").click())
        expect(card.get_by_text("Камера реестра у ворот")).to_be_visible()
        b.once("dialog", lambda dialog: dialog.accept())
        after_write(b, "DELETE", f"/camera-registry/api/cameras/{registry_id}",
                    lambda: card.get_by_role("button", name="удалить", exact=True).click())
        refresh(a)
        expect(row(a, "Камера реестра у ворот", "Удаление").get_by_text(ADMIN_B, exact=True)).to_be_visible()
        expect(row(a, "Камера реестра у ворот", "Изменение")).to_have_count(1)
        expect(row(a, "Камера реестра у шлагбаума", "Создание")).to_have_count(1)
        note(f"Сессия реестра HttpOnly/SameSite, создание, изменение, удаление; Илья → Анна за {wait_a:.2f} с")

        body = {"name": "<b>Скрыть HTML</b>", "stream_url": "rtsp://127.0.0.1:65530/local",
                "notes": "private-fixture-" + secrets.token_hex(18)}
        technical = {"Authorization": "Bearer " + os.environ["CONTROL_TOKEN"]}
        technical_row = verify(network.post(REGISTRY + "/api/cameras", headers=technical, json=body, timeout=5), 201)
        control = verify(network.get(API + UPDATES, headers=anna, params={"search": technical_row["id"],
                                                                        "category": "registry"}, timeout=5), 200)
        created = next(ev for ev in control["items"] if ev["entity_id"] == str(technical_row["id"]) and ev["action"] == "create")
        assert created["actor_type"] == "service" and created["actor_id"] is None
        assert created["entity_name"] is None
        private_fragment = secrets.token_hex(22)
        private_url = "rtsp://demo:" + private_fragment + "@127.0.0.1:65530/changed"
        verify(network.put(REGISTRY + f"/api/cameras/{technical_row['id']}", headers=technical,
                           json={**body, "stream_url": private_url}, timeout=5), 200)
        response = network.get(API + UPDATES, headers=anna, timeout=5)
        verify(response, 200)
        assert all(value not in response.text for value in (PASSWORD, body["notes"], private_fragment,
                                                            "<b>Скрыть HTML</b>", os.environ["CONTROL_TOKEN"]))
        refresh(a)
        expect(row(a, "Сервис учёта камер").first).to_be_visible()
        page_text = a.locator(".updates-page").inner_text()
        assert all(value not in page_text for value in (body["notes"], private_fragment, "Скрыть HTML"))
        with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
            raw = connection.execute("SELECT string_agg(row_to_json(a)::text, '') FROM public.audit_events a").fetchone()[0]
            password_hash = connection.execute(
                "SELECT hashed_password FROM public.users WHERE email='anna@example.org'").fetchone()[0]
        cookies = [cookie["value"] for cookie in b_context.cookies() if cookie["httpOnly"]]
        blocked_values = [PASSWORD, password_hash, body["notes"], private_fragment, "<b>Скрыть HTML</b>",
                          os.environ["CONTROL_TOKEN"], anna["Authorization"][7:], *cookies]
        assert all(value not in data for data in (raw, response.text, page_text) for value in blocked_values)
        note("Служебное авторство и конфиденциальность в PostgreSQL, API и DOM")

        for idx in range(26):
            verify(network.put(API + f"/zones/{zone_id}", headers=anna,
                              json={"title": "Учебная парковка", "capacity": 10 + idx}, timeout=5), 200)
        open_updates(b)
        b.get_by_role("searchbox", name="Поиск").fill("Учебная парковка")
        b.get_by_role("button", name="Найти", exact=True).click()
        expect(b.locator(".updates-event")).to_have_count(25)
        b.get_by_role("button",name="Далее",exact=True).click()
        expect(b.get_by_text("Страница 2", exact=True)).to_be_visible()
        expect(b.locator(".updates-event")).to_have_count(3)
        stable = b.locator(".updates-event").all_inner_texts()
        counter = len(b_survey)
        verify(network.put(API + f"/zones/{zone_id}", headers=anna, json={"capacity": 42}, timeout=5), 200)
        b.wait_for_event("response", predicate=lambda response: "/admin/updates" in response.url and response.request.method == "GET", timeout=17_500)
        assert len(b_survey) > counter
        expect(b.get_by_text("Страница 2", exact=True)).to_be_visible()
        expect(b.get_by_role("searchbox",name="Поиск")).to_have_value("Учебная парковка")
        assert b.locator(".updates-event").all_inner_texts() == stable
        b.get_by_role("button",name="Назад",exact=True).click()
        expect(b.get_by_text("Страница 1", exact=True)).to_be_visible()
        b.unroute("**/admin/updates*")
        b.route("**/admin/updates*", lambda route: route.abort())
        refresh(b)
        expect(b.locator(".updates-page > .notice.error")).to_be_visible()
        expect(b.locator(".updates-event")).to_have_count(25)
        b.unroute("**/admin/updates*")
        expect(b.locator(".updates-page > .notice.error")).to_be_hidden(timeout=17_500)
        expect(b.get_by_label("Поиск")).to_have_value("Учебная парковка")
        note("Фоновый опрос сохраняет страницу и фильтры; список переживает потерю и восстановление связи")

        verify(network.delete(API + f"/zones/{zone_id}", headers=ilya, timeout=5), 204)
        a.get_by_role("button", name="Камеры", exact=True).click()
        a.get_by_text("Камера у главного входа", exact=True).first.click()
        a.get_by_role("button", name="Удалить", exact=True).and_(a.locator("button:enabled")).click()
        after_write(a, "DELETE", f"/api/v1/cameras/{first_id}", lambda: (
            a.get_by_role("dialog").get_by_role("button", name="Удалить", exact=True).click()
        ))
        open_updates(a)
        expect(row(a, "Камера у главного входа", "Удаление")).to_be_visible()
        verify(network.get(API + UPDATES, timeout=5), 401)
        verify(network.get(API + UPDATES, headers=technical, timeout=5), 401)
        verify(network.get(API + UPDATES, headers={"Authorization": "Bearer " + os.environ["API_TOKEN"]}, timeout=5), 403)

        partner = verify(network.post(API + "/partners/new", headers=anna, json={
            "legal_name": "Учебный оператор", "slug": "fixture-partner",
            "contact_email": "contact@example.org", "contact_phone": "+74951234567",
        }, timeout=5), 201)
        partner_profile = verify(network.post(API + "/auth/login", json={"login": "partner@example.org",
                                                                        "password": PASSWORD}, timeout=5), 200)["user"]
        verify(network.post(API + f"/partners/{partner['partner_id']}/members", headers=anna,
                            json={"user_id": partner_profile["user_id"], "user_role": "partner_owner"}, timeout=5), 201)
        for login_name in ("user", "reviewer", "partner"):
            restricted = browser_context(browser)
            page = restricted.new_page()
            restricted_token = login(page, login_name)
            expect(page.get_by_role("button", name="Обновления", exact=True)).to_have_count(0)
            page.goto(SITE + "/#/updates")
            expect(page.get_by_text("Для этого раздела у текущей сессии недостаточно прав.")).to_be_visible()
            verify(network.get(API + UPDATES, headers=restricted_token, timeout=5), 403)
            restricted.close()
        guest = browser_context(browser)
        guest_page = guest.new_page()
        guest_page.goto(SITE + "/#/updates")
        expect(guest_page.get_by_role("button", name="Войти", exact=True)).to_be_visible()
        guest.close()
        note("Прямой маршрут, меню и API для обычного пользователя, ревьюера, партнёра, гостя и API_TOKEN")

        a.get_by_role("combobox", name="Категория", exact=True).select_option("registry")
        a.get_by_role("button", name="Найти", exact=True).click()
        expect(row(a, "Камера реестра у ворот", "Удаление")).to_be_visible()
        safe_capture(a, "01-overview.png")
        check_layout(a)
        light_background = a.locator(".updates-feed").evaluate("element => getComputedStyle(element).backgroundColor")
        a.emulate_media(color_scheme="dark")
        assert a.evaluate("matchMedia('(prefers-color-scheme: dark)').matches")
        assert a.locator(".updates-feed").evaluate("element => getComputedStyle(element).backgroundColor") == light_background
        expect(a.get_by_role("heading", name="Обновления", exact=True)).to_be_visible()
        note("Четыре размера окна, отсутствие переполнения; системная тёмная настройка не меняет светлую тему VETA")

        b.get_by_role("button", name="Выйти", exact=True).click()
        expect(b.get_by_role("button", name="Войти", exact=True)).to_be_visible()
        after_logout = []
        b.on("request", lambda r: after_logout.append(r.url) if "/admin/updates" in r.url else None)
        after_navigation = []
        a.on("request", lambda r: after_navigation.append(r.url) if "/admin/updates" in r.url else None)
        a.get_by_role("button", name="Камеры", exact=True).click()
        expect(a.get_by_role("heading", name="Камеры", exact=True)).to_be_visible()
        a.wait_for_timeout(15_500)
        assert not after_logout and not after_navigation
        note("Опрос прекращается при уходе из раздела и после выхода")
        (SCREENSHOTS.parent / "ui_observations.json").write_text(json.dumps({
            "chromium": browser.version, "camera_poll_seconds": round(wait_b, 2),
            "registry_poll_seconds": round(wait_a, 2), "viewport_sizes": [[1920,1080],[1440,900],[1280,720],[390,844]],
        }, ensure_ascii=False))
        browser.close()


if __name__ == "__main__":
    run()
