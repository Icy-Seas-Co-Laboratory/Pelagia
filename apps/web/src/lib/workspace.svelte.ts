import { PelagiaApiError, PelagiaClient, type Schema } from '@pelagia/api-client';
import { getContext, setContext } from 'svelte';

export type ConnectionState = 'unknown' | 'available' | 'unavailable';
export type Theme = 'system' | 'light' | 'dark';

export type Workspace = ReturnType<typeof createWorkspace>;

const CONNECTIONS_KEY = 'pelagia.connections.v1';
const THEME_KEY = 'pelagia.theme.v1';
const INVERT_KEY = 'pelagia.image-invert.v1';
const defaultServer = '/api';

function browser(): boolean {
	return typeof window !== 'undefined';
}

function validServer(value: string): boolean {
	if (value === defaultServer) return true;
	try {
		const url = new URL(value);
		if (url.username || url.password || url.search || url.hash) return false;
		return url.protocol === 'https:' ||
			(url.protocol === 'http:' && (url.hostname === 'localhost' || url.hostname === '127.0.0.1' || url.hostname === '[::1]'));
	} catch {
		return false;
	}
}

function savedConnections(): string[] {
	const configured = String(import.meta.env.PUBLIC_PELAGIA_SERVERS ?? '')
		.split(',').map((item) => item.trim()).filter(validServer);
	if (!browser()) return [...new Set([defaultServer, ...configured])];
	try {
		const stored = JSON.parse(localStorage.getItem(CONNECTIONS_KEY) ?? '[]');
		const values = Array.isArray(stored) ? stored.filter((item): item is string => typeof item === 'string' && validServer(item)) : [];
		return [...new Set([defaultServer, ...configured, ...values])];
	} catch {
		return [...new Set([defaultServer, ...configured])];
	}
}

function createWorkspace() {
	let servers = $state(savedConnections());
	let server = $state(defaultServer);
	let connection = $state<ConnectionState>('unknown');
	let token = $state<string | null>(null);
	let project = $state<Schema['Project'] | null>(null);
	let projects = $state<Schema['Project'][]>([]);
	let theme = $state<Theme>('system');
	let invertImages = $state(false);
	let aborter = new AbortController();
	let client = $derived(token ? new PelagiaClient(server, token) : null);

	const resetScope = () => {
		aborter.abort();
		aborter = new AbortController();
	};
	const isCurrent = (scope: AbortController, expectedServer: string, expectedToken?: string | null) =>
		aborter === scope && server === expectedServer && (expectedToken === undefined || token === expectedToken);

	const persist = () => {
		if (!browser()) return;
		localStorage.setItem(CONNECTIONS_KEY, JSON.stringify(servers.filter((item) => item !== defaultServer)));
	};

	return {
		get client(): PelagiaClient | null { return client; },
		get project(): Schema['Project'] | null { return project; },
		get projects(): Schema['Project'][] { return projects; },
		get server(): string { return server; },
		get servers(): string[] { return servers; },
		get connection(): ConnectionState { return connection; },
		get signal(): AbortSignal { return aborter.signal; },
		get theme(): Theme { return theme; },
		get invertImages(): boolean { return invertImages; },
		setImageInversion(value: boolean) {
			invertImages = value;
			if (browser()) localStorage.setItem(INVERT_KEY, String(value));
		},
		setTheme(value: Theme) {
			theme = value;
			if (browser()) localStorage.setItem(THEME_KEY, value);
		},
		loadTheme() {
			if (!browser()) return;
			const value = localStorage.getItem(THEME_KEY);
			if (value === 'system' || value === 'light' || value === 'dark') theme = value;
			invertImages = localStorage.getItem(INVERT_KEY) === 'true';
		},
		setServer(value: string) {
			const normalized = value.trim().replace(/\/+$/, '') || defaultServer;
			if (!validServer(normalized)) throw new Error('Use same-origin /api, HTTPS, or a loopback HTTP server.');
			resetScope();
			server = normalized;
			connection = 'unknown';
			token = null;
			project = null;
			projects = [];
			servers = [...new Set([defaultServer, normalized, ...servers])];
			persist();
		},
		async checkConnection() {
			if (!browser()) return;
			const scope = aborter;
			const expectedServer = server;
			connection = 'unknown';
			const timeout = new AbortController();
			const timer = window.setTimeout(() => timeout.abort(), 3_000);
			try {
				const response = await fetch(`${expectedServer}/health`, {
					signal: AbortSignal.any([scope.signal, timeout.signal]), redirect: 'error'
				});
				if (isCurrent(scope, expectedServer)) connection = response.ok ? 'available' : 'unavailable';
			} catch {
				if (isCurrent(scope, expectedServer) && !scope.signal.aborted) connection = 'unavailable';
			} finally {
				window.clearTimeout(timer);
			}
		},
		async login(username: string, password: string, projectKey?: string) {
			resetScope();
			const scope = aborter;
			const expectedServer = server;
			const response = await fetch(`${expectedServer}/auth/login`, {
				method: 'POST', signal: scope.signal, redirect: 'error',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ username, password, ...(projectKey?.trim() ? { project_key: projectKey.trim() } : {}) })
			});
			const body = await response.json().catch(() => ({}));
			if (!response.ok || typeof body.token !== 'string') throw new PelagiaApiError(response.status, body.detail ?? 'Login failed.');
			if (!isCurrent(scope, expectedServer)) return;
			token = body.token;
			await this.refreshIdentity(scope, expectedServer, body.token);
		},
		async refreshIdentity(scope = aborter, expectedServer = server, expectedToken = token) {
			const active = client;
			if (!active) return;
			const [identity, currentProject] = await Promise.all([
				active.request<{ projects: Schema['Project'][] }>('/auth/me', { signal: scope.signal }),
				active.project(scope.signal)
			]);
			if (!isCurrent(scope, expectedServer, expectedToken)) return;
			project = currentProject;
			projects = identity.projects;
			connection = 'available';
		},
		async switchProject(projectKey: string) {
			const active = client;
			if (!active) throw new Error('Sign in before switching projects.');
			resetScope();
			const scope = aborter;
			const expectedServer = server;
			const response = await active.request<{ token: string }>('/auth/switch-project', {
				method: 'POST', signal: scope.signal, redirect: 'error', body: JSON.stringify({ project_key: projectKey })
			});
			if (!isCurrent(scope, expectedServer)) return;
			token = response.token;
			await this.refreshIdentity(scope, expectedServer, response.token);
		},
		async logout() {
			const active = client;
			resetScope();
			token = null;
			project = null;
			projects = [];
			if (active) await active.request('/auth/logout', { method: 'POST', signal: AbortSignal.timeout(3_000) }).catch(() => undefined);
		}
	};
}

const workspaceContext = Symbol('pelagia-workspace');

/** Install one tab-local controller at the root layout boundary. */
export function setWorkspace(): Workspace {
	const workspace = createWorkspace();
	setContext(workspaceContext, workspace);
	return workspace;
}

/** Read the controller installed by the root workspace layout. */
export function getWorkspace(): Workspace {
	const workspace = getContext<Workspace>(workspaceContext);
	if (!workspace) throw new Error('Pelagia workspace context is unavailable.');
	return workspace;
}
