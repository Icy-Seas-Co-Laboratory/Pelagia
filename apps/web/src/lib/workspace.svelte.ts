import { appPath } from '#lib/app-path';
import { PelagiaApiError, PelagiaClient, type Schema } from '@pelagia/api-client';
import { getContext, setContext } from 'svelte';
import { clearImportQueues } from './import/selection';
import { mergeServers, normalizeServerBase, serverFromAddress, type ServerEntry } from './connection-directory';

export type ConnectionState = 'unknown' | 'available' | 'incompatible' | 'unavailable';
export type Theme = 'system' | 'light' | 'dark';
export type TextSize = 'small' | 'medium' | 'large';
export type WorkspaceUser = { id: string; username: string; display_name: string | null; is_admin: boolean };
export type StoragePolicyOptions = {
	frame_encoding?: string; frame_quality?: number; small_roi_encoding?: string;
	large_roi_encoding?: string; large_roi_min_pixels?: number; roi_quality?: number; mask_encoding?: string;
};
export type ProjectCreationOptions = { description?: string; metadata?: Record<string, unknown>; storage_settings?: StoragePolicyOptions };

export type Workspace = ReturnType<typeof createWorkspace>;

const SESSION_KEY = 'pelagia.session.v1';
const THEME_KEY = 'pelagia.theme.v1';
const INVERT_KEY = 'pelagia.image-invert.v1';
const TEXT_SIZE_KEY = 'pelagia.text-size.v1';

type SavedSession = { server: string; token: string };

