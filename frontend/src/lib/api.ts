export type VesselOption = {
  name: string;
};

export type ClipApiResult = {
  site: string;
  date_utc?: string;
  mmsi?: string | null;
  shipname?: string | null;
  cpa_distance_m?: number | null;
  t_cpa?: string | null;
  center_segment_index?: number;
  // HLS playback fields (derived from segment_details on the backend)
  hls_url?: string | null;
  start_offset_sec?: number | null;
  end_offset_sec?: number | null;
};

export type ClipsSearchResponse = {
  count: number;
  start_date?: string;
  end_date?: string;
  date_range_label?: string;
  shipname_query?: string;
  sites?: string[];
  limit_per_site?: number;
  results: ClipApiResult[];
};

export type VesselSearchResponse = {
  results: string[];
};

export const SITE_LABELS: Record<string, string> = {
  bush_point: 'Bush Point',
  orcasound_lab: 'Orcasound Lab',
  port_townsend: 'Port Townsend',
  sunset_bay: 'Sunset Bay',
};

export const SITE_VALUES = Object.keys(SITE_LABELS);

export const SITE_OPTIONS = Object.entries(SITE_LABELS).map(([value, label]) => ({
  value,
  label,
}));

const CLIPS_API_BASE_URL = process.env.NEXT_PUBLIC_CLIPS_API_BASE_URL?.replace(/\/$/, '');

export const buildBackendUrl = (path: string, params: URLSearchParams): string | null => {
  if (!CLIPS_API_BASE_URL) return null;
  const url = new URL(path, `${CLIPS_API_BASE_URL}/`);
  for (const [key, value] of params.entries()) {
    url.searchParams.append(key, value);
  }
  return url.toString();
};

export const formatShipName = (value?: string | null): string | undefined => {
  if (!value) return undefined;
  const cleaned = value.replace(/[_\s]+/g, ' ').trim();
  if (!cleaned) return undefined;
  return cleaned
    .split(' ')
    .filter(Boolean)
    .map((segment) => segment.charAt(0).toUpperCase() + segment.slice(1).toLowerCase())
    .join(' ');
};

export const normalizeNameForSearch = (value: string): string =>
  value.replace(/[_\s]+/g, ' ').trim().toLowerCase();

export const formatTitleCase = (value: string): string =>
  value
    .split(' ')
    .filter(Boolean)
    .map((segment) => segment.charAt(0).toUpperCase() + segment.slice(1).toLowerCase())
    .join(' ');

export async function fetchVesselSuggestions(
  query: string,
  signal?: AbortSignal,
): Promise<VesselOption[]> {
  const params = new URLSearchParams({ q: query, limit: '20' });
  const url = buildBackendUrl('/vessels/search', params);
  if (!url) throw new Error('NEXT_PUBLIC_CLIPS_API_BASE_URL is not configured');

  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error(`Suggestion request failed with ${response.status}`);

  const payload: VesselSearchResponse = await response.json();
  const names = Array.isArray(payload.results) ? payload.results : [];
  return names.map((name) => ({ name: formatShipName(name) ?? name }));
}

export interface ClipsSearchParams {
  shipname: string;
  startDate: string;
  endDate: string;
  sites?: string[];
  limitPerSite?: number;
}

export type AisVessel = {
  mmsi: number | null;
  name: string | null;
  lat: number | null;
  lon: number | null;
  sog: number | null;
  cog: number | null;
  type: number | null;
  navstat: number | null;
  time: string | null;
};

export type AisSiteResponse = {
  site: string;
  vessels: AisVessel[];
  updated_at: string | null;
  error: string | null;
};

export async function fetchAisSite(slug: string, signal?: AbortSignal): Promise<AisSiteResponse> {
  const url = buildBackendUrl(`/ais/sites/${slug}`, new URLSearchParams());
  if (!url) throw new Error('NEXT_PUBLIC_CLIPS_API_BASE_URL is not configured');

  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error(`AIS site request failed with ${response.status}`);

  return response.json();
}

export async function fetchClipsSearch(
  params: ClipsSearchParams,
  signal?: AbortSignal,
): Promise<ClipsSearchResponse> {
  const searchParams = new URLSearchParams({
    shipname: params.shipname,
    start_date: params.startDate,
    end_date: params.endDate,
    limit_per_site: String(params.limitPerSite ?? 5),
  });
  (params.sites ?? SITE_VALUES).forEach((site) => searchParams.append('sites', site));

  const url = buildBackendUrl('/clips/search', searchParams);
  if (!url) throw new Error('NEXT_PUBLIC_CLIPS_API_BASE_URL is not configured');

  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error(`Clip search failed with ${response.status}`);

  return response.json();
}

// --- Data health (GET /health/data) ---

export type HealthStatus = 'ok' | 'warn' | 'fail';

export type HealthCheck = {
  status: HealthStatus;
  reason?: string;
  // collection
  newest_file?: string;
  last_write_utc?: string;
  age_minutes?: number;
  // volume
  last_complete_file?: string;
  last_complete_messages?: number;
  baseline_median_messages?: number;
  baseline_files?: number;
  ratio_to_median?: number | null;
  complete_files?: number;
  // processing
  expected_date?: string;
  records_on_expected_date?: number;
  latest_date?: string | null;
  latest_t_cpa?: string | null;
  // system
  total_records?: number;
  free_pct?: number;
  free_gb?: number;
  total_gb?: number;
};

export type SiteHealth = {
  status: HealthStatus;
  checks: Record<'collection' | 'volume' | 'processing', HealthCheck>;
};

export type DataHealthResponse = {
  status: HealthStatus;
  generated_at_utc: string;
  expected_processed_date: string;
  sites: Record<string, SiteHealth>;
  system: Record<string, HealthCheck>;
};

export async function fetchDataHealth(signal?: AbortSignal): Promise<DataHealthResponse> {
  const url = buildBackendUrl('/health/data', new URLSearchParams());
  if (!url) throw new Error('NEXT_PUBLIC_CLIPS_API_BASE_URL is not configured');

  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error(`Health request failed with ${response.status}`);

  return response.json();
}

export interface HourlyMessages {
  hour_utc: string;
  messages: number | null;
  partial: boolean;
}

export interface DailyPassages {
  date: string;
  passages: number;
}

export interface DataHistoryResponse {
  generated_at_utc: string;
  expected_processed_date: string;
  sites: Record<string, { hourly_messages: HourlyMessages[]; daily_passages: DailyPassages[] }>;
}

export async function fetchDataHistory(signal?: AbortSignal): Promise<DataHistoryResponse> {
  const url = buildBackendUrl('/health/history', new URLSearchParams());
  if (!url) throw new Error('NEXT_PUBLIC_CLIPS_API_BASE_URL is not configured');

  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error(`History request failed with ${response.status}`);

  return response.json();
}
