/**
 * Избранные парковки.
 *
 * Backend для избранного пока нет, поэтому список хранится в localStorage
 * отдельно для каждого пользователя. Вся работа с хранилищем изолирована в
 * `favoritesStorage` — чтобы перейти на API (например, GET/PUT
 * /users/me/favorite-parkings), достаточно заменить его реализацию на
 * асинхронную и вызывать её из `load` / `toggle`.
 */
import { create } from 'zustand';
import type { Parking } from '@/api/parkings';

const LEGACY_PREFIX = 'parktrack.favoriteParkings.v1';
const STORAGE_PREFIX = 'parktrack.favoriteParkings.v2';

type FavoritesStorage = {
  read: (userKey: string) => number[];
  write: (userKey: string, ids: number[]) => void;
};

export const favoritesStorage: FavoritesStorage = {
  read(userKey) {
    try {
      const raw = localStorage.getItem(`${STORAGE_PREFIX}:${userKey}`);
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? parsed.filter((id): id is number => Number.isFinite(id)) : [];
    } catch {
      return [];
    }
  },
  write(userKey, ids) {
    try {
      localStorage.setItem(`${STORAGE_PREFIX}:${userKey}`, JSON.stringify(ids));
    } catch {
      // Хранилище недоступно (приватный режим и т.п.) — избранное живёт до перезагрузки.
    }
  }
};

type FavoritesState = {
  userKey?: string;
  ids: number[];
  load: (userKey: string) => void;
  migrateLegacy: (parkings: Parking[], userKey: string) => void;
  toggle: (parkingId: number) => void;
  isFavorite: (parkingId: number) => boolean;
};

export const useFavoriteParkings = create<FavoritesState>((set, get) => ({
  userKey: undefined,
  ids: [],

  load(userKey) {
    if (get().userKey === userKey) return;
    set({ userKey, ids: favoritesStorage.read(userKey) });
  },

  migrateLegacy(parkings, userKey) {
    if (get().userKey !== userKey || !parkings.length) return;
    try {
      const raw: unknown = JSON.parse(localStorage.getItem(`${LEGACY_PREFIX}:${userKey}`) || '[]');
      const legacy = Array.isArray(raw) ? raw.filter((id): id is number => Number.isFinite(id)) : [];
      const doneKey = `${STORAGE_PREFIX}:migrated:${userKey}`;
      const previous: unknown = JSON.parse(localStorage.getItem(doneKey) || '[]');
      const done = new Set<number>(Array.isArray(previous) ? previous : []);
      const pending = new Set(legacy.filter(id => !done.has(id)));
      const matches = parkings.filter(parking => pending.has(parking.camera_id));
      if (!matches.length) return;
      const next = [...new Set([...get().ids, ...matches.map(parking => parking.id)])];
      matches.forEach(parking => done.add(parking.camera_id));
      // Both writes must succeed before updating memory. Legacy data stays untouched.
      localStorage.setItem(`${STORAGE_PREFIX}:${userKey}`, JSON.stringify(next));
      localStorage.setItem(doneKey, JSON.stringify([...done]));
      set({ ids: next });
    } catch {
      // Storage is optional; never map camera IDs directly onto zone IDs.
    }
  },

  toggle(parkingId) {
    const { ids, userKey } = get();
    const next = ids.includes(parkingId)
      ? ids.filter(id => id !== parkingId)
      : [...ids, parkingId];
    set({ ids: next });
    if (userKey) favoritesStorage.write(userKey, next);
  },

  isFavorite(parkingId) {
    return get().ids.includes(parkingId);
  }
}));
