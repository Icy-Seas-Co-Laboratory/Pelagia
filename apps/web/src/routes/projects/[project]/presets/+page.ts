import { appPath } from '#lib/app-path';
import { redirect } from '@sveltejs/kit';

/** Presets are a Process data view; retain the historical route as a link target. */
export function load({ params }: { params: { project: string } }): never {
	redirect(307, appPath(`/projects/${encodeURIComponent(params.project)}/process?browse=presets`));
}
