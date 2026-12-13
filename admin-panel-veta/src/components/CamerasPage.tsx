import { generateId } from '@/utils/id';
import { CameraTraining, TrainingFilter, useTrainingCapabilities } from '@/features/camera-training/CameraTraining';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useStore } from '@/store/useStore';
import { api, Camera, CameraSnapshot, CreateCameraRequest } from '@/api/client';
import { Button, Field, Input, Select, Textarea } from './UiKit';
import { BulkActionBar, BulkSelectionCheckbox } from './BulkActionBar';
import { navigate } from '@/router/routes';
import { useFeedbackStore } from '@/feedback/feedbackStore';
import { useSessionStore } from '@/auth/sessionStore';
import PointsMap, { escapeMapHtml, type MapPoint } from './PointsMap';
import type { ParkingZone } from '@/types';
import { zoneFreeCount } from '@/api/parkings';
import { type CameraSnapshotMode } from '@/api/cameras';
import {
  CAMERA_SNAPSHOT_MODE_CONTENT,
  CameraSnapshotModeSelector,
  canViewCameraSnapshotMode,
  defaultCameraSnapshotMode
} from './CameraSnapshotModeSelector';

type SnapshotState = {
  loading: boolean;
  error?: string;
  data?: CameraSnapshot;
};

function snapshotCacheKey(cameraId: number, mode: CameraSnapshotMode) {
  return `${cameraId}:${mode}`;
}

function revokeSnapshotData(data?: CameraSnapshot) {
  if (data?.image_url?.startsWith('blob:')) {
    URL.revokeObjectURL(data.image_url);
  }
}

type CameraEditorState = {
  address: string;
  title: string;
  source: string;
  imageWidth: string;
  imageHeight: string;
  latitude: string;
  longitude: string;
  calib: string;
  isActive: boolean;
};

type CameraSaveState = {
  loading: boolean;
  error?: string;
};

function formatDate(dateStr?: string): string {
  if (!dateStr) return '—';
  try {
    return new Date(dateStr).toLocaleString('ru-RU');
  } catch {
    return dateStr;
  }
}

function cameraToEditor(camera: Camera): CameraEditorState {
  return {
    title: camera.title || '',
    address: camera.address || '',
    source: camera.source || '',
    imageWidth: String(camera.image_width ?? ''),
    imageHeight: String(camera.image_height ?? ''),
    latitude: String(camera.latitude ?? ''),
    longitude: String(camera.longitude ?? ''),
    calib: camera.calib ? JSON.stringify(camera.calib, null, 2) : '',
    isActive: camera.is_active !== false
  };
}

function normalizeEditor(editor: CameraEditorState) {
  return {
    title: editor.title.trim(),
    address: editor.address.trim(),
    source: editor.source.trim(),
    imageWidth: editor.imageWidth.trim(),
    imageHeight: editor.imageHeight.trim(),
    latitude: editor.latitude.trim(),
    longitude: editor.longitude.trim(),
    calib: editor.calib.trim(),
    isActive: editor.isActive
  };
}

type MediaSize = {
  width: number;
  height: number;
};

function probeImageSize(source: string): Promise<MediaSize> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => {
      if (img.naturalWidth > 0 && img.naturalHeight > 0) {
        resolve({ width: img.naturalWidth, height: img.naturalHeight });
        return;
      }
      reject(new Error('Image dimensions are empty.'));
    };
    img.onerror = () => reject(new Error('Image source is not readable as an image.'));
    img.src = source;
  });
}

function probeVideoSize(source: string): Promise<MediaSize> {
  return new Promise((resolve, reject) => {
    const video = document.createElement('video');
    const cleanup = () => {
      video.removeAttribute('src');
      video.load();
    };

    video.preload = 'metadata';
    video.muted = true;
    video.crossOrigin = 'anonymous';
    video.onloadedmetadata = () => {
      if (video.videoWidth > 0 && video.videoHeight > 0) {
        const size = { width: video.videoWidth, height: video.videoHeight };
        cleanup();
        resolve(size);
        return;
      }
      cleanup();
      reject(new Error('Video dimensions are empty.'));
    };
    video.onerror = () => {
      cleanup();
      reject(new Error('Video source is not readable in browser.'));
    };
    video.src = source;
  });
}

async function detectMediaSize(source: string): Promise<MediaSize> {
  try {
    return await probeImageSize(source);
  } catch {
    return probeVideoSize(source);
  }
}

