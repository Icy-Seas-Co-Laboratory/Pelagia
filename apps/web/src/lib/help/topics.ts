export const helpTopics = [
	{ id: 'getting-started', title: 'Get started', summary: 'Import imagery, process it into ROIs, review results, then export.', keywords: 'workflow first project video start' },
	{ id: 'concepts', title: 'Projects, images and ROIs', summary: 'An ROI is a cropped observation; a collection groups observations without duplicating their images.', keywords: 'glossary asset frame collection run generation preset' },
	{ id: 'imports-and-collections', title: 'Import imagery and ROI collections', summary: 'Add original imagery for processing, or import already-refined ROI archives as collections.', keywords: 'video avi sqlite archive oracle builder dataset files' },
	{ id: 'processing', title: 'Complete image processing', summary: 'Check recorded stages, choose a preset and preview the work before queuing it.', keywords: 'missing queued failed retry steps worker preset' },
	{ id: 'oracle-recovery', title: 'Recover Oracle Builder work', summary: 'Understand dependency waits, automatic recovery and project-wide retry.', keywords: 'oracle unavailable connection refused worker retry failed queue polling' },
	{ id: 'administration', title: 'Manage projects, workers, and Oracle Builder', summary: 'Manage project availability, check disk space, and configure workers and Oracle Builder.', keywords: 'administration project storage disk activate deactivate archive settings worker start stop drain oracle url token credentials' },
	{ id: 'production-results', title: 'Choose Production results', summary: 'Production selects a completed result per source asset; earlier results remain available.', keywords: 'preferred generation retained latest compare run' },
	{ id: 'annotation', title: 'Review and annotate ROIs', summary: 'Focus an ROI to inspect it; select ROIs to apply a batch action.', keywords: 'selection label verify flag reject tags registry taxonomy' },
	{ id: 'ml-evidence', title: 'Understand model evidence', summary: 'Classifier confidence and prototype similarity are different scores; neither changes human labels.', keywords: 'ML neural network probability disagreement embedding model inference' },
	{ id: 'thresholding', title: 'Choose a threshold method', summary: 'Thresholding changes which pixels are foreground. Compare representative frames before saving.', keywords: 'otsu canny segmentation binary mask threshold background' },
	{ id: 'heuristic-refinement', title: 'Choose an ROI refinement method', summary: 'Refinement changes object boundaries and measurements. Inspect masks as well as images.', keywords: 'heuristic v2 v2b contour algorithm stability area' },
	{ id: 'storage-codecs', title: 'Frame and ROI storage', summary: 'Frame codecs are configurable. New ROI images and masks share a lossless Zstd object.', keywords: 'jpeg jpg png zstd webp raw quality compression storage' },
	{ id: 'project-finalization', title: 'Finalize a project', summary: 'Finalize after imagery processing. In Review, use stored UMAP coordinates and HDBSCAN clusters to filter eligible ROIs.', keywords: 'freeze thaw unfinalize PCA projection neighbors graph UMAP HDBSCAN cluster noise' },
	{ id: 'project-configuration', title: 'Configure a project', summary: 'Manage vocabularies, collections, future storage defaults and postprocessing settings from the project gear.', keywords: 'settings codecs vocabulary terminology permissions' },
	{ id: 'exports', title: 'Export results and training data', summary: 'Choose the exact ROI population, check validation requirements, then download the completed artifact.', keywords: 'training dataset sqlite oracle builder archive download verified' },
	{ id: 'keyboard-shortcuts', title: 'Keyboard and selection shortcuts', summary: 'Keyboard focus, image inspection and batch selection are separate controls.', keywords: 'space enter escape shift arrows shortcuts labels' },
] as const;

export type HelpTopicId = typeof helpTopics[number]['id'];
export type HelpTopic = typeof helpTopics[number];
export function helpTopic(id: string): HelpTopic | undefined { return helpTopics.find((topic) => topic.id === id); }

// Authored repository Markdown is bundled with the app, so help needs no data
// service and never fetches user-provided HTML or arbitrary filesystem paths.
const sources = import.meta.glob('../../../../../docs/v2/help/*.md', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
export function helpMarkdown(id: string): string | undefined {
	if (!helpTopic(id)) return undefined;
	return Object.entries(sources).find(([path]) => path.endsWith(`/${id}.md`))?.[1];
}
export function helpBody(markdown: string): string { return markdown.replace(/^#\s+[^\n]+\n+/, ''); }

export function openHelp(topic: HelpTopicId, trigger?: HTMLElement): void {
	window.dispatchEvent(new CustomEvent('pelagia:open-help', { detail: { topic, trigger } }));
}
