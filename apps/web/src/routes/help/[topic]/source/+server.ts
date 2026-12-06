import { error } from '@sveltejs/kit';
import { helpTopic, helpMarkdown } from '#lib/help/topics';

export function GET({ params }: { params: { topic: string } }) {
	const topic = helpTopic(params.topic), markdown = helpMarkdown(params.topic);
	if (!topic || !markdown) error(404, 'Help guide not found.');
	return new Response(markdown, { headers: { 'Content-Type': 'text/markdown; charset=utf-8', 'Content-Disposition': `inline; filename="${topic.id}.md"`, 'X-Content-Type-Options': 'nosniff' } });
}
