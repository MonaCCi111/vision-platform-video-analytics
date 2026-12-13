(() => {
  'use strict';

  const config = window.VETA_CONFIG || {};
  const menuButton = document.querySelector('.mobile-menu-button');
  const mobileMenu = document.querySelector('.mobile-menu');

  if (menuButton && mobileMenu) {
    menuButton.addEventListener('click', () => {
      const open = mobileMenu.classList.toggle('open');
      menuButton.setAttribute('aria-expanded', String(open));
      document.body.classList.toggle('menu-open', open);
    });

    mobileMenu.querySelectorAll('a').forEach((link) => {
      link.addEventListener('click', () => {
        mobileMenu.classList.remove('open');
        menuButton.setAttribute('aria-expanded', 'false');
        document.body.classList.remove('menu-open');
      });
    });
  }

  const revealItems = document.querySelectorAll('.reveal');
  if ('IntersectionObserver' in window) {
    const observer = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.classList.add('revealed');
          observer.unobserve(entry.target);
        }
      });
    }, { threshold: 0.12 });
    revealItems.forEach((item) => observer.observe(item));
  } else {
    revealItems.forEach((item) => item.classList.add('revealed'));
  }

  const scenarioContent = {
    parking: {
      tag: 'Parking',
      title: 'Занятость парковки в реальном времени',
      lead: 'VETA превращает видеопоток с парковки в данные о загрузке конкретных зон.',
      task: 'Понять, сколько мест занято и свободно сейчас, где возникает перегрузка и как меняется загрузка в течение дня.',
      example: 'CV-модель выделяет автомобили, связывает детекции с размеченными зонами, а интерфейс показывает вместимость, занятость и свободные места.',
      result: 'Оператор получает актуальную картину парковки, а бизнес может использовать эти данные в дашбордах, навигации и внешних сервисах.',
      media: 'assets/product/parking-real.png'
    },
    traffic: {
      tag: 'Traffic',
      title: 'Измерение транспортного потока',
      lead: 'Камера становится источником статистики о движении, а не только архивом видео.',
      task: 'Оценивать интенсивность потока, находить пиковые интервалы и сравнивать нагрузку по времени.',
      example: 'На видеопотоке автомобили детектируются и считаются в заданной зоне или направлении движения.',
      result: 'Клиент получает измеримые данные для транспортной аналитики, планирования инфраструктуры, ритейла или рекламных задач.',
      media: 'assets/product/traffic-real.jpg'
    },
    people: {
      tag: 'People',
      title: 'Люди, потоки и ситуации, требующие внимания',
      lead: 'Один модуль помогает анализировать пешеходные потоки и выделять заданные ситуации в контролируемых зонах.',
      task: 'Оценивать загрузку пространства и быстрее замечать ситуации, которые оператору важно проверить.',
      example: 'VETA фиксирует людей, оценивает позу и отслеживает траектории движения; на этой основе можно анализировать пешеходные потоки и настраивать правила для заданных ситуаций.',
      result: 'Данные помогают управлять пространством и быстрее реагировать на потенциально важные ситуации.',
      media: 'assets/product/people-view.png'
    }
  };

  const modal = document.getElementById('scenario-modal');
  const modalTitle = document.getElementById('scenario-modal-title');
  const modalTag = document.getElementById('scenario-modal-tag');
  const modalLead = document.getElementById('scenario-modal-lead');
  const modalTask = document.getElementById('scenario-modal-task');
  const modalExample = document.getElementById('scenario-modal-example');
  const modalResult = document.getElementById('scenario-modal-result');
  const modalMedia = document.getElementById('scenario-modal-media');
  let lastScenarioTrigger = null;

  function openScenario(key, trigger) {
    if (!modal || !scenarioContent[key]) return;
    const item = scenarioContent[key];
    lastScenarioTrigger = trigger || null;
    modalTag.textContent = item.tag;
    modalTitle.textContent = item.title;
    modalLead.textContent = item.lead;
    modalTask.textContent = item.task;
    modalExample.textContent = item.example;
    modalResult.textContent = item.result;
    modalMedia.innerHTML = `<img src="${item.media}" alt="Работа платформы VETA" />`;
    modal.classList.add('open');
    modal.setAttribute('aria-hidden', 'false');
    document.body.classList.add('modal-open');
    modal.querySelector('.scenario-modal-close')?.focus();
  }

  function closeScenario() {
    if (!modal) return;
    modal.classList.remove('open');
    modal.setAttribute('aria-hidden', 'true');
    document.body.classList.remove('modal-open');
    lastScenarioTrigger?.focus();
  }

  document.querySelectorAll('.scenario-card').forEach((card) => {
    card.addEventListener('click', () => openScenario(card.dataset.scenario, card));
    card.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        openScenario(card.dataset.scenario, card);
      }
    });
  });

  if (modal) {
    modal.querySelectorAll('[data-modal-close]').forEach((item) => item.addEventListener('click', closeScenario));
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && modal.classList.contains('open')) closeScenario();
    });
  }

  const parkingObjects = Array.isArray(config.parkingObjects) ? config.parkingObjects : [];
  const demoTabs = document.querySelectorAll('.platform-demo-tab');
  const demoName = document.getElementById('platform-demo-name');
  const demoFree = document.getElementById('platform-demo-free');
  const demoCapacity = document.getElementById('platform-demo-capacity');
  const demoProgress = document.getElementById('platform-demo-progress');
  const demoPrice = document.getElementById('platform-demo-price');
  const demoAddress = document.getElementById('platform-demo-address');
  const demoRefresh = document.getElementById('platform-demo-refresh');
  let currentParkingId = parkingObjects[0]?.id || 'parking-1';

  function percentFree(free, capacity) {
    if (!capacity) return 0;
    return Math.max(0, Math.min(100, Math.round((Number(free) / Number(capacity)) * 100)));
  }

  function renderParking(object) {
    if (!object) return;
    demoName.textContent = object.label;
    demoFree.textContent = String(object.free);
    demoCapacity.textContent = String(object.capacity);
    demoPrice.textContent = object.price;
    demoAddress.textContent = object.address;
    demoProgress.style.width = `${percentFree(object.free, object.capacity)}%`;
    const marker = document.querySelector('.platform-map-marker');
    if (marker) {
      marker.style.left = `${Number(object.mapX) || 50}%`;
      marker.style.top = `${Number(object.mapY) || 50}%`;
    }
    demoTabs.forEach((tab) => {
      const active = tab.dataset.demoObject === object.id;
      tab.classList.toggle('active', active);
      tab.setAttribute('aria-selected', String(active));
    });
  }

  async function fetchParkingLive(object) {
    const apiBase = String(config.demoApiBase || '').replace(/\/$/, '');
    const zoneIds = Array.isArray(object.zoneIds) ? object.zoneIds.filter(Boolean) : [];
    if (!apiBase || !zoneIds.length) return object;

    // The main VETA parking interface uses the current zone state, so the
    // landing demo reads the same source to keep both screens synchronized.
    const rows = await Promise.all(zoneIds.map(async (zoneId) => {
      const response = await fetch(`${apiBase}/zones/${encodeURIComponent(zoneId)}`, {
        headers: { Accept: 'application/json' }
      });
      if (!response.ok) throw new Error(String(response.status));
      return response.json();
    }));

    const totals = rows.filter(Boolean).reduce((acc, row) => {
      const capacity = Number(row.capacity) || 0;
      const occupied = Number(row.occupied) || 0;
      acc.capacity += capacity;
      acc.free += row.free_count != null ? Number(row.free_count) : Math.max(0, capacity - occupied);
      return acc;
    }, { capacity: 0, free: 0 });

    if (!totals.capacity) return object;
    return { ...object, capacity: totals.capacity, free: totals.free };
  }

  async function loadParking(id) {
    const object = parkingObjects.find((item) => item.id === id) || parkingObjects[0];
    if (!object) return;
    currentParkingId = object.id;
    renderParking(object);
    try {
      const live = await fetchParkingLive(object);
      renderParking(live);
    } catch (_) {
      renderParking(object);
    }
  }

  demoTabs.forEach((tab) => {
    tab.addEventListener('click', () => loadParking(tab.dataset.demoObject));
  });

  demoRefresh?.addEventListener('click', async () => {
    demoRefresh.disabled = true;
    const original = demoRefresh.textContent;
    demoRefresh.textContent = 'Обновление…';
    await loadParking(currentParkingId);
    demoRefresh.textContent = original;
    demoRefresh.disabled = false;
  });

  if (parkingObjects.length) loadParking(parkingObjects[0].id);

  const pilotForm = document.getElementById('pilot-form');
  const contactValue = document.getElementById('contact-value');
  const contactTitle = document.getElementById('contact-value-title');
  const contactMethodLabels = document.querySelectorAll('.contact-method');

  const contactSettings = {
    telegram: { title: 'Telegram', placeholder: '@username или корпоративный аккаунт', type: 'text' },
    phone: { title: 'Телефон', placeholder: '+7 900 000-00-00', type: 'tel' },
    email: { title: 'Email', placeholder: 'name@company.ru', type: 'email' }
  };

  function syncContactMethod() {
    const selected = pilotForm?.querySelector('input[name="contact_method"]:checked');
    const method = selected?.value || 'telegram';
    const settings = contactSettings[method];
    contactMethodLabels.forEach((label) => label.classList.toggle('active', label.contains(selected)));
    if (contactValue && settings) {
      contactValue.type = settings.type;
      contactValue.placeholder = settings.placeholder;
      contactValue.value = '';
    }
    if (contactTitle && settings) contactTitle.textContent = settings.title;
  }

  pilotForm?.querySelectorAll('input[name="contact_method"]').forEach((input) => input.addEventListener('change', syncContactMethod));
  syncContactMethod();

  pilotForm?.addEventListener('submit', async (event) => {
    event.preventDefault();
    const status = pilotForm.querySelector('.form-success');
    status.classList.remove('visible', 'error');
    if (!pilotForm.reportValidity()) return;

    const formData = new FormData(pilotForm);
    const payload = {
      organization: String(formData.get('organization') || '').trim(),
      contact_method: String(formData.get('contact_method') || '').trim(),
      contact: String(formData.get('contact') || '').trim(),
      _subject: 'Новая заявка с лендинга VETA',
      _template: 'table'
    };

    const endpoint = String(config.formEndpoint || '').trim();
    const leadEmail = String(config.leadEmail || '').trim();
    const target = endpoint || (leadEmail ? `https://formsubmit.co/ajax/${encodeURIComponent(leadEmail)}` : '');

    if (!target) {
      status.textContent = 'Не удалось отправить заявку. Попробуйте ещё раз позже.';
      status.classList.add('visible', 'error');
      return;
    }

    const submit = pilotForm.querySelector('button[type="submit"]');
    submit.disabled = true;
    submit.textContent = 'Отправляем…';

    try {
      const response = await fetch(target, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify(payload)
      });
      if (!response.ok) throw new Error(String(response.status));
      status.textContent = 'Заявка отправлена. Мы свяжемся с вами по указанному контакту.';
      status.classList.add('visible');
      pilotForm.reset();
      syncContactMethod();
    } catch (_) {
      status.textContent = 'Не удалось отправить заявку. Попробуйте ещё раз позже.';
      status.classList.add('visible', 'error');
    } finally {
      submit.disabled = false;
      submit.textContent = 'Обсудить пилот';
    }
  });

  const year = document.getElementById('year');
  if (year) year.textContent = new Date().getFullYear();
})();
