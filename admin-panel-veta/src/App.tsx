import { canUseTraining } from '@/auth/trainingAccess';
import AppErrorBoundary from '@/components/AppErrorBoundary';
import TopBar from '@/components/TopBar';
import ImageViewport from '@/components/ImageViewport';
import Sidebar from '@/components/Sidebar';
import CamerasPage from '@/components/CamerasPage';
import CameraMapSelector from '@/components/CameraMapSelector';
import ZoneMapSelector from '@/components/ZoneMapSelector';
import { useStore } from '@/store/useStore';
import AdminShell, { canViewAnalyticsSection } from '@/layout/AdminShell';
import AccessStatePage from '@/pages/AccessStatePage';
import AuthPage from '@/pages/AuthPage';
import CameraRegistryPage from '@/pages/CameraRegistryPage';
import AnalyticsPage from '@/pages/AnalyticsPage';
import DashboardPage from '@/pages/DashboardPage';
import PartnersAdminPage from '@/pages/PartnersAdminPage';
import PasswordResetPage from '@/pages/PasswordResetPage';
import ProfilePage from '@/pages/ProfilePage';
import UpdatesPage from '@/pages/UpdatesPage';
import UsersAdminPage from '@/pages/UsersAdminPage';
import ParkingsAdminPage from '@/pages/ParkingsAdminPage';
import ParkingsUserPage from '@/pages/ParkingsUserPage';
import TrafficPage from '@/pages/TrafficPage';
import VideoAnalyticsPage from '@/pages/VideoAnalyticsPage';
import TasksPage from '@/pages/TasksPage';
import { canUseOperatorConsole, canViewUpdates } from '@/auth/access';
import ZonesAdminPage from '@/pages/ZonesAdminPage';
import { AppRoute, useHashRoute } from '@/router/routes';
import { useSessionStore } from '@/auth/sessionStore';
import { api, apiConfig } from '@/api/client';
import { ApiRequestError } from '@/api/http';
import { useEffect, useRef, useState } from 'react';
import type { ViewMode } from '@/types';
import { navigate } from '@/router/routes';
import GlobalFeedbackHost from '@/feedback/GlobalFeedbackHost';

const routePermissions: Partial<Record<AppRoute, string[]>> = {
  cameras: ['cameras.view'],
  'camera-registry': ['admin.camera_registry.view'],
  'video-analytics': ['admin.camera_registry.view'],
  tasks: ['cameras.view', 'admin.camera_registry.view'],
  zones: ['zones.view'],
  users: ['admin.users.view', 'partner_members.view'],
  partners: ['admin.partners.view']
};

/** Разделы, которые доступны только в административном (операторском) интерфейсе. */
const operatorOnlyRoutes = new Set<AppRoute>(['zones', 'labeler', 'camera-registry', 'video-analytics']);

