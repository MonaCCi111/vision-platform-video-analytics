import { canUseTraining } from '@/auth/trainingAccess';
import { Button, Field, Select } from '@/components/UiKit';
import { useSessionStore } from '@/auth/sessionStore';
import { AppRoute, navigate } from '@/router/routes';
import { api, type PartnerResponse } from '@/api/client';
import { useEffect, useMemo, useState } from 'react';
import { canUseOperatorConsole } from '@/auth/access';

type NavItem = {
  route: AppRoute;
  label: string;
  permissions?: string[];
  analyticsAccess?: boolean;
  /** operator — только административный интерфейс, user — только обычный пользователь. */
  audience?: 'operator' | 'user';
};

const navItems: NavItem[] = [
  { route: 'dashboard', label: 'Обзор', audience: 'operator' },
  { route: 'parkings', label: 'Парковки' },
  { route: 'cameras', label: 'Камеры', permissions: ['cameras.view'], audience: 'operator' },
  { route: 'camera-registry', label: 'Учёт камер', permissions: ['admin.camera_registry.view'], audience: 'operator' },
  { route: 'tasks', label: 'Задачи', permissions: ['cameras.view'], audience: 'operator' },
  { route: 'zones', label: 'Зоны', permissions: ['zones.view'], audience: 'operator' },
  { route: 'traffic', label: 'Трафик', audience: 'user' },
  { route: 'users', label: 'Пользователи', permissions: ['admin.users.view', 'partner_members.view'] },
  // Временно скрыто: раздел партнёров пока не используется.
  // { route: 'partners', label: 'Партнёры', permissions: ['admin.partners.view'] },
  { route: 'analytics', label: 'Аналитика', analyticsAccess: true },
  { route: 'profile', label: 'Профиль' }
];

/** Иконки пунктов меню (inline SVG, без внешних зависимостей). */
const navIcons: Partial<Record<AppRoute, React.ReactNode>> = {
  dashboard: <><rect x="3" y="3" width="7" height="9" rx="1.5" /><rect x="14" y="3" width="7" height="5" rx="1.5" /><rect x="14" y="12" width="7" height="9" rx="1.5" /><rect x="3" y="16" width="7" height="5" rx="1.5" /></>,
  parkings: <><rect x="3" y="3" width="18" height="18" rx="4" /><path d="M10 17V7h3.2a3 3 0 0 1 0 6H10" /></>,
  cameras: <><rect x="2.5" y="6" width="13" height="12" rx="2.5" /><path d="M15.5 10.5 21 7.5v9l-5.5-3" /></>,
  'camera-registry': <><rect x="3" y="4" width="18" height="16" rx="2.5" /><path d="M7 9h10M7 13h10M7 17h6" /></>,
  tasks: <><rect x="4" y="3.5" width="16" height="17" rx="2.5" /><path d="M8 8.5h8M8 12.5h8M8 16.5h5" /></>,
  zones: <><path d="M4 6.5 9 4l6 2.5L20 4v13.5L15 20l-6-2.5L4 20z" /><path d="M9 4v13.5M15 6.5V20" /></>,
  traffic: <><path d="M3 17l5-5 4 3 8-8" /><path d="M15 7h5v5" /></>,
  users: <><circle cx="9" cy="8" r="3.5" /><path d="M2.5 20a6.5 6.5 0 0 1 13 0" /><path d="M16 4.5a3.5 3.5 0 0 1 0 7M18 14.5a6.5 6.5 0 0 1 3.5 5.5" /></>,
  partners: <><rect x="3" y="7" width="18" height="13" rx="2.5" /><path d="M8.5 7V5.5A1.5 1.5 0 0 1 10 4h4a1.5 1.5 0 0 1 1.5 1.5V7M3 12.5h18" /></>,
  analytics: <><path d="M4 20V10M10 20V4M16 20v-7M22 20H2" /></>,
  profile: <><circle cx="12" cy="8" r="4" /><path d="M4 21a8 8 0 0 1 16 0" /></>
};

export function canViewAnalyticsSection(session: ReturnType<typeof useSessionStore.getState>) {
  const activeMemberships = (session.user?.partner_memberships ?? []).filter(m => m.is_active !== false);
  return session.isAdmin()
    || session.hasPermission('admin.analytics.view')
    || session.hasPermission('analytics.view')
    || activeMemberships.length > 0;
}

