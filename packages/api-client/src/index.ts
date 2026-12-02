import type { components } from './generated.js';

export type Schema = components['schemas'];

export class PelagiaApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
    this.name = 'PelagiaApiError';
  }
}

export class PelagiaClient {
  private readonly base: string;

  constructor(base: string, private readonly token?: string, private readonly transport: typeof fetch = fetch) {
    this.base = base.replace(/\/+$/, '');
  }

  private async response(path: `/${string}`, init: RequestInit = {}): Promise<Response> {
    const headers = new Headers(init.headers);
    if (this.token) headers.set('Authorization', `Bearer ${this.token}`);
    if (init.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
    const response = await this.transport(`${this.base}${path}`, { ...init, headers, redirect: 'error' });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      const message = typeof body.detail === 'string' ? body.detail : `Request failed (${response.status}).`;
      throw new PelagiaApiError(response.status, message);
    }
    return response;
  }

  async request<T>(path: `/${string}`, init: RequestInit = {}): Promise<T> {
    return (await this.response(path, init)).json() as Promise<T>;
  }

  capabilities(signal?: AbortSignal): Promise<Schema['Capabilities']> {
    return this.request('/v2/capabilities', { signal });
  }

  project(signal?: AbortSignal): Promise<Schema['Project']> {
    return this.request('/v2/projects/current', { signal, cache: 'no-store' });
  }

  assets(afterId?: string, signal?: AbortSignal): Promise<Schema['AssetPage']> {
    const path = afterId ? `/v2/assets?after_id=${encodeURIComponent(afterId)}` as const : '/v2/assets';
    return this.request(path, { signal });
  }

  preferredAssets(afterId?: string, signal?: AbortSignal): Promise<Schema['AssetPage']> {
    const query = new URLSearchParams({ preferred_only: 'true' });
    if (afterId) query.set('after_id', afterId);
    return this.request(`/v2/assets?${query}`, { signal });
  }

  submit(input: Schema['SubmitRun'], signal?: AbortSignal): Promise<Schema['RunAccepted']> {
    return this.request('/v2/processing-runs', { method: 'POST', body: JSON.stringify(input), signal });
  }

  previewRun(input: Schema['RunPreviewRequest'], signal?: AbortSignal): Promise<Schema['RunPreview']> {
    return this.request('/v2/processing-runs/preview', { method: 'POST', body: JSON.stringify(input), signal });
  }

  run(id: string, signal?: AbortSignal): Promise<Schema['ProcessingRun']> {
    return this.request(`/v2/processing-runs/${encodeURIComponent(id)}`, { signal });
  }

  controlRun(id: string, action: 'pause' | 'resume' | 'cancel' | 'retry', signal?: AbortSignal): Promise<Schema['RunActionResult']> {
    return this.request(`/v2/processing-runs/${encodeURIComponent(id)}/actions/${action}`, { method: 'POST', signal });
  }

  observations(id: string, afterId?: string, signal?: AbortSignal): Promise<Schema['ObservationPage']> {
    const suffix = afterId ? `?after_id=${encodeURIComponent(afterId)}` : '';
    return this.request(`/v2/generations/${encodeURIComponent(id)}/observations${suffix}`, { signal });
  }

  queryObservations(query: Schema['ObservationQuery'], signal?: AbortSignal): Promise<Schema['ObservationQueryPage']> {
    return this.request('/v2/query/observations', { method: 'POST', body: JSON.stringify(query), signal });
  }

  observationContext(id: string, signal?: AbortSignal): Promise<Schema['ObservationQueryItem']> {
    return this.request(`/v2/observations/${encodeURIComponent(id)}/context`, { signal });
  }

  async scatterAxes(signal?: AbortSignal): Promise<Schema['AxisDescriptor'][]> {
    return (await this.request<Schema['AxisCatalog']>('/v2/analysis/scatter/axes', { signal })).axes;
  }

  scatter(query: Schema['ScatterRequest'], signal?: AbortSignal): Promise<Schema['ScatterAnalysis']> {
    return this.request('/v2/analysis/scatter', { method: 'POST', body: JSON.stringify(query), signal });
  }

  async observationImage(id: string, kind: 'roi' | 'mask' = 'roi', signal?: AbortSignal): Promise<Blob> {
    return (await this.response(`/v2/observations/${encodeURIComponent(id)}/image?kind=${kind}`, { signal })).blob();
  }

  async observationThumbnail(id: string, signal?: AbortSignal): Promise<Blob> {
    return (await this.response(`/v2/observations/${encodeURIComponent(id)}/image?max_edge=160`, { signal })).blob();
  }

  async observationOriginal(id: string, kind: 'roi' | 'mask', signal?: AbortSignal): Promise<Blob> {
    const response = await this.response(`/v2/observations/${encodeURIComponent(id)}/image?kind=${kind}&original=true`, { signal });
    const headers = response.headers;
    for (const axis of ['Width', 'Height']) {
      const source = headers.get(`X-Pelagia-Source-${axis}`);
      if (!source || !/^[1-9][0-9]*$/.test(source) || headers.get(`X-Pelagia-Image-${axis}`) !== source) {
        throw new PelagiaApiError(422, 'This API did not return an original-size image. Update the Pelagia backend to inspect source pixels.');
      }
    }
    return response.blob();
  }

  productionPreference(assetId: string, signal?: AbortSignal): Promise<Schema['ProfilePreference']> {
    return this.request(`/v2/profiles/production/assets/${encodeURIComponent(assetId)}`, { signal });
  }

  promoteGeneration(assetId: string, input: Schema['PromoteGeneration'], signal?: AbortSignal): Promise<Schema['ProfilePreference']> {
    return this.request(`/v2/profiles/production/assets/${encodeURIComponent(assetId)}`, {
      method: 'PUT', body: JSON.stringify(input), signal,
    });
  }

  geometrySummary(id: string, signal?: AbortSignal): Promise<Schema['GeometrySummary']> {
    return this.request(`/v2/generations/${encodeURIComponent(id)}/geometry-summary`, { signal });
  }

  async geometryExport(id: string, signal?: AbortSignal): Promise<Blob> {
    return (await this.response(`/v2/generations/${encodeURIComponent(id)}/geometry-export`, { signal })).blob();
  }

  geometryCount(id: string, signal?: AbortSignal): Promise<Schema['GeometryCount']> {
    return this.request(`/v2/generations/${encodeURIComponent(id)}/geometry-count`, { signal });
  }

  selectedGeometrySummary(id: string, selection: Schema['GeometrySelection'], signal?: AbortSignal): Promise<Schema['GeometrySummary']> {
    return this.request(`/v2/generations/${encodeURIComponent(id)}/geometry-summary`, {
      method: 'POST', body: JSON.stringify(selection), signal,
    });
  }

  async selectedGeometryExport(id: string, selection: Schema['GeometrySelection'], signal?: AbortSignal): Promise<Blob> {
    return (await this.response(`/v2/generations/${encodeURIComponent(id)}/geometry-export`, {
      method: 'POST', body: JSON.stringify(selection), signal,
    })).blob();
  }
}
