/** Tab-local RAM artifacts. Scientific definitions use the explicit save API. */
const sessions = new WeakMap<object, Map<string, unknown>>();
const watchedSignals = new WeakMap<AbortSignal, Set<object>>();

export function readExplorerRamState<T>(client: object, scope: string): T | undefined {
	if (typeof window === 'undefined') return undefined;
	return sessions.get(client)?.get(scope) as T | undefined;
}

export function saveExplorerRamState<T>(client: object, scope: string, signal: AbortSignal, value: T): void {
	if (typeof window === 'undefined' || signal.aborted) return;
	let state = sessions.get(client);
	if (!state) { state = new Map(); sessions.set(client, state); }
	state.set(scope, value);
	let owners = watchedSignals.get(signal);
	if (!owners) {
		owners = new Set();
		watchedSignals.set(signal, owners);
		signal.addEventListener('abort', () => {
			for (const owner of watchedSignals.get(signal) ?? []) sessions.delete(owner);
			watchedSignals.delete(signal);
		}, { once: true });
	}
	owners.add(client);
}
