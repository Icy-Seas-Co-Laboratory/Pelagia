// Compatibility adapter for Explorer-specific preview rows.
import type { PreviewRefinement } from './types';
import type { EvidenceRow as SharedEvidenceRow } from '../evidence/evidence';
export * from '../evidence/evidence';
export type EvidenceRow = SharedEvidenceRow<PreviewRefinement>;
