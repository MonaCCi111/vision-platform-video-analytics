import {
  formatParkingLocation,
  formatParkingPrice,
  type Parking
} from '@/api/parkings';

/**
 * Таблица парковок. Используется на «Обзоре» (компактно) и на странице «Парковки».
 */
export default function ParkingsTable({
  parkings,
  selectedId,
  onSelect,
  emptyText = 'Парковки не найдены',
  compact = false
}: {
  parkings: Parking[];
  selectedId?: number;
  onSelect?: (parking: Parking) => void;
  emptyText?: string;
  compact?: boolean;
}) {
  return (
    <div className={`table-scroll parkings-table ${compact ? 'compact' : ''}`}>
      <div className="table-header parkings-grid">
        <span>ID</span>
        <span>Парковка</span>
        <span>Камера</span>
        <span>Статус</span>
        <span className="num">Мест</span>
        <span className="num">Свободно</span>
        <span>Цена</span>
        <span>Локация</span>
      </div>
      <div className="table-list">
        {parkings.map(parking => {
          const isSelected = parking.id === selectedId;
          return (
            <div
              key={parking.id}
              role={onSelect ? 'button' : undefined}
              tabIndex={onSelect ? 0 : undefined}
              className={`table-row parkings-grid ${onSelect ? 'clickable' : ''} ${isSelected ? 'active' : ''}`}
              onClick={() => onSelect?.(parking)}
              onKeyDown={e => {
                if (onSelect && (e.key === 'Enter' || e.key === ' ')) {
                  e.preventDefault();
                  onSelect(parking);
                }
              }}
            >
              <span className="muted">{parking.id}</span>
              <span className="cell-strong">{parking.title}</span>
              <span>#{parking.camera_id}</span>
              <span>
                <span className={`status-pill ${parking.is_operational ? 'active' : 'paused'}`}>
                  {parking.is_operational ? 'Работает' : 'Не работает'}
                </span>
              </span>
              <span className="num">{parking.total_spaces}</span>
              <span className={`num ${parking.free_spaces ? 'text-ok' : ''}`}>{parking.free_spaces ?? '—'}</span>
              <span>{formatParkingPrice(parking.price)}</span>
              <span className="muted cell-ellipsis" title={formatParkingLocation(parking)}>
                {formatParkingLocation(parking)}
              </span>
            </div>
          );
        })}
        {!parkings.length && <div className="empty-state">{emptyText}</div>}
      </div>
    </div>
  );
}
