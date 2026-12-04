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
