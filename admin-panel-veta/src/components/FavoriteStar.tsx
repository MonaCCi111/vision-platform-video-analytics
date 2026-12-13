import { useSessionStore } from '@/auth/sessionStore';
/**
 * Кнопка-звезда «в избранное»: пустая — не в избранном, заполненная — в избранном.
 */
export default function FavoriteStar({
  active,
  onToggle,
  label
}: {
  active: boolean;
  onToggle: () => void;
  label: string;
}) {
  const readOnly = useSessionStore(state => state.user?.global_role === 'reviewer');
  return (
    <button
      type="button"
      disabled={readOnly}
      className={`favorite-star ${active ? 'active' : ''}`}
      aria-pressed={active}
      aria-label={active ? `Убрать «${label}» из избранного` : `Добавить «${label}» в избранное`}
      title={active ? 'Убрать из избранного' : 'Добавить в избранное'}
      onClick={event => {
        event.stopPropagation();
        onToggle();
      }}
    >
      <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
        <path d="M12 3.6l2.6 5.3 5.8.8-4.2 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8-4.2-4.1 5.8-.8z" />
      </svg>
    </button>
  );
}
