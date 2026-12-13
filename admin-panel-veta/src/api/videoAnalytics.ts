import { buildQuery, request, requestBlob } from './http';

export type VideoCamera = { id: number; name: string; city: string | null; configured: boolean };
export type Zone = {
  name: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  axis: 'vertical' | 'horizontal';
  gate: number;
  reverse: boolean;
  capacity: number | null;
};
export type Profile = { zones: Zone[] };
export type Observation = { config: Profile | null; needs_review: boolean };
export type Kind = 'preview' | 'analysis';
type ZoneResult = {
  name: string;
  entries: number;
  exits: number;
  occupied: number | null;
  free: number | null;
  events: { second: number; direction: 'in' | 'out' }[];
};
export type Run = {
  id: string;
  camera_id: number;
  camera_name: string;
  city: string | null;
  queued_at: string;
  kind: Kind;
  status: 'queued' | 'running' | 'done' | 'failed';
  error: string | null;
  result: { frames: number; expected_frames: number; zones: ZoneResult[] } | null;
};
export type Dashboard = {
  totals: { completed: number; failed: number; frames: number };
  parking: { occupied: number; free: number; cameras: number } | null;
  daily: { day: string; entries: number; exits: number }[];
  cities: string[];
  runs: Run[];
};

const root = '/video-analytics';
const camera = (id: number) => root + '/cameras/' + id;

export const videoAnalytics = {
  cameras: (q: string, offset: number) =>
    request<VideoCamera[]>('GET', root + '/cameras' + buildQuery({ q, offset })),
  observation: (id: number) => request<Observation>('GET', camera(id)),
  save: (id: number, profile: Profile) => request<Observation>('PUT', camera(id), profile),
  frame: async (id: number) => (await requestBlob(camera(id) + '/frame')).blob,
  enqueue: (id: number, kind: Kind) => request<{ id: string }>('POST', camera(id) + '/runs', { kind }),
  run: (id: string) => request<Run>('GET', root + '/runs/' + encodeURIComponent(id)),
  dashboard: (params: { start: string; end: string; city: string; camera_id?: number; offset: number }) =>
    request<Dashboard>('GET', root + '/dashboard' + buildQuery(params)),
};