export default function App() {
  const route = useHashRoute();
  const sessionUser = useSessionStore(state => state.user);
  const sessionAccessToken = useSessionStore(state => state.accessToken);
  const sessionValidating = useSessionStore(state => state.validating);
  const sessionHasPermission = useSessionStore(state => state.hasPermission);
  const sessionLogout = useSessionStore(state => state.logout);
  const sessionSetSession = useSessionStore(state => state.setSession);
  const sessionSetValidating = useSessionStore(state => state.setValidating);
  const viewMode = useStore(state => state.viewMode);
  const apiBase = useStore(state => state.apiBase);
  const token = useStore(state => state.token);
  const setViewMode = useStore(state => state.setViewMode);
  const validatedTokenRef = useRef<string | undefined>(undefined);
  const isOperator = useSessionStore(state => canUseOperatorConsole(state));
  const effectiveToken = sessionAccessToken || token;
  const registryAllowed = Boolean(sessionAccessToken && sessionUser && isOperator
    && sessionHasPermission('admin.camera_registry.view'));
  const [registrySession, setRegistrySession] = useState<string>();
  const registryActive = route === 'camera-registry';
  useEffect(() => {
    if (!registryAllowed) setRegistrySession(undefined);
    else if (registryActive) setRegistrySession(sessionAccessToken);
  }, [registryActive, registryAllowed, sessionAccessToken]);
  const keepRegistry = registryAllowed && (registryActive || registrySession === sessionAccessToken);

  const shouldValidateSession = Boolean(
    sessionAccessToken
    && sessionUser
    && validatedTokenRef.current !== sessionAccessToken
  );

  apiConfig.set(apiBase, effectiveToken);

  useEffect(() => {
    apiConfig.set(apiBase, effectiveToken);
  }, [apiBase, effectiveToken]);

  useEffect(() => {
    apiConfig.setUnauthorizedHandler(() => {
      sessionLogout();
      navigate('login');
    });
    return () => apiConfig.setUnauthorizedHandler(undefined);
  }, [sessionLogout]);

  useEffect(() => {
    let cancelled = false;

    async function validateSession() {
      if (!sessionAccessToken || !sessionUser) {
        validatedTokenRef.current = sessionAccessToken;
        return;
      }
      if (validatedTokenRef.current === sessionAccessToken) return;

      sessionSetValidating(true);
      try {
        const profile = await api.auth.me();
        if (cancelled) return;
        validatedTokenRef.current = sessionAccessToken;
        sessionSetSession({
          accessToken: sessionAccessToken,
          user: {
            ...profile,
            permissions: profile.permissions ?? [],
            partner_memberships: profile.partner_memberships ?? []
          }
        });
      } catch (error: any) {
        if (cancelled) return;
        if (error instanceof ApiRequestError && error.status === 401) {
          validatedTokenRef.current = undefined;
          sessionLogout();
          navigate('login');
          return;
        }
        validatedTokenRef.current = sessionAccessToken;
      } finally {
        if (!cancelled) {
          sessionSetValidating(false);
        }
      }
    }

    validateSession();
    return () => {
      cancelled = true;
    };
  }, [apiBase, sessionAccessToken, sessionUser, sessionLogout, sessionSetSession, sessionSetValidating]);

  useEffect(() => {
    if ((route === 'login' || route === 'register') && sessionUser) {
      navigate(isOperator ? 'dashboard' : 'parkings');
    }
  }, [route, sessionUser, isOperator]);

  useEffect(() => {
    // У обычного пользователя нет «Обзора»: основная страница — «Парковки».
    if (route === 'dashboard' && sessionUser && !sessionValidating && !isOperator) {
      navigate('parkings');
    }
  }, [route, sessionUser, sessionValidating, isOperator]);

  useEffect(() => {
    if (route === 'labeler' && viewMode === 'cameras') {
      setViewMode('labeler');
    }
  }, [route, viewMode, setViewMode]);

  useEffect(() => {
    if (route === 'labeler' && !useStore.getState().cameraId) {
      navigate('cameras');
    }
  }, [route]);

  let content: React.ReactNode;

  if (route === 'login' || route === 'register' || route === 'password-reset') {
    content = (
      <AppErrorBoundary>
        {route === 'password-reset' ? <PasswordResetPage /> : <AuthPage mode={route} />}
      </AppErrorBoundary>
    );
  } else if (sessionValidating || shouldValidateSession) {
    content = (
      <AccessStatePage
        title="Проверяем сессию"
        subtitle="Подтягиваем профиль и права доступа из API."
        actionLabel="Ко входу"
        actionRoute="login"
      />
    );
  } else if (!sessionUser) {
    content = (
      <AppErrorBoundary>
        <AuthPage mode="login" />
      </AppErrorBoundary>
    );
  } else {
    const analyticsAccessDenied = route === 'analytics' && !canViewAnalyticsSection(useSessionStore.getState());
    const requiredPermissions = routePermissions[route];
    const operatorAccessDenied = operatorOnlyRoutes.has(route) && !isOperator;
    const updatesAccessDenied = route === 'updates' && !canViewUpdates(sessionUser);
    if (updatesAccessDenied || (route === 'tasks' && !canUseTraining(sessionUser)) || analyticsAccessDenied || operatorAccessDenied || (requiredPermissions && !requiredPermissions.some(permission => sessionHasPermission(permission)))) {
      content = (
        <AdminShell route={route}>
          <AccessStatePage
            title="Доступ ограничен"
            subtitle="Для этого раздела у текущей сессии недостаточно прав."
            actionLabel="Открыть профиль"
            actionRoute="profile"
          />
        </AdminShell>
      );
    } else {
      content = (
        <AdminShell route={route}>
          <AppErrorBoundary>
            {keepRegistry && <CameraRegistryPage key={sessionAccessToken} active={registryActive} />}
            {!registryActive && renderRoute(route, viewMode, isOperator)}
          </AppErrorBoundary>
        </AdminShell>
      );
    }
  }

  return (
    <>
      {content}
      <GlobalFeedbackHost />
    </>
  );
}

function renderRoute(route: AppRoute, viewMode: ViewMode, isOperator: boolean) {
  if (route === 'dashboard') return isOperator ? <DashboardPage /> : <ParkingsUserPage />;
  if (route === 'parkings') return isOperator ? <ParkingsAdminPage /> : <ParkingsUserPage />;
  if (route === 'traffic') return <TrafficPage />;
  if (route === 'video-analytics') return <VideoAnalyticsPage />;
  if (route === 'profile') return <ProfilePage />;
  if (route === 'users') return <UsersAdminPage />;
  if (route === 'partners') return <PartnersAdminPage />;
  if (route === 'analytics') return <AnalyticsPage />;
  if (route === 'zones') return <ZonesAdminPage />;
  if (route === 'cameras') return <CamerasPage />;
  if (route === 'updates') return <UpdatesPage />;
  if (route === 'tasks') return <TasksPage />;
  if (route === 'labeler') {
    if (viewMode === 'cameraMapSelector') {
      return (
        <div className="legacy-map-grid">
          <CameraMapSelector />
        </div>
      );
    }
    if (viewMode === 'zoneMapSelector') {
      return (
        <div className="legacy-map-grid">
          <ZoneMapSelector />
        </div>
      );
    }

    return (
      <div className="legacy-labeler-grid">
        <TopBar />
        <Sidebar />
        <ImageViewport />
      </div>
    );
  }

  return isOperator ? <DashboardPage /> : <ParkingsUserPage />;
}