export default function CamerasPage() {
  const store = useStore();
  const readOnly = useSessionStore(state => state.user?.global_role === 'reviewer');
  const { setViewMode, setCamera, loadCameraMeta, cameraId, setLabelerReturnRoute } = store;
  const notifySuccess = useFeedbackStore(state => state.success);
  const confirmAction = useFeedbackStore(state => state.confirm);
  const currentPartnerId = useSessionStore(state => state.currentPartnerId);
  const canViewStoredSnapshots = useSessionStore(state => state.hasPermission('analytics.view'));
  const canViewLiveSnapshot = useSessionStore(state => state.hasPermission('admin.monitoring.view'));
  const [cameras, setCameras] = useState<Camera[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | undefined>();
  const [selectedId, setSelectedId] = useState<number | undefined>();
  const [hoverId, setHoverId] = useState<number | undefined>();
  const [zonesByCamera, setZonesByCamera] = useState<Record<number, ParkingZone[]>>({});
  const [showAddCamera, setShowAddCamera] = useState(false);
  const createRequestId = useRef(generateId());
  useEffect(() => { if (showAddCamera) createRequestId.current = generateId(); }, [showAddCamera]);
  const [deletingId, setDeletingId] = useState<number | null>(null);
  const [bulkLoading, setBulkLoading] = useState(false);
  const [selectedCameraIds, setSelectedCameraIds] = useState<Set<number>>(() => new Set());
  const [filters, setFilters] = useState({
    q: '',
    isActive: 'all',
    training: ''
  });
  const trainingCapabilities = useTrainingCapabilities();
  const snapshotPreviewRef = useRef<HTMLDivElement | null>(null);
  const snapshotCacheRef = useRef<Map<string, CameraSnapshot>>(new Map());
  const snapshotRequestsRef = useRef<Map<string, Promise<CameraSnapshot>>>(new Map());
  const snapshotCacheAliveRef = useRef(true);
  const [snapshot, setSnapshot] = useState<SnapshotState>({ loading: false });
  const [snapshotReloadKey, setSnapshotReloadKey] = useState(0);
  const [snapshotMode, setSnapshotMode] = useState<CameraSnapshotMode>(
    () => defaultCameraSnapshotMode({ canViewStoredSnapshots, canViewLiveSnapshot })
  );
  const [isSnapshotFullscreen, setIsSnapshotFullscreen] = useState(false);
  const [editor, setEditor] = useState<CameraEditorState | null>(null);
  const [saveState, setSaveState] = useState<CameraSaveState>({ loading: false });

  const selectedCamera = useMemo(
    () => cameras.find(cam => cam.camera_id === selectedId),
    [cameras, selectedId]
  );
  const visibleCameraIds = useMemo(
    () => cameras.map(cam => cam.camera_id),
    [cameras]
  );
  const hasEditorChanges = useMemo(() => {
    if (!selectedCamera || !editor) return false;
    return JSON.stringify(normalizeEditor(editor)) !== JSON.stringify(normalizeEditor(cameraToEditor(selectedCamera)));
  }, [selectedCamera, editor]);

  useEffect(() => {
    snapshotCacheAliveRef.current = true;
    return () => {
      snapshotCacheAliveRef.current = false;
      for (const cachedSnapshot of snapshotCacheRef.current.values()) {
        revokeSnapshotData(cachedSnapshot);
      }
      snapshotCacheRef.current.clear();
      snapshotRequestsRef.current.clear();
    };
  }, []);

  useEffect(() => {
    const access = { canViewStoredSnapshots, canViewLiveSnapshot };
    if (!canViewCameraSnapshotMode(snapshotMode, access)) {
      setSnapshotMode(defaultCameraSnapshotMode(access));
    }
  }, [canViewLiveSnapshot, canViewStoredSnapshots, snapshotMode]);

  function fetchSnapshot(cameraId: number, mode: CameraSnapshotMode) {
    const key = snapshotCacheKey(cameraId, mode);
    const cached = snapshotCacheRef.current.get(key);
    if (cached && mode !== 'latest') return Promise.resolve(cached);

    const inFlight = snapshotRequestsRef.current.get(key);
    if (inFlight) return inFlight;

    let request: Promise<CameraSnapshot>;
    request = api.getSnapshot(cameraId, mode).then(async data => {
      const image = new Image();
      image.src = data.image_url;
      try { await image.decode(); } catch (error) { revokeSnapshotData(data); throw error; }
      if (!snapshotCacheAliveRef.current) {
        revokeSnapshotData(data);
        return data;
      }

      if (snapshotRequestsRef.current.get(key) !== request) {
        revokeSnapshotData(data);
        return data;
      }

      const previous = snapshotCacheRef.current.get(key);
      if (previous && previous.image_url !== data.image_url) {
        revokeSnapshotData(previous);
      }
      snapshotCacheRef.current.set(key, data);
      return data;
    }).finally(() => {
      if (snapshotRequestsRef.current.get(key) === request) {
        snapshotRequestsRef.current.delete(key);
      }
    });

    snapshotRequestsRef.current.set(key, request);
    return request;
  }

  function refreshCurrentSnapshot() {
    if (selectedCamera) {
      const key = snapshotCacheKey(selectedCamera.camera_id, snapshotMode);
      const cached = snapshotCacheRef.current.get(key);
      revokeSnapshotData(cached);
      snapshotCacheRef.current.delete(key);
    }
    setSnapshotReloadKey(key => key + 1);
  }

  async function loadCameras(resetFilters = false) {
    setLoading(true);
    setError(undefined);
    try {
      const list = await api.listCameras({
        q: resetFilters ? undefined : filters.q || undefined,
        is_active: resetFilters || filters.isActive === 'all' ? undefined : filters.isActive === 'active',
        partner_id: currentPartnerId,
        training: resetFilters ? undefined : filters.training || undefined
      });
      setCameras(list);
      setSelectedId(current => {
        if (current && list.some(cam => cam.camera_id === current)) return current;
        const storedCameraId = cameraId ? parseInt(cameraId, 10) : undefined;
        if (storedCameraId && list.some(cam => cam.camera_id === storedCameraId)) return storedCameraId;
        return list[0]?.camera_id;
      });
    } catch (e: any) {
      setError(String(e));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadCameras();
  }, [currentPartnerId]);

  useEffect(() => {
    // #/cameras?new=1 — открыть форму добавления (используется кнопкой «Добавить парковку»).
    if (!readOnly && /[?&]new=1\b/.test(window.location.hash)) {
      setShowAddCamera(true);
      window.history.replaceState(null, '', '#/cameras');
    }
  }, []);

  useEffect(() => {
    setSelectedCameraIds(prev => {
      const visible = new Set(visibleCameraIds);
      const next = new Set([...prev].filter(id => visible.has(id)));
      return next.size === prev.size ? prev : next;
    });
  }, [visibleCameraIds]);

  useEffect(() => {
    function onFullscreenChange() {
      setIsSnapshotFullscreen(document.fullscreenElement === snapshotPreviewRef.current);
    }

    document.addEventListener('fullscreenchange', onFullscreenChange);
    return () => document.removeEventListener('fullscreenchange', onFullscreenChange);
  }, []);

  useEffect(() => {
    if (!cameras.length) return;
    let cancelled = false;

    async function loadCounts() {
      try {
        const entries = await Promise.all(
          cameras.map(async cam => {
            try {
              const zones = await api.listZones(cam.camera_id);
              return [cam.camera_id, zones] as const;
            } catch {
              return [cam.camera_id, [] as ParkingZone[]] as const;
            }
          })
        );

        if (cancelled) return;
        const map: Record<number, ParkingZone[]> = {};
        for (const [id, zones] of entries) map[id] = zones;
        setZonesByCamera(map);
      } catch {
      }
    }

    loadCounts();
    return () => {
      cancelled = true;
    };
  }, [cameras]);

  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;
    const cached = selectedCamera && snapshotCacheRef.current.get(snapshotCacheKey(selectedCamera.camera_id, snapshotMode));
    setSnapshot({ loading: Boolean(selectedCamera) && !cached, data: cached || undefined });
    async function loadSnapshot() {
      if (!selectedCamera || cancelled) return;
      if (!canViewCameraSnapshotMode(snapshotMode, { canViewStoredSnapshots, canViewLiveSnapshot })) {
        setSnapshot({ loading: false, error: 'Недостаточно прав для просмотра снимков этой камеры.' });
        return;
      }
      if (snapshotMode === 'latest' && !selectedCamera.is_active) {
        setSnapshot({ loading: false, error: 'Камера отключена.' });
        return;
      }
      if (document.hidden && snapshotMode === 'latest') {
        timer = window.setTimeout(loadSnapshot, 1000);
        return;
      }
      try {
        const data = await fetchSnapshot(selectedCamera.camera_id, snapshotMode);
        if (!cancelled) setSnapshot({ loading: false, data });
      } catch (e: any) {
        if (!cancelled) setSnapshot(previous => ({
          loading: false, data: previous.data,
          error: String(e?.message || e)
        }));
      } finally {
        if (!cancelled && snapshotMode === 'latest') timer = window.setTimeout(loadSnapshot, 15000);
      }
    }
    void loadSnapshot();
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [canViewLiveSnapshot, canViewStoredSnapshots, selectedCamera?.camera_id,
    selectedCamera?.source, selectedCamera?.is_active, snapshotMode, snapshotReloadKey]);

  useEffect(() => {
    if (!selectedCamera) {
      setEditor(null);
      setSaveState({ loading: false });
      return;
    }
    setEditor(cameraToEditor(selectedCamera));
    setSaveState({ loading: false });
  }, [selectedCamera?.camera_id]);

  function openLabeler(cam: Camera) {
    setLabelerReturnRoute('cameras');
    setCamera(String(cam.camera_id));
    loadCameraMeta(cam.camera_id);
    store.loadZones();
    setViewMode('labeler');
    navigate('labeler');
  }

  async function onDeleteCamera(cameraId: number) {
    setDeletingId(cameraId);
    try {
      await api.deleteCamera(cameraId);
      notifySuccess('Камера удалена.');
      await loadCameras();
    } catch (e: any) {
      setError(`Ошибка удаления камеры: ${String(e)}`);
    } finally {
      setDeletingId(null);
    }
  }

  async function onAddCamera(data: CreateCameraRequest) {
    try {
      setLoading(true);
      setError(undefined);
      const created = await api.createCamera({ ...data, request_id: createRequestId.current });
      setCameras(previous => [created, ...previous.filter(camera => camera.camera_id !== created.camera_id)]);
      setFilters({ q: '', isActive: 'all', training: '' });
      await loadCameras(true);
      setSelectedId(created.camera_id);
      setCamera(String(created.camera_id));
      setSnapshotMode('latest');
      notifySuccess('Камера создана.');
      setShowAddCamera(false);
    } catch (e: any) {
      setError(`Ошибка создания камеры: ${String(e)}`);
    } finally {
      setLoading(false);
    }
  }

  async function onSaveCamera() {
    if (!selectedCamera || !editor) return;

    const title = editor.title.trim();
    const address = editor.address.trim();
    if (!address) {
      setSaveState({ loading: false, error: "Укажите адрес камеры." });
      return;
    }
    const source = editor.source.trim();
    const imageWidth = parseInt(editor.imageWidth, 10);
    const imageHeight = parseInt(editor.imageHeight, 10);
    const latitude = parseFloat(editor.latitude);
    const longitude = parseFloat(editor.longitude);

    if (!title || !source) {
      setSaveState({ loading: false, error: 'Название и источник камеры обязательны.' });
      return;
    }

    if (!Number.isFinite(imageWidth) || imageWidth < 1 || !Number.isFinite(imageHeight) || imageHeight < 1) {
      setSaveState({ loading: false, error: 'Размер изображения должен быть больше 0.' });
      return;
    }

    if (!Number.isFinite(latitude) || !Number.isFinite(longitude)) {
      setSaveState({ loading: false, error: 'Координаты камеры должны быть корректными числами.' });
      return;
    }

    let calibParsed: any = null;
    if (editor.calib.trim()) {
      try {
        calibParsed = JSON.parse(editor.calib);
      } catch {
        setSaveState({ loading: false, error: 'Ошибка парсинга JSON в calib.' });
        return;
      }
    }

    setSaveState({ loading: true });
    try {
      const updated = await api.updateCamera(selectedCamera.camera_id, {
        title,
        address,
        source,
        image_width: imageWidth,
        image_height: imageHeight,
        latitude,
        longitude,
        calib: calibParsed,
        is_active: editor.isActive
      });

      for (const mode of ['latest', 'detection', 'annotated'] as const) {
        const key = snapshotCacheKey(updated.camera_id, mode);
        revokeSnapshotData(snapshotCacheRef.current.get(key));
        snapshotCacheRef.current.delete(key);
        snapshotRequestsRef.current.delete(key);
      }
      setSnapshotReloadKey(key => key + 1);
      setCameras(prev =>
        prev.map(cam => cam.camera_id === updated.camera_id ? updated : cam)
      );
      setEditor(cameraToEditor(updated));
      setSaveState({ loading: false });
      notifySuccess('Настройки камеры сохранены.');
    } catch (e: any) {
      setSaveState({ loading: false, error: `Ошибка сохранения камеры: ${String(e)}` });
    }
  }

  function toggleSelectedCamera(cameraId: number, checked: boolean) {
    setSelectedCameraIds(prev => {
      const next = new Set(prev);
      if (checked) {
        next.add(cameraId);
      } else {
        next.delete(cameraId);
      }
      return next;
    });
  }

  async function onBulkSetCamerasActive(isActive: boolean) {
    if (!selectedCameraIds.size) return;

    setBulkLoading(true);
    setError(undefined);
    try {
      const ids = [...selectedCameraIds];
      const updated = await Promise.all(ids.map(cameraId => api.updateCamera(cameraId, { is_active: isActive })));
      setCameras(prev =>
        prev.map(camera => updated.find(item => item.camera_id === camera.camera_id) ?? camera)
      );
      setSelectedCameraIds(new Set());
      notifySuccess(`Камеры ${isActive ? 'активированы' : 'деактивированы'}.`);
    } catch (e: any) {
      setError(`Ошибка массового обновления камер: ${String(e?.message || e)}`);
    } finally {
      setBulkLoading(false);
    }
  }

  async function onBulkDeleteCameras() {
    if (!selectedCameraIds.size) return;

    const shouldDelete = await confirmAction({
      title: 'Удалить выбранные камеры?',
      message: `Будет удалено камер: ${selectedCameraIds.size}. Это действие нельзя отменить.`,
      confirmLabel: 'Удалить',
      cancelLabel: 'Отмена',
      tone: 'danger'
    });
    if (!shouldDelete) return;

    setBulkLoading(true);
    setError(undefined);
    try {
      const ids = new Set(selectedCameraIds);
      await Promise.all([...ids].map(cameraId => api.deleteCamera(cameraId)));
      setCameras(prev => prev.filter(camera => !ids.has(camera.camera_id)));
      setSelectedCameraIds(new Set());
      notifySuccess('Выбранные камеры удалены.');
    } catch (e: any) {
      setError(`Ошибка массового удаления камер: ${String(e?.message || e)}`);
    } finally {
      setBulkLoading(false);
    }
  }

  async function toggleSnapshotFullscreen() {
    const container = snapshotPreviewRef.current;
    if (!container) return;

    try {
      if (document.fullscreenElement === container) {
        await document.exitFullscreen();
        return;
      }
      await container.requestFullscreen();
    } catch (e: any) {
      setError(`Не удалось открыть кадр на весь экран: ${String(e?.message || e)}`);
    }
  }

  const cameraPoints = useMemo<MapPoint[]>(
    () => cameras.map(cam => ({
      id: cam.camera_id,
      title: cam.title,
      latitude: cam.latitude,
      longitude: cam.longitude,
      inactive: cam.is_active === false
    })),
    [cameras]
  );

  const cameraMetrics = useMemo(() => {
    const active = cameras.filter(cam => cam.is_active !== false).length;
    const zonesTotal = cameras.reduce((sum, cam) => sum + (zonesByCamera[cam.camera_id]?.length ?? 0), 0);
    return { active, inactive: cameras.length - active, zonesTotal };
  }, [cameras, zonesByCamera]);

  const selectedZones = selectedCamera ? zonesByCamera[selectedCamera.camera_id] : undefined;

  function openCameraLabelerById(id: number) {
    const camera = cameras.find(item => item.camera_id === id);
    if (camera) openLabeler(camera);
  }

  function openZone(zone: ParkingZone) {
    store.selectZone(zone.id);
    navigate('zones');
  }

  function updateEditor(patch: Partial<CameraEditorState>) {
    setSaveState({ loading: false, error: undefined });
    setEditor(prev => prev ? ({ ...prev, ...patch }) : prev);
  }

  return (
    <section className="page-stack cameras-page">
      <div className="page-heading">
        <div>
          <h1>Камеры</h1>
          <p>
            Рабочие камеры, привязка к карте и поток распознавания
            {currentPartnerId !== undefined ? ` · партнёр #${currentPartnerId}` : ''}
          </p>
        </div>
        <div className="page-actions">
          <Button variant="ghost" onClick={() => loadCameras()} disabled={loading}>
            {loading ? 'Загрузка...' : 'Обновить'}
          </Button>
          {!readOnly && <Button onClick={() => setShowAddCamera(true)}>+ Добавить камеру</Button>}
        </div>
      </div>

      <div className="metric-grid">
        <div className="metric-card">
          <div className="metric-label">Всего камер</div>
          <div className="metric-value">{cameras.length}</div>
        </div>
        <div className="metric-card">
          <div className="metric-label">Активных</div>
          <div className="metric-value">{cameraMetrics.active}</div>
        </div>
        <div className="metric-card">
          <div className="metric-label">Неактивных</div>
          <div className="metric-value">{cameraMetrics.inactive}</div>
        </div>
        <div className="metric-card">
          <div className="metric-label">Связанных зон</div>
          <div className="metric-value">{cameraMetrics.zonesTotal}</div>
        </div>
      </div>

      <form
        className="filter-bar"
        onSubmit={e => {
          e.preventDefault();
          loadCameras();
        }}
      >
        <Field label="Поиск">
          <Input
            value={filters.q}
            onChange={e => setFilters(prev => ({ ...prev, q: e.target.value }))}
            placeholder="Название камеры"
          />
        </Field>
        <Field label="Статус">
          <Select
            value={filters.isActive}
            onChange={e => setFilters(prev => ({ ...prev, isActive: e.target.value }))}
          >
            <option value="all">Все</option>
            <option value="active">Активные</option>
            <option value="inactive">Неактивные</option>
          </Select>
        </Field>
        {trainingCapabilities?.enabled && <TrainingFilter value={filters.training}
          onChange={training => setFilters(prev => ({ ...prev, training }))} />}
        <Button type="submit" variant="ghost" disabled={loading}>
          {loading ? 'Загрузка...' : 'Применить'}
        </Button>
      </form>

      {filters.training && <p className="small">Состояние обновляется фоновым исполнителем. При потере связи фильтры сбора могут быть неполными; используйте «Статус неизвестен». Нажмите «Применить» для обновления списка и карты.</p>}
      {error && <div className="notice error">{error}</div>}

      <BulkActionBar
        canMutate={!readOnly}
        selectedCount={selectedCameraIds.size}
        totalCount={cameras.length}
        busy={bulkLoading}
        onActivate={() => onBulkSetCamerasActive(true)}
        onDeactivate={() => onBulkSetCamerasActive(false)}
        onDelete={onBulkDeleteCameras}
      />

      {showAddCamera && (
        <AddCameraForm
          onSave={onAddCamera}
          onCancel={() => setShowAddCamera(false)}
          loading={loading}
          defaultPartnerId={currentPartnerId}
          managed={trainingCapabilities?.enabled === true}
        />
      )}

      <div className="cameras-layout">
        <div className="cameras-main">
          <div className="section-panel">
            <div className="panel-heading">
              <h2>Список камер</h2>
              <span className="small">{cameras.length} шт.</span>
            </div>
            <div className="table-scroll camera-list-scroll">
              <div className="table-header camera-list-header">
                <span className="bulk-check-cell">
                  <BulkSelectionCheckbox
                    selectedCount={selectedCameraIds.size}
                    totalCount={visibleCameraIds.length}
                    busy={bulkLoading}
                    label="Выбрать все отфильтрованные камеры"
                    onToggleAll={checked => setSelectedCameraIds(checked ? new Set(visibleCameraIds) : new Set())}
                  />
                </span>
                <span>Камера</span>
                <span>Зоны</span>
                <span>Статус</span>
              </div>
              <div className="table-list">
                {cameras.map(cam => {
                  const isActive = cam.camera_id === selectedId;
                  const zonesCount = zonesByCamera[cam.camera_id]?.length;
                  const isBulkSelected = selectedCameraIds.has(cam.camera_id);
                  return (
                    <div
                      key={cam.camera_id}
                      role="button"
                      tabIndex={0}
                      className={`camera-list-item ${isActive ? 'active' : ''} ${isBulkSelected ? 'bulk-row-selected' : ''}`}
                      onMouseEnter={() => setHoverId(cam.camera_id)}
                      onMouseLeave={() => setHoverId(id => (id === cam.camera_id ? undefined : id))}
                      onClick={() => setSelectedId(cam.camera_id)}
                      onKeyDown={e => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          setSelectedId(cam.camera_id);
                        }
                      }}
                    >
                      <span className="bulk-check-cell">
                        <input
                          type="checkbox"
                          checked={isBulkSelected}
                          onClick={e => e.stopPropagation()}
                          onChange={e => toggleSelectedCamera(cam.camera_id, e.target.checked)}
                          aria-label={`Выбрать камеру ${cam.camera_id}`}
                        />
                      </span>
                      <span className="camera-list-title">
                        <strong>{cam.title}</strong>
                        <span className="small">ID: {cam.camera_id}</span>
                      </span>
                      <span>{typeof zonesCount === 'number' ? zonesCount : '—'}</span>
                      <span className={`status-pill ${cam.is_active === false ? 'paused' : 'active'}`}>
                        {cam.is_active === false ? 'Неактивна' : 'Активна'}
                      </span>
                    </div>
                  );
                })}
                {!loading && !cameras.length && (
                  <div className="empty-state">Камеры не найдены</div>
                )}
              </div>
            </div>
          </div>

          {selectedCamera ? (
            <div className="section-panel camera-detail-panel">
              <div className="detail-heading">
                <div>
                  <h2>{selectedCamera.title}</h2>
                  <div className="small">Камера #{selectedCamera.camera_id}</div>
                </div>
                <span className={`status-pill ${selectedCamera.is_active === false ? 'paused' : 'active'}`}>
                  {selectedCamera.is_active === false ? 'Неактивна' : 'Активна'}
                </span>
              </div>

              <div className="details-grid detail-grid-4">
                <div className="detail-card">
                  <div className="metric-label">ID</div>
                  <div className="detail-value">{selectedCamera.camera_id}</div>
                </div>
                <div className="detail-card">
                  <div className="metric-label">Изображение</div>
                  <div className="detail-value">{selectedCamera.image_width} × {selectedCamera.image_height}</div>
                </div>
                <div className="detail-card">
                  <div className="metric-label">Зоны</div>
                  <div className="detail-value">{selectedZones ? selectedZones.length : '—'}</div>
                </div>
                <div className="detail-card">
                  <div className="metric-label">Партнёр</div>
                  <div className="detail-value">{selectedCamera.partner_id ? `#${selectedCamera.partner_id}` : '—'}</div>
                </div>
              </div>

              <div className="details-grid detail-grid-2">
                <div className="detail-card">
                  <div className="metric-label">Источник</div>
                  <div className="detail-value detail-value-text">{selectedCamera.source || '—'}</div>
                </div>
                <div className="detail-card">
                  <div className="metric-label">Координаты</div>
                  <div className="detail-value detail-value-text">
                    {selectedCamera.latitude}, {selectedCamera.longitude}
                  </div>
                </div>
              </div>

              <div className="detail-section">
                <h3>Связанные зоны</h3>
                {selectedZones === undefined && <div className="small">Загрузка зон...</div>}
                {selectedZones && selectedZones.length === 0 && (
                  <div className="small">У камеры пока нет зон. Добавьте их в разметке.</div>
                )}
                {selectedZones && selectedZones.length > 0 && (
                  <div className="chip-list">
                    {selectedZones.map(zone => {
                      const free = zoneFreeCount(zone);
                      return (
                        <button
                          type="button"
                          key={String(zone.id)}
                          className={`zone-chip ${zone.is_active === false ? 'inactive' : ''}`}
                          onClick={() => openZone(zone)}
                          title="Открыть зону"
                        >
                          <strong>#{String(zone.id)}</strong>
                          <span>{zone.zone_type}</span>
                          <span>{free ?? '—'} / {zone.capacity} мест</span>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>

              <div className="detail-meta">
                <span>Создано: {formatDate(selectedCamera.created_at)}</span>
                <span>Обновлено: {formatDate(selectedCamera.updated_at)}</span>
              </div>

              <div className="camera-preview" ref={snapshotPreviewRef}>
                <div className="camera-preview-header">
                  <div>
                    <h3>{CAMERA_SNAPSHOT_MODE_CONTENT[snapshotMode].title}</h3>
                    <div className="small">{CAMERA_SNAPSHOT_MODE_CONTENT[snapshotMode].description}</div>
                  </div>
                  <div className="camera-preview-actions">
                    <CameraSnapshotModeSelector
                      value={snapshotMode}
                      canViewStoredSnapshots={canViewStoredSnapshots}
                      canViewLiveSnapshot={canViewLiveSnapshot}
                      onChange={setSnapshotMode}
                    />
                    {snapshot.data?.image_url && (
                      <Button
                        variant="ghost"
                        onClick={toggleSnapshotFullscreen}
                        title={isSnapshotFullscreen ? 'Выйти из полноэкранного режима' : 'Открыть кадр на весь экран'}
                      >
                        {isSnapshotFullscreen ? 'Свернуть' : 'На весь экран'}
                      </Button>
                    )}
                    <Button variant="ghost" onClick={refreshCurrentSnapshot}>
                      Обновить кадр
                    </Button>
                  </div>
                </div>
                {snapshot.loading && <div className="empty-state">Загрузка кадра...</div>}
                {!snapshot.loading && snapshot.error && (
                  <div className="notice warning">{snapshot.error}</div>
                )}
                {!snapshot.loading && snapshot.data?.captured_at && (
                  <div className="small">Захвачено: {formatDate(snapshot.data.captured_at)}</div>
                )}
                {!snapshot.loading && snapshot.data?.image_url && (
                  <img
                    className="camera-preview-image"
                    src={snapshot.data.image_url}
                    alt={`Snapshot camera ${selectedCamera.camera_id}`}
                  />
                )}
                {!snapshot.loading && !snapshot.error && !snapshot.data?.image_url && (
                  <div className="empty-state">API не вернул изображение для этой камеры.</div>
                )}
              </div>

              {editor && (
                <fieldset disabled={readOnly} className="detail-section" style={{ border: 0, padding: 0, margin: 0 }}>
                  <h3>Настройки камеры</h3>
                  <div className="camera-settings-grid">
                    <Field label="Адрес *">
                      <Input value={editor.address} maxLength={500} required aria-label="Адрес камеры"
                        onChange={e => updateEditor({ address: e.target.value })}
                        placeholder="Город, улица, дом" />
                    </Field>
                    <Field label="Название">
                      <Input
                        value={editor.title}
                        onChange={e => updateEditor({ title: e.target.value })}
                        placeholder="Название камеры"
                      />
                    </Field>
                    <Field label="Источник">
                      <Input
                        value={editor.source}
                        onChange={e => updateEditor({ source: e.target.value })}
                        placeholder="https://... или rtsp://..."
                      />
                    </Field>
                    <Field label="Ширина">
                      <Input
                        type="number"
                        min={1}
                        value={editor.imageWidth}
                        onChange={e => updateEditor({ imageWidth: e.target.value })}
                      />
                    </Field>
                    <Field label="Высота">
                      <Input
                        type="number"
                        min={1}
                        value={editor.imageHeight}
                        onChange={e => updateEditor({ imageHeight: e.target.value })}
                      />
                    </Field>
                    <Field label="Широта">
                      <Input
                        type="number"
                        step="any"
                        value={editor.latitude}
                        onChange={e => updateEditor({ latitude: e.target.value })}
                      />
                    </Field>
                    <Field label="Долгота">
                      <Input
                        type="number"
                        step="any"
                        value={editor.longitude}
                        onChange={e => updateEditor({ longitude: e.target.value })}
                      />
                    </Field>
                    <Field label="Calib (JSON)">
                      <Textarea
                        className="mono-input"
                        value={editor.calib}
                        onChange={e => updateEditor({ calib: e.target.value })}
                        placeholder='{"image_width": 1920, ...}'
                        rows={7}
                      />
                    </Field>
                    <Field label="Статус">
                      <label className="camera-status-toggle">
                        <input
                          type="checkbox"
                          checked={editor.isActive}
                          onChange={e => updateEditor({ isActive: e.target.checked })}
                        />
                        <span className="small">Камера активна</span>
                      </label>
                    </Field>
                  </div>
                </fieldset>
              )}

              {saveState.error && <div className="notice error">{saveState.error}</div>}

              <div className="action-row">
                <Button onClick={onSaveCamera} disabled={readOnly || saveState.loading || !editor || !hasEditorChanges}>
                  {saveState.loading ? 'Сохранение...' : 'Сохранить настройки'}
                </Button>
                <Button
                  variant="ghost"
                  onClick={() => {
                    setEditor(cameraToEditor(selectedCamera));
                    setSaveState({ loading: false });
                  }}
                  disabled={saveState.loading || !editor || !hasEditorChanges}
                >
                  Сбросить
                </Button>
                {trainingCapabilities?.enabled && <CameraTraining key={selectedCamera.camera_id}
                  cameraId={selectedCamera.camera_id} title={selectedCamera.title} readOnly={readOnly}
                  capabilities={trainingCapabilities} />}
                <Button onClick={() => openLabeler(selectedCamera)}>{readOnly ? 'Просмотр разметки' : 'Разметить'}</Button>
                <Button
                  variant="ghost"
                  onClick={() => {
                    setLabelerReturnRoute('cameras');
                    setCamera(String(selectedCamera.camera_id));
                    loadCameraMeta(selectedCamera.camera_id);
                    navigate('labeler');
                    window.setTimeout(() => {
                      store.setViewMode('cameraMapSelector');
                    }, 0);
                  }}
                >
                  Положение на карте
                </Button>
                <Button
                  variant="danger"
                  onClick={async () => {
                    const shouldDelete = await confirmAction({
                      title: 'Удалить камеру?',
                      message: `Камера "${selectedCamera.title}" будет удалена из системы.`,
                      confirmLabel: 'Удалить',
                      cancelLabel: 'Отмена',
                      tone: 'danger'
                    });
                    if (shouldDelete) {
                      await onDeleteCamera(selectedCamera.camera_id);
                    }
                  }}
                  disabled={readOnly || deletingId === selectedCamera.camera_id}
                >
                  {deletingId === selectedCamera.camera_id ? 'Удаление...' : 'Удалить'}
                </Button>
              </div>
            </div>
          ) : (
            <div className="section-panel">
              <div className="empty-state">Выберите камеру из списка, чтобы увидеть детали.</div>
            </div>
          )}
        </div>

        <div className="section-panel cameras-map-panel">
          <div className="panel-heading">
            <h2>Карта камер</h2>
            <span className="small">Нажмите на точку, чтобы выбрать камеру</span>
          </div>
          <PointsMap
            className="map-fill"
            points={cameraPoints}
            selectedId={selectedId}
            hoverId={hoverId}
            onSelect={setSelectedId}
            onHover={setHoverId}
            renderBalloon={renderCameraBalloon}
            balloonActionAttribute="data-yandex-camera-labeler"
            onBalloonAction={openCameraLabelerById}
          />
        </div>
      </div>
    </section>
  );
}

function renderCameraBalloon(point: MapPoint) {
  return `
    <div class="yandex-map-balloon">
      <div class="yandex-map-balloon-title">${escapeMapHtml(point.title)}</div>
      <div class="small">ID: ${point.id}</div>
      <button type="button" class="button primary yandex-map-balloon-action" data-yandex-camera-labeler="${point.id}">
        Разметка
      </button>
    </div>
  `;
}

function AddCameraForm({
  onSave,
  onCancel,
  loading,
  defaultPartnerId,
  managed = false
}: {
  onSave: (data: CreateCameraRequest) => void;
  onCancel: () => void;
  loading: boolean;
  defaultPartnerId?: number;
  managed?: boolean;
}) {
  const [title, setTitle] = useState('');
  const [address, setAddress] = useState('');
  const [source, setSource] = useState('');
  const [imageWidth, setImageWidth] = useState(managed ? '' : '1920');
  const [imageHeight, setImageHeight] = useState(managed ? '' : '1080');
  const [sourceType, setSourceType] = useState('HLS');
  const [sizeLoading, setSizeLoading] = useState(false);
  const sourceRef = useRef(source);
  sourceRef.current = source;
  const [sizeMessage, setSizeMessage] = useState('Размер будет определён автоматически.');
  const [latitude, setLatitude] = useState('59.9386');
  const [longitude, setLongitude] = useState('30.3141');
  const [calib, setCalib] = useState('');
  const [error, setError] = useState<string | undefined>();

  async function detectSourceSize(nextSource = source) {
    if (managed) return;
    const trimmedSource = nextSource.trim();
    if (!trimmedSource) {
      setSizeLoading(false);
      setSizeMessage('Размер будет определён автоматически.');
      return;
    }

    setSizeLoading(true);
    setSizeMessage('Определяем размер источника...');
    try {
      const size = await detectMediaSize(trimmedSource);
      if (sourceRef.current.trim() !== trimmedSource) return;
      setImageWidth(String(size.width));
      setImageHeight(String(size.height));
      setSizeMessage(`Определено автоматически: ${size.width} x ${size.height}.`);
      return size;
    } catch {
      if (sourceRef.current.trim() !== trimmedSource) return;
      setImageWidth('1920');
      setImageHeight('1080');
      setSizeMessage('Не удалось прочитать размер в браузере. Укажите размеры камеры вручную; пока выбрано 1920 x 1080.');
      return { width: 1920, height: 1080 };
    } finally {
      if (sourceRef.current.trim() === trimmedSource) setSizeLoading(false);
    }
  }

  useEffect(() => {
    const timer = window.setTimeout(() => {
      detectSourceSize(source);
    }, 700);
    return () => window.clearTimeout(timer);
  }, [source]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(undefined);
    if (!address.trim()) { setError("Укажите адрес камеры."); return; }
    if (managed) {
      try {
        const url = new URL(source.trim());
        if (sourceType === 'RTSP' ? url.protocol !== 'rtsp:' :
          !['http:', 'https:'].includes(url.protocol) || !url.pathname.toLowerCase().endsWith('.m3u8')) {
          setError('Укажите RTSP-поток или прямой HLS playlist .m3u8 выбранного типа.'); return;
        }
      } catch { setError('Укажите корректный адрес потока.'); return; }
    }
    let calibParsed: any = null;
    if (calib.trim()) {
      try {
        calibParsed = JSON.parse(calib);
      } catch {
        setError('Ошибка парсинга JSON в calib.');
        return;
      }
    }
    let width = Number(imageWidth);
    let height = Number(imageHeight);
    if (!Number.isInteger(width) || width <= 0 || !Number.isInteger(height) || height <= 0) {
      const detected = await detectSourceSize(source);
      if (!detected) { setError('Укажите корректные размеры изображения.'); return; }
      width = detected.width;
      height = detected.height;
    }
    onSave({
      title: title.trim(),
      address: address.trim(),
      source: source.trim(),
      image_width: width,
      image_height: height,
      latitude: parseFloat(latitude),
      longitude: parseFloat(longitude),
      calib: calibParsed,
      partner_id: defaultPartnerId
    });
  }

  return (
    <div className="section-panel add-camera-panel">
      <div className="panel-heading">
        <h2>Новая камера</h2>
        <span className="small">1 зона = 1 парковка</span>
      </div>
      <form className="add-camera-form" onSubmit={handleSubmit}>
        {error && <div className="notice error">{error}</div>}
        <Field label="Адрес *">
          <Input value={address} onChange={e => setAddress(e.target.value)}
            maxLength={500} required aria-label="Адрес камеры" placeholder="Город, улица, дом"
            onInvalid={e => e.currentTarget.setCustomValidity('Укажите адрес камеры.')}
            onInput={e => e.currentTarget.setCustomValidity('')} />
        </Field>
        <Field label="Название *">
          <Input
            value={title}
            onChange={e => setTitle(e.target.value)}
            placeholder="Название камеры"
            required
          />
        </Field>
        {managed && <Field label="Тип источника"><Select value={sourceType} onChange={e => setSourceType(e.target.value)}>
          <option value="HLS">HLS (.m3u8)</option><option value="RTSP">RTSP</option>
        </Select></Field>}
        <Field label="Source (видеопоток) *">
          <Input
            value={source}
            onChange={e => {
              setSource(e.target.value);
              setError(undefined);
            }}
            onBlur={() => detectSourceSize(source)}
            placeholder="https://... или rtsp://..."
            required
          />
        </Field>
        {managed ? <>
          <p className="small">Только разрешённые сервером источники. Введите фактические размеры камеры: браузер не проверяет RTSP. Доступность и формат потока определяются после запуска преобразования.</p>
          <Field label="Ширина кадра, пикселей"><Input type="number" required min={1} value={imageWidth} onChange={e => setImageWidth(e.target.value)} /></Field>
          <Field label="Высота кадра, пикселей"><Input type="number" required min={1} value={imageHeight} onChange={e => setImageHeight(e.target.value)} /></Field>
        </> : <div className="auto-size-panel">
          <div>
            <div className="metric-label">Размер изображения</div>
            <div className="detail-value">{imageWidth} x {imageHeight}</div>
            <div className="small">{sizeMessage}</div>
          </div>
          <Button type="button" variant="ghost" onClick={() => detectSourceSize()} disabled={!source.trim() || sizeLoading}>
            {sizeLoading ? 'Определяем...' : 'Определить заново'}
          </Button>
        </div>}
        <Field label="Latitude *">
          <Input
            type="number"
            step="any"
            value={latitude}
            onChange={e => setLatitude(e.target.value)}
            required
          />
        </Field>
        <Field label="Longitude *">
          <Input
            type="number"
            step="any"
            value={longitude}
            onChange={e => setLongitude(e.target.value)}
            required
          />
        </Field>
        <Field label="Calib (JSON, опционально)">
          <textarea
            className="input mono-input"
            value={calib}
            onChange={e => setCalib(e.target.value)}
            placeholder='{"image_width": 1920, ...}'
            rows={4}
          />
        </Field>
        <div className="action-row">
          <Button type="submit" disabled={loading || sizeLoading || !title.trim() || !source.trim()}>
            {loading ? 'Создание...' : 'Создать'}
          </Button>
          <Button type="button" variant="ghost" onClick={onCancel}>Отмена</Button>
        </div>
      </form>
    </div>
  );
}
