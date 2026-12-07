import { expect, test } from '@playwright/test';
import { PelagiaApiError, PelagiaClient } from '@pelagia/api-client';

test('API client reports FastAPI validation paths without request values', async () => {
	const transport = (async () => new Response(JSON.stringify({
		detail: [{
			loc: ['body', 'settings', 'preprocessing', 'flatfield_profile'],
			msg: 'Field required',
			input: 'private correction artifact path',
		}],
	}), { status: 422, headers: { 'Content-Type': 'application/json' } })) as typeof fetch;
	const client = new PelagiaClient('https://pelagia.invalid', undefined, transport);

	try {
		await client.request('/v2/explorer/preview');
		throw new Error('The fake validation response must fail.');
	} catch (error) {
		expect(error).toBeInstanceOf(PelagiaApiError);
		const apiError = error as PelagiaApiError;
		expect(apiError.status).toBe(422);
		expect(apiError.message).toBe('settings.preprocessing.flatfield_profile: Field required');
		expect(apiError.message).not.toContain('private correction artifact path');
	}
});

test('API client preserves explicit API error details', async () => {
	const transport = (async () => new Response(JSON.stringify({ detail: 'Preview session is no longer available.' }), {
		status: 422,
		headers: { 'Content-Type': 'application/json' },
	})) as typeof fetch;
	const client = new PelagiaClient('https://pelagia.invalid', undefined, transport);

	await expect(client.request('/v2/explorer/preview')).rejects.toMatchObject({
		status: 422,
		message: 'Preview session is no longer available.',
	});
});

test('ROI archive upload uses bearer authentication, reports progress, and omits gateway cookies', async () => {
	const original = globalThis.XMLHttpRequest;
	class UploadRequest {
		static instance: UploadRequest | null = null;
		status = 201;
		responseText = JSON.stringify({ path: '/server/import/registry-uploads/scoped/archive.sqlite', size_bytes: 24 });
		withCredentials = true;
		upload: { onprogress: ((event: ProgressEvent) => void) | null } = { onprogress: null };
		onload: ((event: Event) => void) | null = null;
		onerror: ((event: Event) => void) | null = null;
		onabort: ((event: Event) => void) | null = null;
		readonly headers = new Map<string, string>();
		url = '';
		body: Document | XMLHttpRequestBodyInit | null = null;
		constructor() { UploadRequest.instance = this; }
		open(_method: string, url: string) { this.url = url; }
		setRequestHeader(name: string, value: string) { this.headers.set(name, value); }
		send(body: Document | XMLHttpRequestBodyInit | null) {
			this.body = body;
			queueMicrotask(() => {
				this.upload.onprogress?.({ lengthComputable: true, loaded: 12, total: 24 } as ProgressEvent);
				this.onload?.(new Event('load'));
			});
		}
		abort() { this.onabort?.(new Event('abort')); }
	}
	globalThis.XMLHttpRequest = UploadRequest as unknown as typeof XMLHttpRequest;
	try {
		const progress: [number, number][] = [];
		const client = new PelagiaClient('https://pelagia.invalid/', 'session-token');
		await expect(client.uploadRoiArchive(new Blob(['sqlite archive']), 'archive.sqlite', {
			onProgress: (loaded, total) => progress.push([loaded, total]),
		})).resolves.toEqual({ path: '/server/import/registry-uploads/scoped/archive.sqlite', size_bytes: 24 });
		const request = UploadRequest.instance!;
		expect(request.url).toBe('https://pelagia.invalid/registry/dataset/upload?filename=archive.sqlite');
		expect(request.headers.get('Authorization')).toBe('Bearer session-token');
		expect(request.withCredentials).toBe(false);
		expect(progress).toEqual([[12, 24]]);
	} finally { globalThis.XMLHttpRequest = original; }
});

test('ROI archive upload honors cancellation before a partial upload can be retained', async () => {
	const original = globalThis.XMLHttpRequest;
	class PendingUpload {
		static instance: PendingUpload | null = null;
		status = 0; responseText = ''; withCredentials = false;
		upload = { onprogress: null as ((event: ProgressEvent) => void) | null };
		onload: ((event: Event) => void) | null = null; onerror: ((event: Event) => void) | null = null; onabort: ((event: Event) => void) | null = null;
		constructor() { PendingUpload.instance = this; }
		open() {} setRequestHeader() {} send() {} abort() { this.onabort?.(new Event('abort')); }
	}
	globalThis.XMLHttpRequest = PendingUpload as unknown as typeof XMLHttpRequest;
	try {
		const controller = new AbortController();
		const request = new PelagiaClient('https://pelagia.invalid', 'session-token').uploadRoiArchive(new Blob(['sqlite archive']), 'archive.sqlite', { signal: controller.signal });
		controller.abort();
		await expect(request).rejects.toMatchObject({ name: 'AbortError' });
		expect(PendingUpload.instance).not.toBeNull();
	} finally { globalThis.XMLHttpRequest = original; }
});
