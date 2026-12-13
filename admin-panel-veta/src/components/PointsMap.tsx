/**
 * Карта точек на Яндекс.Картах.
 *
 * Вынесена из CamerasPage (бывший YandexCamerasMap) без изменения логики,
 * чтобы одну и ту же карту использовали страница «Камеры» и пользовательская
 * страница «Парковки».
 */
import { useEffect, useRef } from 'react';
import { fitYandexMap, yandexPoint, type YandexPoint } from '@/maps/yandex';
import { useYandexMap } from '@/maps/useYandexMap';

export type MapPoint = {
  id: number;
  title: string;
  latitude: number | null;
  longitude: number | null;
  /** Точка без мониторинга выделяется цветом. */
  inactive?: boolean;
  /** Дополнительная отметка (например, избранное). */
  highlighted?: boolean;
};

export const MAP_POINT_COLORS = {
  default: '#2f7d55',
  inactive: '#c0524a',
  selected: '#0f1a14',
  hover: '#6fb48c',
  highlighted: '#2f7d55'
};

const DEFAULT_CENTER = yandexPoint(59.9386, 30.3141);

export function hasMapCoordinates(latitude?: number | null, longitude?: number | null): latitude is number {
  return typeof latitude === 'number'
    && Number.isFinite(latitude)
    && typeof longitude === 'number'
    && Number.isFinite(longitude);
}

function pointOf(item?: MapPoint): YandexPoint | null {
  if (!item || !hasMapCoordinates(item.latitude, item.longitude)) return null;
  return yandexPoint(item.latitude, item.longitude as number);
}

export function escapeMapHtml(value: string) {
  return value
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#039;');
}

/** Pixel-only separation keeps the camera/parking coordinates exact. */
export function parkingMarkerOptions(favorite: boolean, color: string, index = 0, count = 1) {
  if (!favorite && count === 1) return { preset: 'islands#circleDotIcon', iconColor: color };
  const columns = Math.min(5, count);
  const rows = Math.ceil(count / columns);
  const offsetX = count > 1 ? ((index % columns) - (columns - 1) / 2) * 38 : 0;
  const offsetY = count > 1 ? (Math.floor(index / columns) - (rows - 1) / 2) * 38 : 0;
  const body = favorite
    ? `<text x="16" y="23" text-anchor="middle" font-family="Arial, sans-serif" font-size="25" fill="${color}">★</text>`
    : `<circle cx="16" cy="16" r="8" fill="${color}"/><circle cx="16" cy="16" r="3" fill="white"/>`;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"><circle cx="16" cy="16" r="15" fill="white" stroke="${color}"/>${body}</svg>`;
  return {
    iconLayout: 'default#image',
    iconImageHref: `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`,
    iconImageSize: [32, 32],
    iconImageOffset: [-16 + offsetX, -16 + offsetY]
  };
}

