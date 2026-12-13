import { useCallback, useEffect, useMemo, useState } from 'react';
import { Button, Input } from '@/components/UiKit';
import PointsMap, { type MapPoint } from '@/components/PointsMap';
import FavoriteStar from '@/components/FavoriteStar';
import { useSessionStore } from '@/auth/sessionStore';
import { useFavoriteParkings } from '@/parkings/favorites';
import {
  formatParkingLocation,
  formatParkingPrice,
  formatParkingType,
  parkingsApi,
  type Parking
} from '@/api/parkings';

function freeLabel(parking: Parking) {
  if (parking.free_spaces === undefined) return 'нет данных';
  return `${parking.free_spaces} из ${parking.total_spaces}`;
}

export default function ParkingsUserPage() {
  const userId = useSessionStore(state => state.user?.user_id);
  const currentPartnerId = useSessionStore(state => state.currentPartnerId);
  const favoriteIds = useFavoriteParkings(state => state.ids);
  const loadFavorites = useFavoriteParkings(state => state.load);
  const migrateFavorites = useFavoriteParkings(state => state.migrateLegacy);
  const toggleFavorite = useFavoriteParkings(state => state.toggle);
  const [parkings, setParkings] = useState<Parking[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | undefined>();
  const [selectedId, setSelectedId] = useState<number | undefined>();
  const [hoverId, setHoverId] = useState<number | undefined>();
  const [query, setQuery] = useState('');
  const [onlyOpen, setOnlyOpen] = useState(false);

  useEffect(() => {
    loadFavorites(String(userId ?? 'anonymous'));
  }, [userId, loadFavorites]);

  async function load() {
    setLoading(true);
    setError(undefined);
    try {
      const result = await parkingsApi.list({ partner_id: currentPartnerId });
      setParkings(result.items);
      if (result.errors.length) {
        setError('Не удалось загрузить часть данных о парковках. Попробуйте обновить страницу.');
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

  useEffect(() => {
    migrateFavorites(parkings, String(userId ?? "anonymous"));
  }, [parkings, userId, migrateFavorites]);

  const favoriteSet = useMemo(() => new Set(favoriteIds), [favoriteIds]);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return parkings.filter(parking => {
      if (onlyOpen && !parking.is_operational) return false;
      if (q && !parking.title.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [parkings, query, onlyOpen]);

  const favorites = useMemo(
    () => parkings.filter(parking => favoriteSet.has(parking.id)),
    [parkings, favoriteSet]
  );

  const selected = parkings.find(parking => parking.id === selectedId);

  const mapPoints = useMemo<MapPoint[]>(
    () => visible.map(parking => ({
      id: parking.id,
      title: `${parking.title} · свободно ${freeLabel(parking)}`,
      latitude: parking.latitude,
      longitude: parking.longitude,
      inactive: !parking.is_operational,
      highlighted: favoriteSet.has(parking.id)
    })),
    [visible, favoriteSet]
  );

  const totals = useMemo(() => ({
    open: parkings.filter(parking => parking.is_operational).length
  }), [parkings]);

  const select = useCallback((id: number) => setSelectedId(id), []);

  return (
    <section className="page-stack">
      <div className="page-heading">
        <div>
          <h1>Парковки</h1>
          <p>Выберите парковку на карте, чтобы увидеть свободные места, цену и адрес</p>
        </div>
        <div className="page-actions">
          <Button variant="ghost" onClick={load} disabled={loading}>
            {loading ? 'Загрузка...' : 'Обновить'}
          </Button>
        </div>
      </div>

      <div className="metric-grid user-parking-metrics">
        <div className="metric-card">
          <div className="metric-label">Парковок</div>
          <div className="metric-value">{parkings.length}</div>
        </div>
        <div className="metric-card">
          <div className="metric-label">Работают</div>
          <div className="metric-value">{totals.open}</div>
        </div>
        <div className="metric-card">
          <div className="metric-label">В избранном</div>
          <div className="metric-value">{favorites.length}</div>
        </div>
      </div>

      {error && <div className="notice warning">{error}</div>}

      <div className="user-parkings-layout">
        <div className="section-panel user-map-panel">
          <div className="panel-heading">
            <h2>Карта парковок</h2>
            <div className="map-legend">
              <span><i className="legend-dot open" />работает</span>
              <span><i className="legend-dot closed" />не работает</span>
              <span><i className="legend-dot selected" />выбрана</span>
              <span className="favorite-map-legend">★ избранная</span>
            </div>
          </div>
          <PointsMap
            className="map-fill"
            points={mapPoints}
            selectedId={selectedId}
            hoverId={hoverId}
            onSelect={select}
            onHover={setHoverId}
            selectedZoom={16}
          />
        </div>

        <div className="user-side-column">
          <div className="section-panel parking-card">
            {selected ? (
              <>
                <div className="detail-heading">
                  <div>
                    <div className="eyebrow">Выбранная парковка</div>
                    <h2>{selected.title}</h2>
                    <div className="small">{formatParkingType(selected.type)}</div>
                  </div>
                  <FavoriteStar
                    active={favoriteSet.has(selected.id)}
                    onToggle={() => toggleFavorite(selected.id)}
                    label={selected.title}
                  />
                </div>

                <div className="parking-availability">
                  <span className={`status-pill ${selected.is_operational ? 'active' : 'paused'}`}>
                    {selected.is_operational ? 'Работает' : 'Не работает'}
                  </span>
                  <div className="free-counter">
                    <strong className={selected.free_spaces ? 'text-ok' : 'text-danger'}>
                      {selected.free_spaces ?? '—'}
                    </strong>
                    <span>свободно из {selected.total_spaces}</span>
                  </div>
                </div>

                {selected.total_spaces > 0 && selected.free_spaces !== undefined && (
                  <div className="occupancy-bar" aria-hidden="true">
                    <span style={{ width: `${Math.min(100, (selected.free_spaces / selected.total_spaces) * 100)}%` }} />
                  </div>
                )}

                <dl className="info-list">
                  <div>
                    <dt>Цена</dt>
                    <dd>{formatParkingPrice(selected.price)}</dd>
                  </div>
                  <div>
                    <dt>Тип</dt>
                    <dd>{formatParkingType(selected.type)}</dd>
                  </div>
                  <div>
                    <dt>Адрес</dt>
                    <dd>{formatParkingLocation(selected)}</dd>
                  </div>
                </dl>
              </>
            ) : (
              <div className="empty-hint">
                <h2>Парковка не выбрана</h2>
                <p className="small">Нажмите на точку на карте или выберите парковку из списка ниже.</p>
              </div>
            )}
          </div>

          <div className="section-panel">
            <div className="panel-heading">
              <h2>Избранные парковки</h2>
              <span className="small">{favorites.length}</span>
            </div>
            {favorites.length ? (
              <div className="parking-list">
                {favorites.map(parking => (
                  <ParkingListItem
                    key={parking.id}
                    parking={parking}
                    active={parking.id === selectedId}
                    favorite
                    onSelect={() => setSelectedId(parking.id)}
                    onToggleFavorite={() => toggleFavorite(parking.id)}
                  />
                ))}
              </div>
            ) : (
              <div className="small">
                Пока пусто. Нажмите на звезду у парковки, чтобы добавить её в избранное.
              </div>
            )}
          </div>
        </div>
      </div>

      <div className="section-panel">
        <div className="panel-heading">
          <h2>Все парковки</h2>
          <div className="inline-filters">
            <Input
              value={query}
              onChange={e => setQuery(e.target.value)}
              placeholder="Поиск по названию"
              aria-label="Поиск по названию"
            />
            <label className="check-label">
              <input type="checkbox" checked={onlyOpen} onChange={e => setOnlyOpen(e.target.checked)} />
              <span>Только работающие</span>
            </label>
          </div>
        </div>
        <div className="parking-list parking-list-grid">
          {visible.map(parking => (
            <ParkingListItem
              key={parking.id}
              parking={parking}
              active={parking.id === selectedId}
              favorite={favoriteSet.has(parking.id)}
              onSelect={() => setSelectedId(parking.id)}
              onToggleFavorite={() => toggleFavorite(parking.id)}
            />
          ))}
          {!visible.length && (
            <div className="empty-state">{loading ? 'Загрузка...' : 'Парковки не найдены'}</div>
          )}
        </div>
      </div>
    </section>
  );
}

function ParkingListItem({
  parking,
  active,
  favorite,
  onSelect,
  onToggleFavorite
}: {
  parking: Parking;
  active: boolean;
  favorite: boolean;
  onSelect: () => void;
  onToggleFavorite: () => void;
}) {
  return (
    <div
      role="button"
      tabIndex={0}
      className={`parking-list-item ${active ? 'active' : ''}`}
      onClick={onSelect}
      onKeyDown={e => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          onSelect();
        }
      }}
    >
      <div className="parking-list-main">
        <strong>{parking.title}</strong>
        <span className="small">
          {formatParkingPrice(parking.price)} · {formatParkingType(parking.type)}
        </span>
      </div>
      <div className="parking-list-meta">
        <span className={`status-pill ${parking.is_operational ? 'active' : 'paused'}`}>
          {parking.is_operational ? `${parking.free_spaces ?? '—'} своб.` : 'Не работает'}
        </span>
        <FavoriteStar active={favorite} onToggle={onToggleFavorite} label={parking.title} />
      </div>
    </div>
  );
}
