import { useEffect, useMemo, useState } from 'react';
import { Button, Field, Input, Select } from '@/components/UiKit';
import ParkingsTable from '@/components/ParkingsTable';
import { useSessionStore } from '@/auth/sessionStore';
import { useStore } from '@/store/useStore';
import { navigate } from '@/router/routes';
import {
  formatParkingLocation,
  formatParkingPrice,
  formatParkingType,
  isPaidParking,
  parkingsApi,
  zoneFreeCount,
  type Parking
} from '@/api/parkings';

type ParkingFilters = {
  q: string;
  status: 'all' | 'open' | 'closed';
  payMode: 'all' | 'paid' | 'free';
};

const EMPTY_FILTERS: ParkingFilters = { q: '', status: 'all', payMode: 'all' };

function matchesFilters(parking: Parking, filters: ParkingFilters) {
  const q = filters.q.trim().toLowerCase();
  if (q && !`${parking.title} ${parking.id}`.toLowerCase().includes(q)) return false;
  if (filters.status === 'open' && !parking.is_operational) return false;
  if (filters.status === 'closed' && parking.is_operational) return false;
  if (filters.payMode === 'paid' && !isPaidParking(parking)) return false;
  if (filters.payMode === 'free' && isPaidParking(parking)) return false;
  return true;
}