export default function PointsMap({
  points,
  selectedId,
  hoverId,
  onSelect,
  onHover,
  renderBalloon,
  balloonActionAttribute,
  onBalloonAction,
  selectedZoom = 17,
  className
}: {
  points: MapPoint[];
  selectedId?: number;
  hoverId?: number;
  onSelect: (id: number) => void;
  onHover?: (id?: number) => void;
  /** HTML балуна. Если не задан — балун не показывается, только hint. */
  renderBalloon?: (point: MapPoint) => string;
  /** data-атрибут кнопки внутри балуна, например `data-yandex-camera-labeler`. */
  balloonActionAttribute?: string;
  onBalloonAction?: (id: number) => void;
  selectedZoom?: number;
  className?: string;
}) {
  const mapRef = useRef<HTMLDivElement | null>(null);
  const selectedPoint = points.find(point => point.id === selectedId);
  const firstPoint = points.find(point => hasMapCoordinates(point.latitude, point.longitude));
  const center = pointOf(selectedPoint) ?? pointOf(firstPoint) ?? DEFAULT_CENTER;
  const { ymaps, map, loading, error } = useYandexMap(mapRef, {
    center,
    zoom: selectedPoint ? selectedZoom : 14,
    syncView: false
  });

  useEffect(() => {
    if (!map || !mapRef.current) return;

    const fitMapToContainer = () => {
      map.container.fitToViewport();
    };
    const observer = new ResizeObserver(fitMapToContainer);
    observer.observe(mapRef.current);
    fitMapToContainer();

    return () => observer.disconnect();
  }, [map]);

  useEffect(() => {
    if (!map) return;
    map.container.fitToViewport();
    const selected = pointOf(selectedPoint);
    if (selected) {
      map.setCenter(selected, selectedZoom);
      return;
    }

    const all = points
      .map(pointOf)
      .filter((point): point is YandexPoint => Boolean(point));
    if (all.length) {
      fitYandexMap(map, all, 14);
      return;
    }
    map.setCenter(DEFAULT_CENTER, 14);
  }, [map, points, selectedPoint?.id]);

  useEffect(() => {
    if (!ymaps || !map) return;

    const collection = new ymaps.GeoObjectCollection();
    const groups = new Map<string, MapPoint[]>();
    points.filter(point => hasMapCoordinates(point.latitude, point.longitude)).forEach(point => {
      const key = `${point.latitude}:${point.longitude}`;
      groups.set(key, [...(groups.get(key) ?? []), point]);
    });
    groups.forEach(group => group.sort((a, b) => a.id - b.id));
    points
      .filter(point => hasMapCoordinates(point.latitude, point.longitude))
      .forEach(point => {
        const isSelected = point.id === selectedId;
        const isHover = point.id === hoverId;
        const color = point.inactive
          ? MAP_POINT_COLORS.inactive
          : isSelected
            ? MAP_POINT_COLORS.selected
            : isHover
              ? MAP_POINT_COLORS.hover
              : point.highlighted
                ? MAP_POINT_COLORS.highlighted
                : MAP_POINT_COLORS.default;
        const properties: Record<string, string> = { hintContent: point.title };
        if (renderBalloon) {
          properties.balloonContent = renderBalloon(point);
        }
        const siblings = groups.get(`${point.latitude}:${point.longitude}`)!;
        const markerOptions = parkingMarkerOptions(point.highlighted === true, color, siblings.findIndex(item => item.id === point.id), siblings.length);
        const placemark = new ymaps.Placemark(
          yandexPoint(point.latitude as number, point.longitude as number),
          properties,
          {
            ...markerOptions,
            hasBalloon: Boolean(renderBalloon)
          }
        );

        placemark.events.add('click', () => onSelect(point.id));
        if (onHover) {
          placemark.events.add('mouseenter', () => onHover(point.id));
          placemark.events.add('mouseleave', () => onHover(undefined));
        }
        collection.add(placemark);
      });

    map.geoObjects.add(collection);
    return () => {
      map.geoObjects.remove(collection);
    };
  }, [ymaps, map, points, selectedId, hoverId, onSelect, onHover, renderBalloon]);

  useEffect(() => {
    if (!balloonActionAttribute || !onBalloonAction) return;
    const datasetKey = balloonActionAttribute
      .replace(/^data-/, '')
      .replace(/-([a-z])/g, (_, letter: string) => letter.toUpperCase());

    function onDocumentClick(event: MouseEvent) {
      const target = event.target instanceof Element
        ? event.target.closest(`[${balloonActionAttribute}]`)
        : null;
      if (!target) return;
      const id = Number((target as HTMLElement).dataset[datasetKey]);
      if (Number.isFinite(id) && points.some(point => point.id === id)) {
        onBalloonAction!(id);
      }
    }

    document.addEventListener('click', onDocumentClick);
    return () => document.removeEventListener('click', onDocumentClick);
  }, [points, balloonActionAttribute, onBalloonAction]);

  return (
    <div className={`yandex-map-host ${className ?? ''}`} ref={mapRef}>
      {loading && <div className="map-status-overlay">Загрузка Яндекс.Карт...</div>}
      {error && <div className="map-status-overlay error">{error}</div>}
    </div>
  );
}
