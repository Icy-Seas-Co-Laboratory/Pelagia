import type { components } from './generated.js';

export type Schema = components['schemas'];

export class PelagiaApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
    this.name = 'PelagiaApiError';
  }
}

function validationDetailMessage(detail: unknown): string | null {
  if (!Array.isArray(detail)) return null;
  const messages = detail.flatMap((issue) => {
    if (!issue || typeof issue !== 'object') return [];
    const { loc, msg } = issue as { loc?: unknown; msg?: unknown };
    if (typeof msg !== 'string' || !msg) return [];
    const location = Array.isArray(loc)
      ? loc.filter((part): part is string | number => typeof part === 'string' || typeof part === 'number')
      : [];
    if (location[0] === 'body') location.shift();
    const path = location.join('.');
    return [path ? `${path}: ${msg}` : msg];
  });
  return messages.length ? messages.join('; ') : null;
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
      const body: unknown = await response.json().catch(() => ({}));
      const detail = body && typeof body === 'object' ? (body as { detail?: unknown }).detail : undefined;
      const message = typeof detail === 'string'
        ? detail
        : validationDetailMessage(detail) ?? `Request failed (${response.status}).`;
      throw new PelagiaApiError(response.status, message);
    }
    return response;
  }

  async request<T>(path: `/${string}`, init: RequestInit = {}): Promise<T> {
    return (await this.response(path, init)).json() as Promise<T>;
  }

  /**
   * Upload a local SQLite ROI archive to the selected project's private server
   * import area.  XHR is intentional here: fetch does not expose browser upload
   * progress.  The returned path is server-owned and is the only path callers
   * may pass to the ROI import preview.
   */
  uploadRoiArchive(
    file: Blob,
    filename: string,
    options: { signal?: AbortSignal; onProgress?: (uploadedBytes: number, totalBytes: number) => void } = {},
  ): Promise<{ path: string; size_bytes: number }> {
    if (file.size > 2 * 1024 ** 3) {
      return Promise.reject(new PelagiaApiError(413, 'SQLite uploads are limited to 2 GiB; use server browsing for larger files.'));
    }
    if (typeof XMLHttpRequest === 'undefined') {
      return Promise.reject(new PelagiaApiError(0, 'Local archive upload is available only in a browser.'));
    }
    const safeName = filename.trim() || 'roi-archive.sqlite';
    const url = `${this.base}/registry/dataset/upload?filename=${encodeURIComponent(safeName)}`;
    return new Promise((resolve, reject) => {
      const request = new XMLHttpRequest();
      let settled = false;
      const finish = (callback: () => void) => {
        if (settled) return;
        settled = true;
        options.signal?.removeEventListener('abort', abort);
        callback();
      };
      const abort = () => request.abort();
      request.open('POST', url, true);
      // Do not send gateway/session cookies to a different API origin; this
      // client authenticates the mutation with its explicit bearer token.
      request.withCredentials = false;
      request.setRequestHeader('Content-Type', file.type || 'application/octet-stream');
      if (this.token) request.setRequestHeader('Authorization', `Bearer ${this.token}`);
      request.upload.onprogress = (event) => {
        if (event.lengthComputable) options.onProgress?.(event.loaded, event.total);
      };
      request.onload = () => finish(() => {
        let body: unknown = {};
        try { body = request.responseText ? JSON.parse(request.responseText) : {}; } catch { /* response below */ }
        if (request.status >= 200 && request.status < 300 && body && typeof body === 'object'
          && typeof (body as { path?: unknown }).path === 'string'
          && typeof (body as { size_bytes?: unknown }).size_bytes === 'number') {
          resolve(body as { path: string; size_bytes: number });
          return;
        }
        const detail = body && typeof body === 'object' ? (body as { detail?: unknown }).detail : undefined;
        reject(new PelagiaApiError(request.status || 0, typeof detail === 'string' ? detail : `Request failed (${request.status || 'network'}).`));
      });
      request.onerror = () => finish(() => reject(new PelagiaApiError(0, 'Local archive upload could not reach Pelagia.')));
      request.onabort = () => finish(() => reject(new DOMException('The archive upload was cancelled.', 'AbortError')));
      if (options.signal?.aborted) { abort(); return; }
      options.signal?.addEventListener('abort', abort, { once: true });
      request.send(file);
    });
  }

  /** Keep large artifact bodies as streams; callers choose a bounded destination. */
  exportArtifactResponse(id: string, signal?: AbortSignal): Promise<Response> {
    return this.response(`/exports/${encodeURIComponent(id)}/download`, { signal });
  }

  roiTrainingArchiveResponse(id: string, signal?: AbortSignal): Promise<Response> {
    return this.response(`/v2/roi-interchange/exports/${encodeURIComponent(id)}/download`, { signal });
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

  freezeObservations(input: Schema['FreezeObservationSelection'], signal?: AbortSignal): Promise<Schema['FrozenObservationSelection']> {
    return this.request('/v2/selections/observations', { method: 'POST', body: JSON.stringify(input), signal });
  }

  frozenSelection(id: string, signal?: AbortSignal): Promise<Schema['FrozenObservationSelection']> {
    return this.request(`/v2/selections/${encodeURIComponent(id)}`, { signal });
  }

  frozenSelections(afterId?: string, signal?: AbortSignal): Promise<Schema['FrozenObservationSelectionPage']> {
    const suffix = afterId ? `?after_id=${encodeURIComponent(afterId)}` : '';
    return this.request(`/v2/selections${suffix}`, { signal });
  }

  frozenSelectionItems(id: string, afterPosition?: number, signal?: AbortSignal): Promise<Schema['FrozenObservationSelectionItemPage']> {
    const query = new URLSearchParams({ limit: '20' });
    if (afterPosition !== undefined) query.set('after_position', String(afterPosition));
    return this.request(`/v2/selections/${encodeURIComponent(id)}/items?${query}`, { signal });
  }

  frozenGeometrySummary(id: string, signal?: AbortSignal): Promise<Schema['FrozenSelectionGeometrySummary']> {
    return this.request(`/v2/selections/${encodeURIComponent(id)}/geometry-summary`, { signal });
  }

  async frozenGeometryExport(id: string, signal?: AbortSignal): Promise<Blob> {
    return (await this.response(`/v2/selections/${encodeURIComponent(id)}/geometry-export`, { signal })).blob();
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

  /** A bounded PNG rendition of one stored source frame for Explorer. */
  async recipeProductImage(checkpointId: string, productKey: string, signal?: AbortSignal): Promise<Blob> {
    return (await this.response(`/v2/recipe-products/checkpoints/${encodeURIComponent(checkpointId)}/image?key=${encodeURIComponent(productKey)}`, { signal })).blob();
  }

  async framePreview(frameId: string, signal?: AbortSignal): Promise<Blob> {
    return (await this.response(`/frame/original?frame_id=${encodeURIComponent(frameId)}&format=png&preview_max_dim=1024`, { signal })).blob();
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
    return (await this.geometryExportResponse(id, signal)).blob();
  }

  geometryExportResponse(id: string, signal?: AbortSignal): Promise<Response> {
    return this.response(`/v2/generations/${encodeURIComponent(id)}/geometry-export`, { signal });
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
    return (await this.selectedGeometryExportResponse(id, selection, signal)).blob();
  }

  selectedGeometryExportResponse(id: string, selection: Schema['GeometrySelection'], signal?: AbortSignal): Promise<Response> {
    return this.response(`/v2/generations/${encodeURIComponent(id)}/geometry-export`, {
      method: 'POST', body: JSON.stringify(selection), signal,
    });
  }
}
