/**
 * «Трафик» — заготовка будущего раздела.
 *
 * Данных о потоках автомобилей и пешеходов в API пока нет, поэтому страница
 * показывает макет: нулевые карточки, пустые графики и таблицу направлений.
 * Когда появится API, достаточно заполнить `TrafficSnapshot` реальными данными.
 */
type TrafficSnapshot = {
  cars: number | null;
  pedestrians: number | null;
  carsPerHour: number | null;
  pedestriansPerHour: number | null;
  directions: Array<{ id: string; label: string; cars: number | null; pedestrians: number | null }>;
  /** 24 значения по часам, null — нет данных. */
  hourly: Array<number | null>;
};

const PLACEHOLDER: TrafficSnapshot = {
  cars: null,
  pedestrians: null,
  carsPerHour: null,
  pedestriansPerHour: null,
  directions: [
    { id: 'n', label: 'Север → Юг', cars: null, pedestrians: null },
    { id: 's', label: 'Юг → Север', cars: null, pedestrians: null },
    { id: 'w', label: 'Запад → Восток', cars: null, pedestrians: null },
    { id: 'e', label: 'Восток → Запад', cars: null, pedestrians: null }
  ],
  hourly: Array.from({ length: 24 }, () => null)
};

// Форма линии-заглушки для пустого графика (не данные, только силуэт).
const SKELETON_CARS = [12, 10, 8, 8, 10, 18, 34, 52, 60, 48, 40, 42, 46, 44, 42, 48, 58, 64, 56, 42, 32, 24, 18, 14];
const SKELETON_PEOPLE = [6, 4, 3, 3, 4, 8, 16, 30, 38, 34, 30, 36, 44, 40, 36, 38, 44, 50, 46, 36, 26, 18, 12, 8];

function linePath(values: number[], width: number, height: number) {
  const max = 70;
  const step = width / (values.length - 1);
  return values
    .map((value, index) => `${index === 0 ? 'M' : 'L'}${(index * step).toFixed(1)},${(height - (value / max) * height).toFixed(1)}`)
    .join(' ');
}

function formatValue(value: number | null, unit?: string) {
  if (value === null) return '0';
  return unit ? `${value} ${unit}` : String(value);
}

export default function TrafficPage() {
  const data = PLACEHOLDER;

  return (
    <section className="page-stack traffic-page">
      <div className="page-heading">
        <div>
          <h1>Трафик</h1>
          <p>Потоки автомобилей и пешеходов возле парковок</p>
        </div>
        <div className="segmented" role="group" aria-label="Период">
          <button type="button" className="active" disabled>Сегодня</button>
          <button type="button" disabled>Неделя</button>
          <button type="button" disabled>Месяц</button>
        </div>
      </div>

      <div className="notice info dev-notice">
        <strong>Модуль в разработке.</strong> Данные о трафике пока недоступны — ниже показан макет будущего раздела.
      </div>

      <div className="metric-grid">
        <div className="metric-card placeholder">
          <div className="metric-label">Автомобилей</div>
          <div className="metric-value">{formatValue(data.cars)}</div>
          <div className="metric-hint">за выбранный период</div>
        </div>
        <div className="metric-card placeholder">
          <div className="metric-label">Пешеходов</div>
          <div className="metric-value">{formatValue(data.pedestrians)}</div>
          <div className="metric-hint">за выбранный период</div>
        </div>
        <div className="metric-card placeholder">
          <div className="metric-label">Интенсивность авто</div>
          <div className="metric-value">{formatValue(data.carsPerHour)}</div>
          <div className="metric-hint">автомобилей в час</div>
        </div>
        <div className="metric-card placeholder">
          <div className="metric-label">Интенсивность пешеходов</div>
          <div className="metric-value">{formatValue(data.pedestriansPerHour)}</div>
          <div className="metric-hint">человек в час</div>
        </div>
      </div>

      <div className="traffic-grid">
        <div className="section-panel">
          <div className="panel-heading">
            <h2>Изменение показателей во времени</h2>
            <div className="map-legend">
              <span><i className="legend-line cars" />автомобили</span>
              <span><i className="legend-line people" />пешеходы</span>
            </div>
          </div>
          <div className="chart-placeholder">
            <svg viewBox="0 0 480 160" preserveAspectRatio="none" aria-hidden="true">
              {[0, 40, 80, 120, 160].map(y => (
                <line key={y} x1="0" x2="480" y1={y} y2={y} className="chart-grid-line" />
              ))}
              <path d={linePath(SKELETON_CARS, 480, 150)} className="chart-skeleton cars" />
              <path d={linePath(SKELETON_PEOPLE, 480, 150)} className="chart-skeleton people" />
            </svg>
            <div className="traffic-chart-axis">
              {['00', '04', '08', '12', '16', '20', '24'].map(hour => <span key={hour}>{hour}:00</span>)}
            </div>
            <div className="chart-empty-label">Нет данных</div>
          </div>
        </div>

        <div className="section-panel">
          <div className="panel-heading">
            <h2>Направления движения</h2>
          </div>
          <div className="table-scroll">
            <div className="table-header traffic-directions">
              <span>Направление</span>
              <span className="num">Авто</span>
              <span className="num">Пешеходы</span>
            </div>
            <div className="table-list">
              {data.directions.map(direction => (
                <div key={direction.id} className="table-row traffic-directions">
                  <span>{direction.label}</span>
                  <span className="num muted">{direction.cars ?? '—'}</span>
                  <span className="num muted">{direction.pedestrians ?? '—'}</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>

      <div className="section-panel">
        <div className="panel-heading">
          <h2>Пиковые часы</h2>
          <span className="small">Загруженность по часам суток</span>
        </div>
        <div className="peak-hours">
          {data.hourly.map((value, hour) => (
            <div key={hour} className="peak-hour" title={`${hour}:00 — ${value ?? 'нет данных'}`}>
              <span className="peak-cell" />
              {hour % 3 === 0 && <span className="peak-label">{hour}</span>}
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}
