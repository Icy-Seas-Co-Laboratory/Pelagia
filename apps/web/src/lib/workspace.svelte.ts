import { PelagiaApiError, PelagiaClient, type Schema } from '@pelagia/api-client';
import { getContext, setContext } from 'svelte';
import { DEFAULT_API_SERVER, normalizeServerBase } from './connection-directory';

export type ConnectionState = 'unknown' | 'available' | 'incompatible' | 'unavailable';
export type Theme = 'system' | 'light' | 'dark';

export type Workspace = ReturnType<typeof createWorkspace>;

const CONNECTIONS_KEY = 'pelagia.connections.v1';
const SESSION_KEY = 'pelagia.session.v1';
const THEME_KEY = 'pelagia.theme.v1';
const INVERT_KEY = 'pelagia.image-invert.v1';

type SavedSession = { server: string; token: string };

function browser(): boolean {
	return typeof window !== 'undefined';
}

function savedConnections(): string[] {
	if (!browser()) return [];
	try {
		const stored = JSON.parse(localStorage.getItem(CONNECTIONS_KEY) ?? '[]');
		return Array.isArray(stored) ? stored.flatMap((item) => {
			const value = typeof item === 'string' ? normalizeServerBase(item) : null;
			return value ? [value] : [];
		}) : [];
	} catch {
		return [];
	}
}

function savedSession(): SavedSession | null {
	try {
		const saved: unknown = JSON.parse(sessionStorage.getItem(SESSION_KEY) ?? 'null');
		if (!saved || typeof saved !== 'object' || !('server' in saved) || !('token' in saved)) return null;
		if (typeof saved.server !== 'string' || normalizeServerBase(saved.server) !== saved.server || typeof saved.token !== 'string' || !saved.token) return null;
		return { server: saved.server, token: saved.token };
	} catch { return null; }
}

function persistSession(session: SavedSession | null): void {
	if (!browser()) return;
	try {
		if (session) sessionStorage.setItem(SESSION_KEY, JSON.stringify(session));
		else sessionStorage.removeItem(SESSION_KEY);
	} catch { /* The session can still run in memory if tab storage is unavailable. */ }
}

