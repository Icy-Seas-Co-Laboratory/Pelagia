import { appPath } from '#lib/app-path';

/** Restricted, escaped Markdown adapted from PelagiaView's help renderer.
 * Raw HTML, images, arbitrary URL schemes and embedded scripts are never used.
 */
function escape(value: string): string {
	return value.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;').replaceAll("'", '&#39;');
}
function href(value: string): string | null {
	if (/^#[a-zA-Z0-9_-]+$/.test(value) || /^\/help(?:\/[a-z0-9-]+)?(?:#[a-zA-Z0-9_-]+)?$/.test(value)) return value;
	const relative = /^(?:\.\/)?([a-z0-9-]+)\.md(#[a-zA-Z0-9_-]+)?$/.exec(value);
	if (relative) return appPath(`/help/${relative[1]}${relative[2] ?? ''}`);
	try { const url = new URL(value); return url.protocol === 'https:' ? url.href : null; } catch { return null; }
}
function inline(value: string): string {
	const pattern = /`([^`]+)`|\[([^\]]+)\]\(([^\s)]+)\)|\*\*([^*]+)\*\*|\*([^*]+)\*/g;
	let output = '', last = 0;
	for (const match of value.matchAll(pattern)) {
		output += escape(value.slice(last, match.index));
		if (match[1] !== undefined) output += `<code>${escape(match[1])}</code>`;
		else if (match[2] !== undefined) {
			const target = href(match[3]);
			const topic = target && /^\/help\/([a-z0-9-]+)(?:#.*)?$/.exec(target)?.[1];
			output += target ? `<a href="${escape(target)}"${topic ? ` data-help-topic="${escape(topic)}"` : ''}${target.startsWith('https:') ? ' target="_blank" rel="noopener noreferrer"' : ''}>${escape(match[2])}</a>` : escape(match[0]);
		} else if (match[4] !== undefined) output += `<strong>${inline(match[4])}</strong>`;
		else output += `<em>${inline(match[5])}</em>`;
		last = (match.index ?? 0) + match[0].length;
	}
	return output + escape(value.slice(last));
}

export function markdownToHtml(markdown: string): string {
	const lines = markdown.replaceAll('\r\n', '\n').split('\n');
	const output: string[] = [], headings = new Map<string, number>();
	const cells = (line: string) => line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((cell) => cell.trim());
	for (let index = 0; index < lines.length;) {
		const line = lines[index].trim();
		if (!line) { index++; continue; }
		if (line.startsWith('```')) {
			const code = []; index++;
			while (index < lines.length && !lines[index].trim().startsWith('```')) code.push(lines[index++]);
			if (index < lines.length) index++;
			output.push(`<pre><code>${escape(code.join('\n'))}</code></pre>`); continue;
		}
		const heading = /^(#{1,4})\s+(.+)$/.exec(line);
		if (heading) {
			const slug = heading[2].toLowerCase().replace(/[^a-z0-9\s-]/g, '').trim().replace(/\s+/g, '-') || 'section';
			const count = headings.get(slug) ?? 0; headings.set(slug, count + 1);
			output.push(`<h${heading[1].length} id="${slug}${count ? `-${count + 1}` : ''}">${inline(heading[2])}</h${heading[1].length}>`); index++; continue;
		}
		if (line.includes('|') && index + 1 < lines.length && cells(lines[index + 1]).every((cell) => /^:?-{3,}:?$/.test(cell))) {
			const header = cells(line); index += 2; const rows = [];
			while (index < lines.length && lines[index].includes('|') && lines[index].trim()) rows.push(cells(lines[index++]));
			output.push(`<div class="help-table" role="region" aria-label="Scrollable reference table" tabindex="0" title="Scroll horizontally to read all columns"><table><thead><tr>${header.map((cell) => `<th scope="col">${inline(cell)}</th>`).join('')}</tr></thead><tbody>${rows.map((row) => `<tr>${header.map((_, i) => `<td>${inline(row[i] ?? '')}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`); continue;
		}
		const bullet = /^(?:[-*]\s+|\d+\.\s+)/.exec(line);
		if (bullet) {
			const ordered = /^\d/.test(line), tag = ordered ? 'ol' : 'ul', items = [];
			while (index < lines.length) {
				const item = (ordered ? /^\s*\d+\.\s+(.+)$/ : /^\s*[-*]\s+(.+)$/).exec(lines[index]);
				if (!item) break;
				items.push(`<li>${inline(item[1])}</li>`); index++;
			}
			output.push(`<${tag}>${items.join('')}</${tag}>`); continue;
		}
		if (line.startsWith('> ')) {
			const note = [];
			while (index < lines.length && lines[index].trim().startsWith('> ')) note.push(lines[index++].trim().slice(2));
			output.push(`<blockquote>${inline(note.join(' '))}</blockquote>`); continue;
		}
		const paragraph = [line]; index++;
		while (index < lines.length && lines[index].trim() && !/^(?:#{1,4}\s|[-*]\s|\d+\.\s|```|>\s)/.test(lines[index].trim()) && !(lines[index].includes('|') && index + 1 < lines.length && cells(lines[index + 1]).every((cell) => /^:?-{3,}:?$/.test(cell)))) paragraph.push(lines[index++].trim());
		output.push(`<p>${inline(paragraph.join(' '))}</p>`);
	}
	return output.join('\n');
}
