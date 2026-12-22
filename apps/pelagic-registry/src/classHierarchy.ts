export type TaxonomyNode = {
  key: string;
  name: string;
  path: string;
  labelNames: string[];
  children: TaxonomyNode[];
};

export function classHierarchy(names: string[]): TaxonomyNode[] {
  const roots: TaxonomyNode[] = [];
  const byPath = new Map<string, TaxonomyNode>();
  for (const label of names) {
    const parts = label.trim().split(/[_\s]+/).filter(Boolean);
    let siblings = roots;
    for (let index = 0; index < parts.length; index++) {
      const path = parts.slice(0, index + 1).join(' ');
      const key = path.toLowerCase();
      let node = byPath.get(key);
      if (!node) {
        node = { key, name: parts[index], path, labelNames: [], children: [] };
        siblings.push(node);
        byPath.set(key, node);
      }
      if (index === parts.length - 1) node.labelNames.push(label);
      siblings = node.children;
    }
  }
  return roots;
}