function createWorkspace(configuredServers: string[]) {
	const directory = new Set([DEFAULT_API_SERVER, ...configuredServers]);
	let servers = $state([...new Set([...directory, ...savedConnections()])]);
	let server = $state(DEFAULT_API_SERVER);
	let connection = $state<ConnectionState>('unknown');
	let token = $state<string | null>(null);
	let project = $state<Schema['Project'] | null>(null);
	let projects = $state<Schema['Project'][]>([]);
	let projectCreationRequired = $state(false);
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
		try { localStorage.setItem(CONNECTIONS_KEY, JSON.stringify(servers.filter((item) => !directory.has(item)))); }
		catch { /* Keep the server available in this workspace. */ }
	};

	const loadIdentity = async (signal: AbortSignal, expectedServer: string, sessionToken: string) => {
		const active = new PelagiaClient(expectedServer, sessionToken);
		const identity = await active.request<{ auth: { project_id: string | null }; projects: Schema['Project'][] }>('/auth/me', { signal, cache: 'no-store' });
		const projectCreationRequired = identity.auth.project_id === null;
		const currentProject = projectCreationRequired ? null : await active.project(signal);
		return { currentProject, projects: identity.projects, projectCreationRequired };
	};

	const commitIdentity = (sessionToken: string, identity: Awaited<ReturnType<typeof loadIdentity>>) => {
		token = sessionToken;
		project = identity.currentProject;
		projects = identity.projects;
		projectCreationRequired = identity.projectCreationRequired;
		connection = 'available';
		persistSession({ server, token: sessionToken });
	};

	const clearIdentity = () => {
		resetScope();
		persistSession(null);
		token = null;
		project = null;
		projects = [];
		projectCreationRequired = false;
	};

	async function restoreSession() {
		const saved = savedSession();
		if (!saved) {
			persistSession(null);
			return;
		}
		// Restore only against the server recorded with this token.
		server = saved.server;
		servers = [...new Set([...servers, server])];
		const expectedToken = token;
		const scope = aborter;
		const signal = AbortSignal.any([scope.signal, AbortSignal.timeout(5_000)]);
		try {
			const identity = await loadIdentity(signal, saved.server, saved.token);
			if (isCurrent(scope, saved.server, expectedToken)) commitIdentity(saved.token, identity);
		} catch (reason) {
			if (!isCurrent(scope, saved.server, expectedToken)) return;
			if (reason instanceof PelagiaApiError && [401, 403, 404].includes(reason.status)) {
				clearIdentity();
				return;
			}
			throw reason;
		}
	}

	const switchProject = async (projectKey: string) => {
		const active = client;
		if (!active) throw new Error('Sign in before switching projects.');
		const previousToken = token;
		resetScope();
		const scope = aborter;
		const expectedServer = server;
		const response = await active.request<{ token: string }>('/auth/switch-project', {
			method: 'POST', signal: scope.signal, redirect: 'error', body: JSON.stringify({ project_key: projectKey })
		});
		if (!isCurrent(scope, expectedServer, previousToken)) return;
		const identity = await loadIdentity(scope.signal, expectedServer, response.token);
		if (!isCurrent(scope, expectedServer, previousToken)) return;
		commitIdentity(response.token, identity);
	};

	const createProject = async (projectKey: string, projectName?: string) => {
		const active = client;
		if (!active) throw new Error('Sign in before creating a project.');
		const normalizedKey = projectKey.trim();
		if (!normalizedKey) throw new Error('Project key is required.');
		resetScope();
		const scope = aborter;
		const expectedServer = server;
		const expectedToken = token;
		const created = await active.request<{ project: Schema['Project'] }>('/projects', {
			method: 'POST', signal: scope.signal,
			body: JSON.stringify({ project_key: normalizedKey, ...(projectName?.trim() ? { project_name: projectName.trim() } : {}) })
		});
		if (!isCurrent(scope, expectedServer, expectedToken)) return;
		try {
			await switchProject(created.project.project_key);
		} catch (reason) {
			if (server === expectedServer && token === expectedToken) {
				projects = [...projects.filter((item) => item.project_key !== created.project.project_key), created.project];
				projectCreationRequired = true;
			}
			throw new Error(`Project ${created.project.project_key} was created, but it could not be opened. Retry Open ${created.project.project_name}.`, { cause: reason });
		}
	};

	return {
		get client(): PelagiaClient | null { return client; },
		get project(): Schema['Project'] | null { return project; },
		get projects(): Schema['Project'][] { return projects; },
		get projectCreationRequired(): boolean { return projectCreationRequired; },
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
			try {
				const value = localStorage.getItem(THEME_KEY);
				if (value === 'system' || value === 'light' || value === 'dark') theme = value;
				invertImages = localStorage.getItem(INVERT_KEY) === 'true';
			} catch { /* Start with the defaults if browser storage is unavailable. */ }
		},
		restoreSession,
		setServer(value: string) {
			const normalized = normalizeServerBase(value);
			if (!normalized) throw new Error('Use same-origin /api, HTTPS, or a loopback HTTP server.');
			clearIdentity();
			server = normalized;
			connection = 'unknown';
			servers = [...new Set([DEFAULT_API_SERVER, normalized, ...servers])];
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
				const [health, capabilities] = await Promise.all([
					fetch(`${expectedServer}/health`, { signal: AbortSignal.any([scope.signal, timeout.signal]), redirect: 'error' }),
					fetch(`${expectedServer}/v2/capabilities`, { signal: AbortSignal.any([scope.signal, timeout.signal]), redirect: 'error' })
				]);
				const capabilityBody: unknown = capabilities.ok ? await capabilities.json().catch(() => null) : null;
				const supportsRefinement = typeof capabilityBody === 'object' && capabilityBody !== null &&
					'version' in capabilityBody && capabilityBody.version === 2 &&
					'pipelines' in capabilityBody && Array.isArray(capabilityBody.pipelines) &&
					capabilityBody.pipelines.includes('versioned_roi_refinement.v1');
				if (isCurrent(scope, expectedServer)) {
					connection = !health.ok ? 'unavailable' : supportsRefinement ? 'available' : 'incompatible';
				}
			} catch {
				if (isCurrent(scope, expectedServer) && !scope.signal.aborted) connection = 'unavailable';
			} finally {
				window.clearTimeout(timer);
			}
		},
		async login(username: string, password: string, projectKey?: string) {
			const previousToken = token;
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
			if (!isCurrent(scope, expectedServer, previousToken)) return;
			const identity = await loadIdentity(scope.signal, expectedServer, body.token);
			if (!isCurrent(scope, expectedServer, previousToken)) return;
			commitIdentity(body.token, identity);
		},
		switchProject,
		createProject,
		async logout() {
			const active = client;
			clearIdentity();
			if (active) await active.request('/auth/logout', { method: 'POST', signal: AbortSignal.timeout(3_000) }).catch(() => undefined);
		}
	};
}

const workspaceContext = Symbol('pelagia-workspace');

/** Install one tab-local controller at the root layout boundary. */
export function setWorkspace(configuredServers: string[]): Workspace {
	const workspace = createWorkspace(configuredServers);
	setContext(workspaceContext, workspace);
	return workspace;
}

/** Read the controller installed by the root workspace layout. */
export function getWorkspace(): Workspace {
	const workspace = getContext<Workspace>(workspaceContext);
	if (!workspace) throw new Error('Pelagia workspace context is unavailable.');
	return workspace;
}
