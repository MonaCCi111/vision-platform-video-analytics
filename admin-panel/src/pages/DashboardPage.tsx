import { useEffect, useMemo, useState } from 'react';
import { api } from '@/api/client';
import { Button } from '@/components/UiKit';
import { navigate } from '@/router/routes';
import { useSessionStore } from '@/auth/sessionStore';
import type { Camera } from '@/api/client';
import type { ParkingZone } from '@/types';
import { zonesApi } from '@/api/zones';
import { buildParkings } from '@/api/parkings';
import ParkingsTable from '@/components/ParkingsTable';

type DashboardState = {
  loading: boolean;
  cameras: Camera[];
  zones: ParkingZone[];
  error?: string;
};

function formatDate(dateStr?: string) {
  if (!dateStr) return '—';

  try {
    return new Date(dateStr).toLocaleString('ru-RU');
  } catch {
    return dateStr;
  }
}

function getRejectedStatus(result: PromiseSettledResult<unknown>) {
  if (result.status !== 'rejected') return undefined;

  const reason = result.reason as { status?: unknown } | undefined;

  return typeof reason?.status === 'number'
    ? reason.status
    : undefined;
}

function formatDashboardLoadError(
  results: Array<{
    label: string;
    result: PromiseSettledResult<unknown>;
    ignoreStatuses?: number[];
  }>
) {
  const failed = results
    .filter(({ result, ignoreStatuses }) => {
      if (result.status !== 'rejected') return false;

      const status = getRejectedStatus(result);

      return !status || !ignoreStatuses?.includes(status);
    })
    .map(result => result.label);

  if (!failed.length) return undefined;

  return `Не удалось обновить: ${failed.join(', ')}. Остальные данные загружены.`;
}

export default function DashboardPage() {
  const currentPartnerId = useSessionStore(
    state => state.currentPartnerId
  );

  const [state, setState] = useState<DashboardState>({
    loading: false,
    cameras: [],
    zones: []
  });

  useEffect(() => {
    let cancelled = false;

    async function load() {
      setState(prev => ({
        ...prev,
        loading: true,
        error: undefined
      }));

      try {
        const [cameras, zones] = await Promise.allSettled([
          api.listCameras({
            partner_id: currentPartnerId
          }),
          zonesApi.listAll({
            partner_id: currentPartnerId
          })
        ]);

        if (cancelled) return;

        setState({
          loading: false,
          cameras:
            cameras.status === 'fulfilled'
              ? cameras.value
              : [],
          zones:
            zones.status === 'fulfilled'
              ? zones.value
              : [],
          error: formatDashboardLoadError([
            {
              label: 'камеры',
              result: cameras,
              ignoreStatuses: [401, 403]
            },
            {
              label: 'зоны',
              result: zones
            }
          ])
        });
      } catch (error: any) {
        if (!cancelled) {
          setState({
            loading: false,
            cameras: [],
            zones: [],
            error: String(error?.message || error)
          });
        }
      }
    }

    load();
    const timer = window.setInterval(load, 30_000);

    return () => {
      window.clearInterval(timer);
      cancelled = true;
    };
  }, [currentPartnerId]);

  const metrics = useMemo(() => {
    const activeCameras = state.cameras.filter(
      camera => camera.is_active !== false
    );

    const inactiveCameras =
      state.cameras.length - activeCameras.length;

    const paidZones = state.zones.filter(
      zone => zone.pay > 0
    );

    const activeZones = state.zones.filter(
      zone => zone.is_active !== false
    );

    return {
      activeCameras: activeCameras.length,
      inactiveCameras,
      paidZones: paidZones.length,
      activeZones: activeZones.length
    };
  }, [state.cameras, state.zones]);

  const staleCameras = useMemo(
    () =>
      [...state.cameras]
        .sort((a, b) =>
          String(b.updated_at ?? '').localeCompare(
            String(a.updated_at ?? '')
          )
        )
        .slice(0, 5),
    [state.cameras]
  );

  // 1 зона = 1 парковка — парковки собираются из уже загруженных камер и зон.
  const parkings = useMemo(
    () => buildParkings(state.cameras, state.zones),
    [state.cameras, state.zones]
  );

  const parkingPreview = useMemo(
    () => parkings.slice(0, 5),
    [parkings]
  );

  return (
    <section className="page-stack">
      <div className="page-heading">
        <div>
          <h1>Обзор</h1>
          <p>
            Быстрый срез по камерам, зонам и парковкам
          </p>
        </div>

        <div className="page-actions">
          <Button
            variant="ghost"
            onClick={() => navigate('zones')}
          >
            К зонам
          </Button>

          <Button onClick={() => navigate('cameras')}>
            К камерам
          </Button>
        </div>
      </div>

      {state.error && (
        <div className="notice warning">
          {state.error}
        </div>
      )}

      <div className="metric-grid dashboard-metric-grid">
        <MetricCard
          label="Камеры"
          value={state.cameras.length}
          hint={`${metrics.activeCameras} активных · ${metrics.inactiveCameras} неактивных`}
        />

        <MetricCard
          label="Зоны"
          value={state.zones.length}
          hint={`${metrics.activeZones} активных · ${metrics.paidZones} платных`}
        />

        <MetricCard
          label="Парковки"
          value={parkings.length}
          hint={`${parkings.filter(parking => parking.is_operational).length} работают · 1 зона = 1 парковка`}
        />

      </div>

      <div className="section-panel dashboard-parkings-panel">
        <div className="dashboard-panel-heading">
          <div>
            <h2>Парковки</h2>
            <div className="small">
              {parkings.length} всего · {parkings.filter(parking => parking.is_operational).length} работают
            </div>
          </div>

          <Button
            variant="ghost"
            onClick={() => navigate('parkings')}
          >
            Все парковки
          </Button>
        </div>

        <ParkingsTable
          compact
          parkings={parkingPreview}
          onSelect={() => navigate('parkings')}
          emptyText={state.loading ? 'Загрузка...' : 'Парковки пока не загружены.'}
        />
      </div>

      <div className="section-panel">
        <h2>Недавно обновлённые камеры</h2>

        <div className="dashboard-list">
          {staleCameras.map(camera => (
            <button
              type="button"
              key={camera.camera_id}
              className="dashboard-list-item"
              onClick={() => navigate('cameras')}
            >
              <div>
                <strong>{camera.title}</strong>

                <div className="small">
                  #{camera.camera_id} • {camera.source}
                </div>
              </div>

              <div className="dashboard-item-meta">
                <span
                  className={`status-pill ${
                    camera.is_active === false
                      ? 'paused'
                      : 'active'
                  }`}
                >
                  {camera.is_active === false
                    ? 'Неактивна'
                    : 'Активна'}
                </span>

                <span className="small">
                  {formatDate(camera.updated_at)}
                </span>
              </div>
            </button>
          ))}

          {!staleCameras.length && (
            <div className="empty-state">
              Камеры пока не загружены.
            </div>
          )}
        </div>
      </div>
    </section>
  );
}

function MetricCard({
  label,
  value,
  hint
}: {
  label: string;
  value: string | number;
  hint?: string;
}) {
  return (
    <div className="metric-card">
      <div className="metric-label">
        {label}
      </div>

      <div className="metric-value">
        {value}
      </div>

      {hint && (
        <div className="metric-hint">
          {hint}
        </div>
      )}
    </div>
  );
}