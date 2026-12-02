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

  async request<T>(path: `/${string}`, init: RequestInit = {}): Promise<T> {
    const headers = new Headers(init.headers);
    if (this.token) headers.set('Authorization', `Bearer ${this.token}`);
    if (init.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
    const response = await this.transport(`${this.base}${path}`, { ...init, headers, redirect: 'error' });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      const message = typeof body.detail === 'string' ? body.detail : `Request failed (${response.status}).`;
      throw new PelagiaApiError(response.status, message);
    }
    return response.json() as Promise<T>;
  }

  async image(path: `/${string}`, signal?: AbortSignal): Promise<Blob> {
    const headers = new Headers();
    if (this.token) headers.set('Authorization', `Bearer ${this.token}`);
    const response = await this.transport(`${this.base}${path}`, { headers, signal, redirect: 'error' });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new PelagiaApiError(response.status, typeof body.detail === 'string' ? body.detail : `Request failed (${response.status}).`);
    }
    return response.blob();
  }

  capabilities(signal?: AbortSignal): Promise<Schema['Capabilities']> {
    return this.request('/v2/capabilities', { signal });
  }

  project(signal?: AbortSignal): Promise<Schema['Project']> {
    return this.request('/v2/projects/current', { signal });
  }

  assets(afterId?: string, signal?: AbortSignal): Promise<Schema['AssetPage']> {
    const path = afterId ? `/v2/assets?after_id=${encodeURIComponent(afterId)}` as const : '/v2/assets';
    return this.request(path, { signal });
  }

  submit(input: Schema['SubmitRun'], signal?: AbortSignal): Promise<Schema['RunAccepted']> {
    return this.request('/v2/processing-runs', { method: 'POST', body: JSON.stringify(input), signal });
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

  observationImage(id: string, kind: 'roi' | 'mask' = 'roi', signal?: AbortSignal): Promise<Blob> {
    return this.image(`/v2/observations/${encodeURIComponent(id)}/image?kind=${kind}`, signal);
  }
}
