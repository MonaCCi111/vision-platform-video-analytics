import { useSessionStore } from './sessionStore';

type SessionLike = Pick<ReturnType<typeof useSessionStore.getState>, 'hasPermission' | 'isAdmin' | 'user' | 'reviewConsole'>;

/**
 * Операторский (административный) интерфейс: обзор, камеры, зоны, таблица парковок.
 * Определяется существующим правом `cameras.view` — оно есть у глобального
 * администратора и у ролей партнёров, но не у базовой роли `user`.
 */
export function canUseOperatorConsole(session: SessionLike) {
  if (session.user?.global_role === 'reviewer' && session.reviewConsole === 'user') return false;
  return session.isAdmin() || session.hasPermission('cameras.view');
}

export function canViewUpdates(user: SessionLike['user']) {
  return user?.global_role === 'admin' && user.can_view_updates === true;
}

export function useIsOperator() {
  return useSessionStore(state => canUseOperatorConsole(state));
}
