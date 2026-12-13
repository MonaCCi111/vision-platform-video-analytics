/** One persisted zone is one parking. Camera data enriches it without aggregation. */
import type { Camera } from './cameras';
import { camerasApi } from './cameras';
import { zonesApi } from './zones';
import type { ParkingZone, ZoneLocationType } from '@/types';

export type ParkingPrice = {
  min: number;
  max: number;
};

export type Parking = {
  /** Совпадает с zone.id. */
  id: number;
  title: string;
  camera_id: number;
  camera?: Camera;
  zones: ParkingZone[];
  /** Technical monitoring status, not opening hours. */
  is_operational: boolean;
  total_spaces: number;
  /** undefined — по зонам ещё нет данных о занятости. */
  free_spaces?: number;
  price: ParkingPrice | null;
  type: NonNullable<ZoneLocationType> | null;
  /** Ручной адрес связанной камеры. */
  address: string | null;
  latitude: number | null;
  longitude: number | null;
  partner_id?: number | null;
  updated_at?: string;
};

export type ParkingListFilters = {
  partner_id?: number;
};

export type ParkingListResult = {
  items: Parking[];
  /** true, если список камер недоступен (например, 403) и парковки собраны только по зонам. */
  camerasUnavailable: boolean;
  /** Ошибки загрузки отдельных источников данных. */
  errors: string[];
};

export const PARKING_TYPE_LABELS: Record<NonNullable<ZoneLocationType>, string> = {
  street: 'Уличная',
  yard: 'Дворовая',
  open_lot: 'Открытая площадка',
  underground: 'Подземная',
  multilevel: 'Многоуровневая'
};

export function formatParkingType(type: Parking['type']) {
  return type ? PARKING_TYPE_LABELS[type] : 'Не указан';
}

export function formatParkingPrice(price: Parking['price']) {
  if (!price) return '—';
  if (price.max <= 0) return 'Бесплатно';
  if (price.min === price.max) return `${price.max} ₽/ч`;
  return `${price.min}–${price.max} ₽/ч`;
}

export function isPaidParking(parking: Parking) {
  return Boolean(parking.price && parking.price.max > 0);
}

export function formatParkingLocation(parking: Parking) {
  return parking.address?.trim() || 'Адрес не указан';
}

export function zoneFreeCount(zone: ParkingZone): number | undefined {
  const capacity = Math.max(0, zone.capacity);
  if (typeof zone.free_count === 'number' && Number.isFinite(zone.free_count)) {
    return Math.min(capacity, Math.max(0, zone.free_count));
  }
  if (typeof zone.occupied === 'number' && Number.isFinite(zone.occupied)) {
    return Math.min(capacity, Math.max(0, capacity - zone.occupied));
  }
  return undefined;
}

// Matches the existing analytics online threshold. No live stream probes in the UI.
export const MONITORING_MAX_AGE_MS = 5 * 60 * 1000;
function recent(timestamp: string | null | undefined, now: number) {
  if (!timestamp) return false;
  // Legacy API timestamps without a timezone represent UTC.
  const normalized = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(timestamp) ? timestamp : `${timestamp}Z`;
  const age = now - Date.parse(normalized);
  return Number.isFinite(age) && age >= -60_000 && age <= MONITORING_MAX_AGE_MS;
}

export function buildParkings(cameras: Camera[] | null, zones: ParkingZone[], now = Date.now()): Parking[] {
  const cameraById = new Map((cameras ?? []).map(camera => [camera.camera_id, camera]));
  return zones.map(zone => {
    const camera = cameraById.get(zone.camera_id);
    const info = camera ?? zone.camera_info;
    const monitored = recent(zone.occupancy_updated_at, now);
    const operational = info?.is_active === true && zone.is_active !== false && monitored;
    return {
      id: Number(zone.id),
      title: zone.title?.trim() || `Парковка #${zone.id}`,
      camera_id: zone.camera_id,
      camera,
      zones: [zone],
      is_operational: operational,
      total_spaces: Math.max(0, zone.capacity || 0),
      free_spaces: operational ? zoneFreeCount(zone) : undefined,
      price: Number.isFinite(zone.pay) ? { min: zone.pay, max: zone.pay } : null,
      type: zone.location_type ?? null,
      address: info?.address?.trim() || null,
      latitude: info?.latitude ?? null,
      longitude: info?.longitude ?? null,
      partner_id: camera?.partner_id ?? zone.partner_id ?? null,
      updated_at: zone.occupancy_updated_at ?? zone.updated_at
    };
  });
}

function rejectionStatus(result: PromiseSettledResult<unknown>) {
  if (result.status !== 'rejected') return undefined;
  const status = (result.reason as { status?: unknown } | undefined)?.status;
  return typeof status === 'number' ? status : undefined;
}

export const parkingsApi = {
  /**
   * Список парковок. Сейчас — композиция /cameras + /zones.
   * Позже заменить на request<Parking[]>('GET', '/parkings').
   */
  async list(filters: ParkingListFilters = {}): Promise<ParkingListResult> {
    const [camerasResult, zonesResult] = await Promise.allSettled([
      camerasApi.list({ partner_id: filters.partner_id }),
      zonesApi.listAll({ partner_id: filters.partner_id })
    ]);

    const errors: string[] = [];
    const cameraStatus = rejectionStatus(camerasResult);
    const camerasUnavailable = camerasResult.status === 'rejected';
    if (camerasUnavailable && cameraStatus !== 401 && cameraStatus !== 403) {
      errors.push('камеры');
    }
    if (zonesResult.status === 'rejected') {
      errors.push('зоны');
    }

    const cameras = camerasResult.status === 'fulfilled' ? camerasResult.value : null;
    const zones = zonesResult.status === 'fulfilled' ? zonesResult.value : [];

    return {
      items: buildParkings(cameras, zones),
      camerasUnavailable,
      errors
    };
  }
};
