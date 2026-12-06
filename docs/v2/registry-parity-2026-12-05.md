# Registry parity milestone — 2026-12-05

The current Review Registry uses an annotation-first gallery/list and inspector.
The compact rail order is **Annotation → Review → Search → Collection**, followed
by **Taxonomy** and **Saved selections**. Descriptors, ML evidence, source, and
sort controls are progressive disclosures. The focused inspector automatically
shows the latest completed evidence for the immutable model artifact, then
classification and **Verify**, **Flag**, and **Reject** actions.

Saved selections are exact project/owner-scoped server membership revisions.
They are reusable for batch and export. **Select all matching** creates an
automatic query snapshot; it is not a project freeze. Freeze remains a separate
whole-project scientific revision.

Evidence identity is the immutable artifact, aggregated across completed runs;
the latest eligible observation evidence wins per ROI. This avoids presenting
execution IDs as competing models while retaining run provenance.

Acceptance recorded for this milestone: isolated parity E2E, representative
light/dark captures at 1440×900, dark 1280×800 and narrow 390×820, and 23 focused
backend checks. The existing global Review lifecycle test and Registry annotation
workflow test also passed after selector updates, including sorting, batch
annotation, project freeze/thaw, stored analysis and export. Two focused legacy
curation API checks also passed. Svelte,
API-client, contract and production-build checks passed; these checks do not
establish full parity or 100M-ROI readiness. The local authenticated API was
restarted with the updated source catalog (health 200; anonymous catalog 401).

Remaining gaps:

- Existing UMAP/HDBSCAN products still use per-run fits; a versioned artifact
  cohort is needed for cross-run comparison.
- Oracle full immutable label/vector contract replay remains beyond fingerprint
  validation.
- Physical scale/calibration parity is unverified.
- V2 Space toggles selection; legacy Space verified the current annotation.
  The existing v2 shortcut remains unchanged.

