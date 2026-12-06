import { expect, test } from '@playwright/test';
import { markdownToHtml } from '../src/lib/help/markdown';

test('help Markdown escapes HTML and rejects executable or external non-HTTPS links', () => {
	const html = markdownToHtml('<script>alert("x")</script>\n\n[unsafe](javascript:alert) [data](data:text/html) [file](file:///tmp/x) [protocol](//example.com)\n\n`<img onerror=x>`');
	expect(html).not.toContain('<script');
	expect(html).not.toContain('<img');
	expect(html).not.toContain('<a ');
	expect(html).toContain('&lt;script&gt;');
	expect(html).toContain('<code>&lt;img onerror=x&gt;</code>');
});

test('help Markdown supports safe related guides and protected external navigation', () => {
	const html = markdownToHtml('[Refinement](heuristic-refinement.md) [Source](https://example.com/docs?q=a&b=c) [Section](#parameters)');
	expect(html).toContain('href="/help/heuristic-refinement" data-help-topic="heuristic-refinement"');
	expect(html).toContain('href="https://example.com/docs?q=a&amp;b=c" target="_blank" rel="noopener noreferrer"');
	expect(html).toContain('href="#parameters"');
});

test('help Markdown preserves accessible headings, scientific tables and literal code', () => {
	const html = markdownToHtml('## Parameters\n\n## Parameters\n\n| Size | Meaning |\n| --- | --- |\n| 32 | **PCA** |\n\n```python\nx < 3 && y > 1\n```\n\n1. Read\n2. Apply');
	expect(html).toContain('<h2 id="parameters">');
	expect(html).toContain('<h2 id="parameters-2">');
	expect(html).toContain('<th scope="col">Size</th>');
	expect(html).toContain('<td><strong>PCA</strong></td>');
	expect(html).toContain('<pre><code>x &lt; 3 &amp;&amp; y &gt; 1</code></pre>');
	expect(html).toContain('<ol><li>Read</li><li>Apply</li></ol>');
});
