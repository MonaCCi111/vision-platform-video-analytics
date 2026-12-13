import { useEffect, useRef, useState } from 'react';
import { useYandexMap } from '@/maps/useYandexMap';
import { type YandexPoint } from '@/maps/yandex';

const MOSCOW: YandexPoint = [55.7558, 37.6176];

type Props = {
  initialPoint: YandexPoint | null;
  canManage: boolean;
  onSave: (point: YandexPoint) => Promise<YandexPoint>;
};

export default function RegistryCardMap({ initialPoint, canManage, onSave }: Props) {
  const mapRef = useRef<HTMLDivElement>(null);
  const confirmRef = useRef<HTMLButtonElement>(null);
  const [point, setPoint] = useState(initialPoint);
  const [candidate, setCandidate] = useState<YandexPoint | null>(null);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState('');
  const { map, ymaps, loading, error } = useYandexMap(mapRef, {
    center: initialPoint ?? MOSCOW,
    zoom: initialPoint ? 16 : 10,
    syncView: false,
  });

  useEffect(() => {
    if (!map || !ymaps || !point) return;
    const marker = new ymaps.Placemark(point, { hintContent: 'Положение камеры' });
    map.geoObjects.add(marker);
    return () => { map.geoObjects.remove(marker); };
  }, [map, ymaps, point]);

  useEffect(() => {
    if (!map || !mapRef.current) return;
    const fit = () => map.container.fitToViewport();
    const observer = new ResizeObserver(fit);
    observer.observe(mapRef.current);
    fit();
    return () => observer.disconnect();
  }, [map]);

  useEffect(() => {
    if (!map || !canManage || saving) return;
    const choose = (event: { get: (key: 'coords') => unknown }) => {
      const coordinates = event.get('coords');
      if (!Array.isArray(coordinates) || coordinates.length !== 2 || !coordinates.every(Number.isFinite)) return;
      setCandidate([coordinates[0], coordinates[1]]);
      setMessage('');
    };
    map.events.add('contextmenu', choose);
    return () => { map.events.remove('contextmenu', choose); };
  }, [map, canManage, saving]);

  useEffect(() => {
    if (candidate) confirmRef.current?.focus({ preventScroll: true });
  }, [candidate]);

  async function save() {
    if (!candidate || saving || !canManage) return;
    setSaving(true);
    setMessage('');
    try {
      setPoint(await onSave(candidate));
      setCandidate(null);
      setMessage('Координаты сохранены.');
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Не удалось сохранить координаты.');
    } finally {
      setSaving(false);
    }
  }

  const hint = canManage
    ? 'Нажмите правой кнопкой, чтобы указать точку.'
    : 'Координаты не указаны.';

  return <>
    <div className="registry-card-map-canvas" ref={mapRef} aria-label="Карта камеры"
      onContextMenu={event => { if (canManage) event.preventDefault(); }} />
    {candidate && canManage ? (
      <div className="registry-card-map-controls">
        <button type="button" ref={confirmRef} disabled={saving} onClick={save}>
          {saving ? 'Сохраняем…' : 'Указать эту точку'}
        </button>
        <button type="button" disabled={saving} onClick={() => { setCandidate(null); setMessage(''); }}>
          Отмена
        </button>
        {message && <div role="status">{message}</div>}
      </div>
    ) : (loading || error || message || !point || canManage) && (
      <div className="registry-card-map-controls" role="status">
        {loading ? 'Загрузка карты…' : error || message || hint}
      </div>
    )}
  </>;
}
