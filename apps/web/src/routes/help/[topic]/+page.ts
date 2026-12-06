import { error } from '@sveltejs/kit';
import { helpTopic, helpMarkdown } from '#lib/help/topics';

export function load({ params }: { params: { topic: string } }) {
	const topic = helpTopic(params.topic), markdown = helpMarkdown(params.topic);
	if (!topic || !markdown) error(404, 'Help guide not found.');
	return { topic, markdown };
}
