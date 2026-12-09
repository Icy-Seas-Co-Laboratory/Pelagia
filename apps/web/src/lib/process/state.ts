import { newRequestId } from '@pelagia/desktop-ui/request-id';

const tabKey = 'pelagia.process.tab.v1';

function tabId(): string {
	const active = session();
	const saved = active?.getItem(tabKey);
	if (saved) return saved;
	const identifier = newRequestId();
	active?.setItem(tabKey, identifier);
	return identifier;
}

const basketKey = (scope: string) => `pelagia.process.basket.v1.${tabId()}.${scope}`;
const requestKey = (scope: string, policy: string, assetIds: string[], planDigest: string) =>
	`pelagia.process.request.v2.${tabId()}.${scope}.${policy}.${[...assetIds].sort().join(',')}.${planDigest}`;

function session(): Storage | null {
	return typeof window === 'undefined' ? null : window.sessionStorage;
}

export function loadBasket(scope: string): string[] {
	try {
		const saved = JSON.parse(session()?.getItem(basketKey(scope)) ?? '[]');
		return Array.isArray(saved)
			? [...new Set(saved.filter((value): value is string => typeof value === 'string'))]
			: [];
	} catch {
		return [];
	}
}

export function saveBasket(scope: string, assetIds: string[]): void {
	try { session()?.setItem(basketKey(scope), JSON.stringify(assetIds)); }
	catch { /* Keep the current in-memory selection if browser storage is full. */ }
}

export function clearBasket(scope: string): void {
	session()?.removeItem(basketKey(scope));
}

export function requestIdFor(scope: string, policy: string, assetIds: string[], planDigest: string): string {
	const key = requestKey(scope, policy, assetIds, planDigest);
	const saved = session()?.getItem(key);
	if (saved) return saved;
	const identifier = newRequestId();
	session()?.setItem(key, identifier);
	return identifier;
}

export function clearRequestId(scope: string, policy: string, assetIds: string[], planDigest: string): void {
	session()?.removeItem(requestKey(scope, policy, assetIds, planDigest));
}
