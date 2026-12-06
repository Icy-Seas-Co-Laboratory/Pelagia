# Choosing ROI refinement

ROI refinement starts from each candidate mask and produces the mask used for retained observations. The candidate seed remains scientifically significant: built-in heuristic methods preserve it, avoid competing seeds, and record the selected method and parameters in provenance.

Use Explorer on representative crowded, faint, edge-touching and artifact-heavy objects before saving a preset. A visually larger mask is not automatically a better mask.

## Built-in choices

| Method | Behavior | Main tradeoff |
| --- | --- | --- |
| Heuristic edge v1 | Grows through locally similar intensity while treating strong oblique gradients as barriers. Horizontal and vertical gradient orientations are deliberately excluded as common line-scan artifacts. | Interpretable for line-scan imagery, but the artifact assumption may not fit other acquisition systems. |
| Heuristic v2 | Evaluates nested, intensity-connected expansions and uses boundary and stability evidence to choose one. Gradients help rank boundaries rather than acting as hard barriers. | More flexible at internal contrast edges; several growth and stability controls affect selection. |
| Heuristic v2b (optimized) | Uses the same scientific settings, threshold sequence, connectivity, selection rules and final-mask validation as v2, with an optimized evaluation core. | It has a distinct method identity for provenance even though tested outputs are intended to match v2. |
| Heuristic v3 (graph cut) | Solves a seed-constrained intensity-and-boundary graph-cut problem around each candidate. | Can model continuous boundary evidence, but is bounded by the maximum graph-pixel limit and has more interacting weights. |
| Identity | Promotes the candidate mask without an inference model. | Useful when segmentation is already authoritative; it does not improve the boundary. |
| Oracle model | Sends bounded ROI inputs to the selected sealed Oracle Builder model. | Requires an available compatible model and preserves the exact artifact identity in provenance. |

## Controls shared by the workflow

- **Maximum seed growth** bounds how far a heuristic can expand from its candidate seed.
- **Frame expansion** allows another refinement pass when a result touches the current crop boundary. This can require reading a wider source region.
- **Residual discovery** can create new child candidates from foreground left after refinement.
- **Overlap reconciliation** resolves substantially overlapping outputs; it must not be interpreted as proof that independently produced ROIs are biologically identical.

New v2 preset drafts default to v2b. The optimized v2b implementation and v2 intentionally remain separate method names, and a historical preset continues to resolve the method that its immutable revision recorded. The deployment and v1 fallback remain unchanged.

## What to inspect

1. Compare candidate, refined mask and added/removed-pixel views.
2. Look for lost seed pixels, capture of neighboring organisms, crop-edge truncation and merged objects.
3. Test more than one frame and include dense scenes where competing seeds matter.
4. Save a new immutable preset revision only after the parameters are representative of the intended acquisition conditions.

Implementation references: `Pelagia/processing/heuristic_refinement.py`, `heuristic_refinement_v2.py`, `heuristic_refinement_v2b.py`, and `heuristic_refinement_v3.py`.