export default function AdminShell({ route, children }: { route: AppRoute; children: React.ReactNode }) {
  const session = useSessionStore();
  const canViewPartners = useSessionStore(state => state.hasPermission('admin.partners.view'));
  const [partners, setPartners] = useState<PartnerResponse[]>([]);
  const activeMemberships = (session.user?.partner_memberships ?? []).filter(m => m.is_active !== false);
  const membershipOptions = activeMemberships.filter(
    (membership, index, all) => all.findIndex(item => item.partner_id === membership.partner_id) === index
  );
  const partnerNameById = useMemo(
    () => new Map(partners.map(partner => [partner.partner_id, partner.legal_name])),
    [partners]
  );
  const canSwitchPartner = session.isAdmin() || membershipOptions.length > 0;
  const isOperator = canUseOperatorConsole(session);

  useEffect(() => {
    let cancelled = false;

    async function loadPartners() {
      if (!canViewPartners) {
        setPartners([]);
        return;
      }

      try {
        const response = await api.partners.list({ top: 200, offset: 0 });
        if (!cancelled) {
          setPartners(response.items);
        }
      } catch {
        if (!cancelled) {
          setPartners([]);
        }
      }
    }

    loadPartners();
    return () => {
      cancelled = true;
    };
  }, [canViewPartners]);

  return (
    <div className={`admin-app ${isOperator ? "operator-console" : "user-console"}`}>
      <aside className="admin-sidebar">
        <div className="brand-block">
          <div className="brand-mark"></div>
          <div>
            <div className="brand-name">VidimTrack</div>
            <div className="brand-subtitle">{isOperator ? 'Администрирование' : 'Парковки рядом'}</div>
          </div>
        </div>

        <nav className="admin-nav" aria-label="Основное меню">
          <div className="admin-nav-label">{isOperator ? 'Управление' : 'Меню'}</div>
          {navItems
            .filter(item => {
              if (item.route === 'tasks' && !canUseTraining(session.user)) return false;
              if (item.audience === 'operator' && !isOperator) return false;
              if (item.audience === 'user' && isOperator) return false;
              if (item.analyticsAccess) return canViewAnalyticsSection(session);
              return !item.permissions || item.permissions.some(permission => session.hasPermission(permission));
            })
            .map(item => (
              <button
                key={item.route}
                className={`admin-nav-item ${route === item.route ? 'active' : ''}`}
                onClick={() => navigate(item.route)}
                aria-current={route === item.route ? 'page' : undefined}
              >
                <svg viewBox="0 0 24 24" aria-hidden="true">{navIcons[item.route]}</svg>
                <span>{item.label}</span>
              </button>
            ))}
        </nav>

        <div className="admin-sidebar-footer">
          <strong>{session.user?.full_name || session.user?.email}</strong>
          {session.user?.global_role === 'reviewer' ? 'Ревьюер · только просмотр' : session.isAdmin() ? 'Администратор' : isOperator ? 'Партнёр' : 'Пользователь'}
        </div>
      </aside>

      <header className="admin-header">
        <div className="admin-header-left">
          {session.user?.global_role === 'reviewer' && (
            <Field label="Просмотр панели">
              <Select value={session.reviewConsole} onChange={e => {
                session.setReviewConsole(e.target.value as 'operator' | 'user');
                navigate('parkings');
              }}>
                <option value="operator">Администратор</option>
                <option value="user">Пользователь</option>
              </Select>
            </Field>
          )}
          {canSwitchPartner && (
            <Field label="Партнёр">
              <Select
                value={session.currentPartnerId === undefined ? 'all' : String(session.currentPartnerId)}
                onChange={e => {
                  const value = e.target.value;
                  session.setCurrentPartnerId(value === 'all' ? undefined : Number(value));
                }}
              >
                {session.isAdmin() && <option value="all">Все партнёры</option>}
                {membershipOptions.map(m => (
                  <option key={m.partner_id} value={m.partner_id}>
                    {partnerNameById.get(m.partner_id) ?? `#${m.partner_id}`} · {m.role}
                  </option>
                ))}
              </Select>
            </Field>
          )}
        </div>

        <div className="admin-header-user">
          <div className="admin-user-avatar" aria-hidden="true">
            {(session.user?.full_name || session.user?.email || '?').trim().charAt(0).toUpperCase()}
          </div>
          <div className="admin-user-name">{session.user?.full_name || session.user?.email}</div>
          <Button variant="ghost" onClick={() => session.logout()}>Выйти</Button>
        </div>
      </header>

      <main className={`admin-content admin-content-${route}`}>
        {session.user?.global_role === 'reviewer' && <div className="notice">Режим ревьюера: просмотр разделов без изменения данных.</div>}
        {children}
      </main>
    </div>
  );
}