export default function ParkingsAdminPage() {
  const readOnly = useSessionStore(state => state.user?.global_role === 'reviewer');
  const currentPartnerId = useSessionStore(state => state.currentPartnerId);
  const setCamera = useStore(state => state.setCamera);
  const selectZone = useStore(state => state.selectZone);
  const [parkings, setParkings] = useState<Parking[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | undefined>();
  const [selectedId, setSelectedId] = useState<number | undefined>();
  const [filters, setFilters] = useState<ParkingFilters>(EMPTY_FILTERS);
  const [showAddInfo, setShowAddInfo] = useState(false);

  async function load() {
    setLoading(true);
    setError(undefined);
    try {
      const result = await parkingsApi.list({ partner_id: currentPartnerId });
      setParkings(result.items);
      if (result.errors.length) {
        setError(`Не удалось обновить: ${result.errors.join(', ')}. Остальные данные загружены.`);
      }
    } catch (err: any) {
      setError(String(err?.message || err));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
    const timer = window.setInterval(load, 30_000);
    return () => window.clearInterval(timer);
  }, [currentPartnerId]);

  const visible = useMemo(
    () => parkings.filter(parking => matchesFilters(parking, filters)),
    [parkings, filters]
  );

  useEffect(() => {
    setSelectedId(current =>
      current !== undefined && visible.some(parking => parking.id === current)
        ? current
        : visible[0]?.id
    );
  }, [visible]);

  const selected = visible.find(parking => parking.id === selectedId);

  const metrics = useMemo(() => {
    const open = parkings.filter(parking => parking.is_operational).length;
    const paid = parkings.filter(isPaidParking).length;
    const cameras = new Set(parkings.map(parking => parking.camera_id)).size;
    const spaces = parkings.reduce((sum, parking) => sum + parking.total_spaces, 0);
    const hasFree = parkings.some(parking => parking.free_spaces !== undefined);
    const free = parkings.reduce((sum, parking) => sum + (parking.free_spaces ?? 0), 0);
    return { open, paid, cameras, spaces, free: hasFree ? free : undefined };
  }, [parkings]);

  function openCamera(parking: Parking) {
    setCamera(String(parking.camera_id));
    navigate('cameras');
  }

  function openZones(parking: Parking) {
    const firstZone = parking.zones[0];
    if (firstZone) selectZone(firstZone.id);
    navigate('zones');
  }

  return (
    <section className="page-stack">
      <div className="page-heading">
        <div>
          <h1>Парковки</h1>
          <p>
            Сводка по парковкам: статус, места, тарифы и привязка к камерам
            {currentPartnerId !== undefined ? ` · партнёр #${currentPartnerId}` : ''}
          </p>
        </div>
        <div className="page-actions">
          <Button variant="ghost" onClick={load} disabled={loading}>
            {loading ? 'Загрузка...' : 'Обновить'}
          </Button>
          {!readOnly && <Button onClick={() => setShowAddInfo(value => !value)}>+ Добавить парковку</Button>}
        </div>
      </div>

      <div className="metric-grid metric-grid-6">
        <div className="metric-card">
          <div className="metric-label">Всего парковок</div>
          <div className="metric-value">{parkings.length}</div>
        </div>
        <div className="metric-card">
          <div className="metric-label">Работают</div>
          <div className="metric-value">{metrics.open}</div>
        </div>
        <div className="metric-card">
          <div className="metric-label">Камер</div>
          <div className="metric-value">{metrics.cameras}</div>
        </div>
        <div className="metric-card">
          <div className="metric-label">Платных</div>
          <div className="metric-value">{metrics.paid}</div>
        </div>
        <div className="metric-card">
          <div className="metric-label">Всего мест</div>
          <div className="metric-value">{metrics.spaces}</div>
        </div>
        <div className="metric-card">
          <div className="metric-label">Свободно</div>
          <div className="metric-value text-ok">{metrics.free ?? '—'}</div>
        </div>
      </div>

      {showAddInfo && (
        <div className="section-panel add-parking-panel">
          <div>
            <h2>Добавление парковки</h2>
            <p className="small">
              Каждая размеченная зона становится отдельной парковкой. Выберите камеру и нажмите «Разметить».
              Название, вместимость и тариф задаются в свойствах зоны, адрес — в настройках камеры.
            </p>
          </div>
          <div className="action-row">
            <Button onClick={() => { window.location.hash = '#/cameras?new=1'; }}>
              Создать камеру для парковки
            </Button>
            <Button variant="ghost" onClick={() => setShowAddInfo(false)}>Закрыть</Button>
          </div>
        </div>
      )}

      <form className="filter-bar" onSubmit={event => event.preventDefault()}>
        <Field label="Поиск">
          <Input
            value={filters.q}
            onChange={e => setFilters(prev => ({ ...prev, q: e.target.value }))}
            placeholder="Название или ID"
          />
        </Field>
        <Field label="Статус">
          <Select
            value={filters.status}
            onChange={e => setFilters(prev => ({ ...prev, status: e.target.value as ParkingFilters['status'] }))}
          >
            <option value="all">Все</option>
            <option value="open">Работающие</option>
            <option value="closed">Не работающие</option>
          </Select>
        </Field>
        <Field label="Платность">
          <Select
            value={filters.payMode}
            onChange={e => setFilters(prev => ({ ...prev, payMode: e.target.value as ParkingFilters['payMode'] }))}
          >
            <option value="all">Все</option>
            <option value="paid">Платные</option>
            <option value="free">Бесплатные</option>
          </Select>
        </Field>
        <Button type="button" variant="ghost" onClick={() => setFilters(EMPTY_FILTERS)}>
          Сбросить
        </Button>
      </form>

      {error && <div className="notice warning">{error}</div>}

      <div className="zones-admin-grid parkings-admin-grid">
        <div className="section-panel">
          <ParkingsTable
            parkings={visible}
            selectedId={selectedId}
            onSelect={parking => setSelectedId(parking.id)}
            emptyText={loading
              ? 'Загрузка...'
              : parkings.length ? 'Под выбранные фильтры парковки не подошли' : 'Парковки не найдены'}
          />
        </div>

        <div className="section-panel zone-detail-panel">
          {selected ? (
            <>
              <div className="detail-heading">
                <div>
                  <h2>{selected.title}</h2>
                  <div className="small">Парковка #{selected.id} · камера #{selected.camera_id}</div>
                </div>
                <span className={`status-pill ${selected.is_operational ? 'active' : 'paused'}`}>
                  {selected.is_operational ? 'Работает' : 'Не работает'}
                </span>
              </div>

              <div className="details-grid detail-grid-2">
                <div className="detail-card">
                  <div className="metric-label">Всего мест</div>
                  <div className="detail-value">{selected.total_spaces}</div>
                </div>
                <div className="detail-card">
                  <div className="metric-label">Свободно</div>
                  <div className="detail-value text-ok">{selected.free_spaces ?? '—'}</div>
                </div>
                <div className="detail-card">
                  <div className="metric-label">Цена</div>
                  <div className="detail-value">{formatParkingPrice(selected.price)}</div>
                </div>
                <div className="detail-card">
                  <div className="metric-label">Тип</div>
                  <div className="detail-value">{formatParkingType(selected.type)}</div>
                </div>
              </div>

              <div className="detail-card">
                <div className="metric-label">Локация</div>
                <div className="detail-value detail-value-text">{formatParkingLocation(selected)}</div>
                {!selected.address && (
                  <div className="small">Укажите адрес в настройках связанной камеры.</div>
                )}
              </div>

              <div className="detail-section">
                <h3>Зоны парковки</h3>
                {selected.zones.length ? (
                  <div className="chip-list">
                    {selected.zones.map(zone => (
                      <button
                        type="button"
                        key={String(zone.id)}
                        className={`zone-chip ${zone.is_active === false ? 'inactive' : ''}`}
                        onClick={() => {
                          selectZone(zone.id);
                          navigate('zones');
                        }}
                      >
                        <strong>#{String(zone.id)}</strong>
                        <span>{zone.zone_type}</span>
                        <span>{zoneFreeCount(zone) ?? '—'} / {zone.capacity} мест</span>
                      </button>
                    ))}
                  </div>
                ) : (
                  <div className="small">У камеры этой парковки ещё нет зон.</div>
                )}
              </div>

              <div className="action-row">
                <Button onClick={() => openCamera(selected)}>Открыть камеру</Button>
                <Button variant="ghost" onClick={() => openZones(selected)} disabled={!selected.zones.length}>
                  К зонам
                </Button>
              </div>
            </>
          ) : (
            <div className="empty-state">Выберите парковку из списка, чтобы увидеть детали.</div>
          )}
        </div>
      </div>
    </section>
  );
}
