# Heuristicv2 optimization priorities — December 4, 2026

Read-only CPU profiling used the first five original AVI frames, latest Preset1
revision 6, and original three-frame flatfield context. No persistence, Oracle
calls, processing settings or production code were changed. cProfile and
temporary wrappers add overhead: these timings identify work, not speedup.
See [profile summary](heuristic-v2-profile-2026-12-04.json).

377 backend calls evaluated 9,644 threshold masks and 9,937 boundary metrics
(including baseline masks); a typical ROI evaluated 26 thresholds. Inclusive
heuristic time was 3.404 s. Boundary scoring consumed 2.336 s (68.6%), while
seed-connectivity work consumed 0.541 s (15.9%). NumPy membership testing inside
connectivity consumed about 0.273 s; actual OpenCV connected-components calls
across the recipe took only 0.115 s. Boundary orientation consumed 0.185 s,
nested in boundary scoring.

Recommended order:

1. **Boundary kernel:** avoid eight repeated whole-crop scans, per-edge angle
   arrays and repeated general-purpose quantile setup. Traverse the same directed
   eight-neighbor boundary pairs. An integer-image fast path can obtain exact
   drop quantiles from a small histogram, preserving interpolation and a float/
   nonfinite fallback. Compute orientation once for the selected mask; it does
   not affect score or validity. Benchmark NumPy/OpenCV approaches before adding
   a compiled-extension dependency.
2. **Inner-loop bounds:** the permitted bounding box plus one-pixel boundary halo
   occupies 50.8% of crop pixels in this sample. Restrict repeated work to those
   bounds, preserving original full-crop noise estimation, competing-seed
   distances, edge semantics and final protected-hole filling. This pixel
   reduction is not a measured 2× speedup. Inspect expansion separately: Preset1
   expands crops by 256 pixels but permits seed growth of 32 pixels. Blindly
   reducing crop context can change outputs.
3. **Cheap exact changes:** replace `np.isin(labels, seed_labels)` with a boolean
   component-label lookup; skip recovery/diffuse calculations after a boundary
   is rejected while updating previous area; precompute invariant boolean maps.
4. **Connectivity rewrite only if still worthwhile:** a compiled widest-path/
   max-tree can represent all threshold reachability masks. Preserve all seed
   sources, eight-connectivity, `>=` inclusion, float32 conversion, nonfinite
   handling and competitor protection. Hole filling remains separate. A Python
   heap/union-find may lose to existing OpenCV operations; connectivity is a
   smaller target than boundary scoring here.
5. **Bounded ROI concurrency:** `refine_batch` currently loops serially. After
   reducing Python overhead, a small native/GIL-releasing pool could use more
   cores, with byte/task limits and no copied full frame per task. Measure
   oversubscription with Oracle, other workers, OpenCV and BLAS first.

A second five-frame pass found only 65 unchanged consecutive connected masks
and 60 unchanged consecutive scored masks (about 0.6%). Caching those metrics is
reasonable but is not a leading gain here. Still evaluate every threshold:
unchanged masks can have different stability because previous area changed.

Residual discovery cost 0.009 s here; reconciliation returned almost immediately.
Neither is a first target. Fewer thresholds, reduced growth or disabled seed/
residual protection are algorithm changes, requiring a new revision and quality
comparison rather than being presented as equivalent optimization.

Implement priorities 1–3 with mask/measurement/selected-threshold parity, then
repeat the same 145-frame E2E benchmark. Add float/nonfinite, diagonal paths,
equal-value activation, plateaus, protected holes and frame-edge fixtures before
rewriting connectivity. Interpret insignificant audit float differences through
the operational-resolution policy.

The [full benchmark](preset1-memory-evidence-2026-12-04.md) measured 94.61 s of
refinement in a 164.17 s E2E run with overlap. Oracle HTTP took 112.27 s, including
30.20 s model and 45.29 s evidence phases. Faster refinement alone cannot
establish 10–30 fps. Investigate startup/protocol/persistence and frame-spanning
ML batches separately after the CPU pass; do not sum overlapping spans.

Raw scripts, stacks and per-ROI extents remain in ignored
`tmp/heuristic-v2-profile`. No optimization has been implemented or speedup
claimed by this analysis.

Follow-up: priorities 1–3 are implemented as a separate method and measured in
the [heuristic v2b report](heuristic-v2b-2026-12-04.md).