function browser(): boolean {
	return typeof window !== 'undefined';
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

function createWorkspace(directory: ServerEntry[]) {
	let servers = $state(directory);
	let server = $state((directory.find((entry) => entry.default) ?? directory[0]).url);
	let connections = $state<Record<string, ConnectionState>>({});
	let connection = $derived(connections[server] ?? 'unknown');
	let token = $state<string | null>(null);
	let project = $state<Schema['Project'] | null>(null);
	let projects = $state<Schema['Project'][]>([]);
	let canCreateProject = $state(false);
	let user = $state<WorkspaceUser | null>(null);
	let projectRole = $state<string | null>(null);
	let theme = $state<Theme>('system');
	let invertImages = $state(true);
	// This is display-only. It deliberately does not participate in any
	// scientific image, calibration, measurement, or processing state.
	let textSize = $state<TextSize>('medium');
	let jobSummary = $state<{queued: number; leased: number; working: number; paused: number} | null>(null);
	let jobStatus = $state<'checking' | 'current' | 'unavailable'>('checking');
	let aborter = new AbortController();
	let client = $derived(token ? new PelagiaClient(server, token) : null);

	const resetScope = () => {
		aborter.abort();
		jobSummary = null; jobStatus = 'checking';
		aborter = new AbortController();
	};
	const isCurrent = (scope: AbortController, expectedServer: string, expectedToken?: string | null) =>
		aborter === scope && server === expectedServer && (expectedToken === undefined || token === expectedToken);

	const loadIdentity = async (signal: AbortSignal, expectedServer: string, sessionToken: string) => {
		const active = new PelagiaClient(expectedServer, sessionToken);
		const identity = await active.request<{ auth: { user_id: string; username: string; project_id: string | null; role: string | null; is_admin: boolean }; user: WorkspaceUser | null; projects: Schema['Project'][] }>('/auth/me', { signal, cache: 'no-store' });
		const currentProject = identity.auth.project_id === null ? null : await active.project(signal);
		return { currentProject, projects: identity.projects, canCreateProject: identity.auth.is_admin, projectRole: identity.auth.role, user: { id: identity.auth.user_id, username: identity.auth.username, display_name: identity.user?.display_name ?? null, is_admin: identity.auth.is_admin } };
	};

	const commitIdentity = (sessionToken: string, identity: Awaited<ReturnType<typeof loadIdentity>>) => {
		token = sessionToken;
		project = identity.currentProject;
		projects = identity.projects;
		canCreateProject = identity.canCreateProject;
		user = identity.user;
		projectRole = identity.projectRole;
		connections[server] = 'available';
		persistSession({ server, token: sessionToken });
	};

	const clearIdentity = () => {
		resetScope();
		persistSession(null);
		token = null;
		project = null;
		projects = [];
		canCreateProject = false;
		user = null;
		projectRole = null;
	};

	async function restoreSession() {
		const saved = savedSession();
		if (!saved) {
			persistSession(null);
			return;
		}
		// Restore only against the server recorded with this token.
		server = saved.server;
		servers = mergeServers(servers, [serverFromAddress(server)]);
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

	const switchProject = async (projectKey: string | null) => {
		const active = client;
		if (!active) throw new Error('Sign in before switching projects.');
		const previousToken = token;
		resetScope();
		const scope = aborter;
		const expectedServer = server;
		const response = await active.request<{ token: string }>('/auth/switch-project', {
			method: 'POST', signal: scope.signal, redirect: 'error',
			body: JSON.stringify(projectKey === null ? { project_selection: true } : { project_key: projectKey })
		});
		if (!isCurrent(scope, expectedServer, previousToken)) return;
		const identity = await loadIdentity(scope.signal, expectedServer, response.token);
		if (!isCurrent(scope, expectedServer, previousToken)) return;
		commitIdentity(response.token, identity);
	};

	const createProject = async (projectKey: string, projectName?: string, options: ProjectCreationOptions = {}) => {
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
			body: JSON.stringify({ ...options, project_key: normalizedKey, ...(projectName?.trim() ? { project_name: projectName.trim() } : {}) })
		});
		if (!isCurrent(scope, expectedServer, expectedToken)) return;
		try {
			await switchProject(created.project.project_key);
		} catch (reason) {
			if (server === expectedServer && token === expectedToken) {
				projects = [...projects.filter((item) => item.project_key !== created.project.project_key), created.project];
			}
			throw new Error(`Project ${created.project.project_key} was created, but it could not be opened. Retry Open ${created.project.project_name}.`, { cause: reason });
		}
	};

	return {
		get client(): PelagiaClient | null { return client; },
		get project(): Schema['Project'] | null { return project; },
		get projects(): Schema['Project'][] { return projects; },
		get canCreateProject(): boolean { return canCreateProject; },
		get user(): WorkspaceUser | null { return user; },
		get canAdminSystem(): boolean { return user?.is_admin === true; },
		get canManageProject(): boolean { return !!project && (user?.is_admin === true || projectRole === 'admin' || projectRole === 'manager'); },
		get server(): string { return server; },
		get servers(): ServerEntry[] { return servers; },
		get connection(): ConnectionState { return connection; },
		serverStatus(url: string): ConnectionState { return connections[url] ?? 'unknown'; },
		get signal(): AbortSignal { return aborter.signal; },
		get theme(): Theme { return theme; },
		get textSize(): TextSize { return textSize; },
		get jobSummary() { return jobSummary; },
		get jobStatus() { return jobStatus; },
		updateJobSummary(value: {queued?: number; leased?: number; working?: number; paused?: number} | null, status: 'checking' | 'current' | 'unavailable') {
			jobSummary = value ? {queued: value.queued ?? 0, leased: value.leased ?? 0, working: value.working ?? 0, paused: value.paused ?? 0} : null; jobStatus = status;
		},
		get invertImages(): boolean { return invertImages; },
		setImageInversion(value: boolean) {
			invertImages = value;
			if (browser()) localStorage.setItem(INVERT_KEY, String(value));
		},
		setTheme(value: Theme) {
			theme = value;
			if (browser()) localStorage.setItem(THEME_KEY, value);
		},
		setTextSize(value: TextSize) {
			textSize = value;
			if (browser()) localStorage.setItem(TEXT_SIZE_KEY, value);
		},
		loadTheme() {
			if (!browser()) return;
			try {
				const value = localStorage.getItem(THEME_KEY);
				if (value === 'system' || value === 'light' || value === 'dark') theme = value;
				// Missing storage means this is a new preference; preserve an explicit
				// prior "false" choice for existing users.
				invertImages = localStorage.getItem(INVERT_KEY) !== 'false';
				const savedTextSize = localStorage.getItem(TEXT_SIZE_KEY);
				if (savedTextSize === 'small' || savedTextSize === 'medium' || savedTextSize === 'large') textSize = savedTextSize;
			} catch { /* Start with the defaults if browser storage is unavailable. */ }
		},
		restoreSession,
		clearSession: clearIdentity,
		setServer(url: string) {
			if (url === server || !servers.some((entry) => entry.url === url)) return;
			clearIdentity();
			server = url;
		},
		async addServer(entry: ServerEntry, signal: AbortSignal) {
			const response = await fetch(appPath('/servers'), {
				method: 'POST', signal,
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify(entry)
			});
			if (!response.ok) {
				const body = await response.json().catch(() => null);
				throw new Error(body?.message ?? 'Unable to add the server.');
			}
			const added: ServerEntry = await response.json();
			servers = mergeServers(servers, [added]);
			return added.url;
		},
		async checkConnection(url: string, scope: AbortSignal) {
			connections[url] = 'unknown';
			const options: RequestInit = {
				signal: AbortSignal.any([scope, AbortSignal.timeout(3_000)]),
				// The same-origin gateway requires its private session even before
				// API login. Cookies are still omitted for external server probes.
				redirect: 'error', credentials: url === '/api' ? 'same-origin' : 'omit', cache: 'no-store', referrerPolicy: 'no-referrer'
			};
			try {
				const [health, capabilities] = await Promise.all([
					fetch(`${url}/health`, options),
					fetch(`${url}/v2/capabilities`, options)
				]);
				const capabilityBody: unknown = capabilities.ok ? await capabilities.json().catch(() => null) : null;
				const supportsRefinement = typeof capabilityBody === 'object' && capabilityBody !== null &&
					'version' in capabilityBody && capabilityBody.version === 2 &&
					'pipelines' in capabilityBody && Array.isArray(capabilityBody.pipelines) &&
					capabilityBody.pipelines.includes('versioned_roi_refinement.v1');
				if (!scope.aborted && !token) {
					connections[url] = !health.ok ? 'unavailable' : supportsRefinement ? 'available' : 'incompatible';
				}
			} catch {
				if (!scope.aborted && !token) connections[url] = 'unavailable';
			}
		},
		async login(username: string, password: string) {
			const previousToken = token;
			resetScope();
			const scope = aborter;
			const expectedServer = server;
			const response = await fetch(`${expectedServer}/auth/login`, {
				method: 'POST', signal: scope.signal, redirect: 'error',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ username, password, project_selection: true })
			});
			const body = await response.json().catch(() => ({}));
			if (!response.ok || typeof body.token !== 'string') throw new PelagiaApiError(response.status, body.detail ?? 'Login failed.');
			if (!isCurrent(scope, expectedServer, previousToken)) return;
			const identity = await loadIdentity(scope.signal, expectedServer, body.token);
			if (!isCurrent(scope, expectedServer, previousToken)) return;
			commitIdentity(body.token, identity);
		},
		switchProject,
		updateProjectAvailability(updated: Schema['Project'] & { is_active: boolean }) {
			const index = projects.findIndex((item) => item.id === updated.id);
			if (!updated.is_active) projects = projects.filter((item) => item.id !== updated.id);
			else if (index < 0) projects = [...projects, updated].sort((left, right) => left.project_key.localeCompare(right.project_key));
			else projects = projects.map((item) => item.id === updated.id ? updated : item);
		},
		createProject,
		async logout() {
			const active = client;
			if (user) clearImportQueues(server, user.id);
			clearIdentity();
			if (active) await active.request('/auth/logout', { method: 'POST', signal: AbortSignal.timeout(3_000) }).catch(() => undefined);
		}
	};
}

const workspaceContext = Symbol('pelagia-workspace');

/** Install one tab-local controller at the root layout boundary. */
export function setWorkspace(configuredServers: ServerEntry[]): Workspace {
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
