# Pelagia Explorer — Redesign and Implementation Goal

## 1. Vision

Redesign Explorer as a first-class scientific experimentation workspace within Pelagia v2.

Explorer should become substantially more capable than the original PelagiaView Explorer while retaining its excellent interactive processing previews, scientific image visualization, parameter controls, and overlays.

The objective is to provide an environment in which scientists can develop processing configurations, understand intermediate processing products, compare alternative algorithms and parameters, evaluate scientific consequences, and ultimately develop validated processing presets.

Explorer should feel like a combination of an interactive scientific image editor, computational experiment environment, and processing pipeline development tool.

It should not be merely a settings form with an image preview.

## 2. Application integration

Explorer is now a fifth primary operating mode in the Pelagia web application:

- Import
- Process
- Explorer
- Review
- Export

Explorer should have its own addressable page within the persistent application shell, rather than operate exclusively as a modal.

Retain the established Pelagia visual design language, shared workbench components, project context, theme, image inversion preference, and system status controls.

Users should be able to switch between Explorer and other modes without losing their experiment configurations, selected inputs, or applicable preview results.

Explorer should also be accessible contextually from assets, frames, processing runs, presets, and relevant Review inspectors.

Opening Explorer from another workspace should initialize or augment its scientific input context without unintentionally discarding an existing experiment.

## 3. Fundamental experimental model

Design Explorer around three independent dimensions:

1. **Configuration:** A complete tentative processing configuration, such as Configuration A, B, C, or an existing Production preset.
2. **Processing stage:** A particular stage or intermediate diagnostic product in the processing pipeline.
3. **Scientific input:** A source frame, asset, or representative sample of frames.

Conceptually, Explorer operates on a multidimensional collection of experimental products indexed by these dimensions.

Each applicable configuration-stage-input combination may have:

- Resolved processing parameters.
- Upstream dependencies.
- Scientific output products.
- Diagnostic imagery.
- Quantitative summary statistics.
- Execution state.
- Provenance and configuration fingerprints.

Do not tightly couple the experimental state to any particular visualization or component layout.

The user should be able to independently change the active configuration, processing stage, scientific input, and visualization.

## 4. Three complementary presentation modes

Explorer should provide three principal presentation modes within the same persistent experimental workspace.

### Develop

Develop is the default interaction mode and should be a natural evolution of the original PelagiaView Explorer.

It emphasizes one active configuration and one processing stage at a time.

Users should be able to:

- Inspect the original scientific input.
- Navigate through processing stages.
- Modify applicable processing parameters.
- View immediate input and output products.
- Enable or disable relevant overlays.
- Examine diagnostic statistics.
- Understand how each processing step changes its inputs.

For preprocessing, this may involve an original and corrected frame displayed side by side.

For segmentation, this may involve a threshold mask, detection overlays, and a gallery of candidate ROIs.

For refinement, this may involve candidate and refined imagery, mask comparisons, rejected objects, and quantitative changes.

The default experience should remain simple: select a frame, adjust settings, and observe the results.

### Compare

Compare emphasizes the same processing stage across multiple configurations.

Users should be able to select two or more configurations and examine their corresponding outputs for the same scientific input or sample.

Support stage-appropriate comparisons, including:

- Side-by-side imagery.
- Synchronized zoom and pan.
- Swipe comparisons.
- Flicker comparisons.
- Overlay comparisons.
- Difference imagery.
- Independent ROI population galleries.
- Correspondence-based ROI comparisons.
- Comparative statistical distributions.
- Model prediction and evidence comparisons.

Users should be able to designate a baseline configuration and evaluate other configurations relative to it.

Comparisons must remain scientifically meaningful. Do not assume that different ROI populations contain corresponding objects merely because their indices or ordering are similar.

### Overview

Overview provides a compact experimental matrix.

Configurations form one axis and processing stages form the other.

Each cell should summarize the corresponding scientific result, where applicable, including:

- Availability and execution status.
- Small diagnostic previews.
- Relevant scientific counts or summary statistics.
- Runtime.
- Reuse of upstream products.
- Stale or invalidated results.
- Errors.

Selecting a cell should open the corresponding detailed visualization.

The matrix is primarily a navigation and experiment-management surface, not a substitute for full scientific inspection.

Switching between Develop, Compare, and Overview should preserve the common experiment state.

## 5. Workspace organization

Use the established Pelagia scientific workbench architecture.

### Global application header

Retain the existing Pelagia header, project selection, primary mode navigation, and account controls.

### Explorer context toolbar

Provide compact controls for:

- Develop, Compare, and Overview presentation modes.
- Experiment identity.
- Configuration selection and management.
- Scientific input context.
- Saving configurations and experiments.
- Submission of validated configurations to Process.

### Configuration bar

Provide a compact, persistent representation of available experimental configurations.

Configurations should have short identifiers, descriptive names, and distinguishable visual identities.

Users should be able to:

- Create a configuration.
- Clone an existing configuration.
- Load an existing preset.
- Rename configurations.
- Designate a baseline.
- Lock reference configurations.
- Select configurations for comparison.
- Remove configurations from the current experiment.
- Inspect configuration differences.

The actively edited configuration must be distinguishable from the configurations currently being displayed.

For example, a user should be able to keep Configuration A visible as a stable reference while adjusting Configuration B.

### Processing stage navigator

Provide a compact horizontal pipeline navigator, or another comparably efficient representation of the available processing stages.

Depending on the applicable pipeline, stages and diagnostic products may include:

- Original imagery.
- Background correction fields.
- Preprocessing.
- Thresholding.
- Candidate segmentation.
- ROI refinement.
- Classification.
- Embeddings and other ML evidence.

The navigator should communicate result availability, execution state, reuse, errors, and stale results.

Do not hardcode diagnostic products as independently executable pipeline stages if they are actually intermediate products of an algorithm.

The available stages and parameter controls should derive from the applicable processing configuration and backend capabilities.

### Left sidebar

The Explorer sidebar is a specialized contextual parameter-control surface.

It should contain:

- Scientific input selection where appropriate.
- The active configuration identity.
- Parameters associated with the selected processing stage.
- Algorithm and model selection.
- Compact sliders, numeric fields, toggles, and selectors.
- Collapsible advanced settings.
- Parameter reset and revert controls.
- Live-preview and execution controls.

Clearly distinguish parameters that differ from the baseline or inherited preset.

Preserve Pelagia's persistent sidebar footer for system status, theme, and image inversion.

### Central workspace

The central workspace should prioritize scientific imagery and visualizations.

Its contents should depend on the selected stage, presentation mode, scientific input, and configuration selection.

Do not force every scientific product into a uniform card or image layout.

Use appropriate combinations of shared image viewers, galleries, filmstrips, plots, tables, overlays, and comparison components.

### Right inspector

The inspector should expose contextual scientific information, including:

- Focused image or ROI details.
- Processing metrics.
- Configuration differences.
- Scientific measurements.
- Candidate and refined object relationships.
- Model evidence.
- Correspondence information.
- Comparative statistics.
- Relevant provenance.
- Contextual visualization and inspection actions.

The inspector should support both individual scientific products and comparative summaries.

### Lower pane

Use the lower pane primarily for scientific input navigation.

Support:

- Representative frame filmstrips.
- Temporal navigation.
- Experiment sample selection.
- Frame-level preview status.
- Related candidate or refined observations where appropriate.

The user should be able to quickly switch among representative inputs while retaining the active stage and configuration comparison.

As elsewhere in Pelagia, workspace panes should be resizable, collapsible, independently scrollable where appropriate, and persist their layout preferences.

## 6. Configuration management

Treat configurations as first-class experimental objects.

Each configuration should represent a complete, resolved processing configuration, even if the user is currently editing only a particular stage.

Support:

- Creation from defaults.
- Creation from an existing preset revision.
- Cloning another configuration.
- Configuration names and descriptions.
- Read-only reference configurations.
- Baseline designation.
- Stage-specific parameter differences.
- Reverting individual parameters.
- Reverting a stage or complete configuration.
- Saving as a new immutable preset revision.

Provide a compact configuration difference view that identifies which parameters differ among selected configurations.

Users should be able to understand why two configurations produce different results without manually inspecting every parameter.

Keep configuration identity separate from configuration revision and effective configuration fingerprints.

Avoid unnecessary restrictions on the number of configurations an experiment can contain. The interface can limit the number simultaneously visualized according to available screen space and resource constraints.

Default to displaying two or three configurations during detailed comparison.

## 7. Stage-specific scientific visualization

The processing stages produce different scientific product types and require different visualization strategies.

### Original imagery

Provide the shared scientific image viewer with source imagery, calibration, measurements, relevant metadata, and frame navigation.

Original imagery should generally be shared across configurations when the source input is identical.

### Background correction

Support visualization of:

- Original frames.
- Background or correction fields.
- Corrected imagery.
- Intensity distributions.
- Relevant correction diagnostics.
- Differences between correction methods.

Explicitly represent correction-field dependencies when the algorithm requires multiple frames or asset-level context.

### Preprocessing

Support:

- Original and preprocessed imagery.
- Side-by-side input/output comparisons.
- Linked zoom and pan.
- Swipe and flicker comparisons.
- Intensity histograms.
- Scientifically valid difference imagery.
- Relevant processing statistics.

Difference images must only be generated when the source geometry and intensity representations support meaningful comparison.

### Thresholding

Support:

- Binary masks.
- Threshold overlays.
- Mask opacity and color controls.
- Source and processed image context.
- Comparison of foreground masks.
- Union, intersection, and disagreement regions.
- Foreground coverage statistics.

### Candidate segmentation

Support:

- Detection bounding boxes on source-aligned imagery.
- Candidate masks where available.
- Candidate ROI galleries.
- Candidate counts and geometry distributions.
- Rejected or excluded candidate diagnostics where available.
- Spatial comparisons across configurations.

Users should be able to identify differences in detections directly on the source frame.

### ROI refinement

Support:

- Candidate versus refined ROI comparisons.
- Scalable refined ROI galleries.
- Candidate, refined, and excluded-region masks.
- Object geometry and measurement comparisons.
- Accepted and rejected objects.
- Split and merged objects.
- Residual discovery results where supported.
- Refinement-specific diagnostics.

Comparing alternative refinement configurations should be a flagship Explorer capability.

### ML evidence

Support:

- Model and artifact selection.
- Predicted classifications.
- Confidence and other evidence metrics.
- Prediction disagreements.
- Model evidence overlays where applicable.
- Classification distributions.
- Embedding and feature-space visualizations.
- Neighbor and similarity browsing.

Distinguish model-only comparisons on identical observations from full-pipeline comparisons in which the underlying observation populations may differ.

Do not assume confidence values or embeddings from different models are directly comparable.

## 8. ROI population comparison

Different segmentation and refinement configurations may produce fundamentally different populations of scientific observations.

Explorer must support multiple complementary methods of comparing these populations.

### Independent population galleries

Display separate scalable galleries for each selected configuration.

Where appropriate, synchronize:

- Gallery scaling.
- Physical scale.
- Sorting.
- Display preferences.
- Applicable metadata overlays.

Each population should retain its own exact observation identities and statistics.

### Source-aligned spatial comparison

Overlay detections and masks from multiple configurations on a common source frame.

Use visually distinguishable colors, line styles, opacity controls, and an explicit legend.

Allow users to independently toggle configuration layers.

Provide difference-focused views that emphasize detections or mask regions unique to particular configurations.

### Correspondence-based comparison

Develop an explicit scientific correspondence mechanism for comparing ROI populations.

Where configurations share identical upstream candidates, use recorded lineage to establish applicable relationships.

Where upstream detections differ, derive correspondence using scientifically appropriate methods, potentially including:

- Source-coordinate bounding-box overlap.
- Mask intersection-over-union.
- Centroid proximity.
- Spatial overlap graphs.
- Relevant geometric characteristics.

Support relationship categories including:

- One-to-one matches.
- One-to-many splits.
- Many-to-one merges.
- Unmatched observations.
- Ambiguous or complex many-to-many relationships.

The UI should make the correspondence method and relevant thresholds inspectable.

Correspondence is an analytical result, not proof that two observations represent the same biological organism.

Do not silently assign equivalence to uncertain matches.

Provide galleries or comparison rows that allow users to directly inspect each relationship.

### Statistical population comparison

Support comparative scientific statistics, including:

- Detection and refinement counts.
- Object area and size distributions.
- Equivalent diameters.
- Aspect ratios.
- Mask coverage.
- Intensity characteristics.
- Accepted and rejected fractions.
- Split and merge relationships.
- Classification distributions.
- Runtime and computational requirements.

Use shared scientific plotting infrastructure.

Where scientifically appropriate, selecting a distribution bin or plotted observation should reveal its contributing ROI population.

Differences in object counts alone should not be interpreted as improvements in scientific accuracy.

## 9. Representative inputs and sample evaluation

Explorer should not be limited to experimentation on a single frame.

Support a persistent experiment sample containing multiple scientific inputs.

Users should be able to assemble representative samples through:

- Manual frame selection.
- Reproducible random sampling.
- Temporal spacing.
- Depth stratification.
- Selection across collections or acquisition runs.
- Selection of known challenging frames.
- Selection based on relevant scientific metadata.

Support two complementary execution levels.

### Interactive preview

Evaluate the currently focused input using the active configuration.

Prioritize low latency and direct visual feedback.

### Sample evaluation

Evaluate selected configurations across the complete experiment sample.

Provide aggregate and per-input results, progress, comparative statistics, and convenient navigation to outliers or problematic inputs.

The same scientific sample should be used when comparing configurations unless the user explicitly changes the sample.

Preserve exact sample membership and sampling provenance for reproducibility.

Background correction and other context-dependent algorithms must retain their required broader input dependencies even when the visible experiment sample contains only a few frames.

## 10. Dependency-aware processing

Explorer should use the same processing algorithms, parameter definitions, model artifacts, and scientific product contracts as production Pelagia.

Do not create a separate scientific processing implementation exclusively for Explorer.

Use the versioned pipeline architecture to determine dependencies and reusable intermediate products.

For example:

- Configurations A, B, and C share identical preprocessing parameters.
- B and C share identical segmentation parameters.
- All three differ at ROI refinement.

The compatible preprocessing products should be computed once and reused across the three configurations.

The compatible segmentation products should be shared between B and C.

Only the applicable downstream branches should require separate execution.

Processing reuse must depend on exact scientific input identity, effective settings, algorithm implementation version, applicable model artifacts, calibration, and upstream product dependencies.

Changing a downstream parameter should not invalidate compatible upstream results.

Changing an upstream parameter should invalidate or mark stale only those downstream results that depend on it.

Display preferences such as zoom, inversion, overlay opacity, and gallery scaling should never trigger scientific computation.

## 11. Live preview and execution behavior

Support a responsive combination of live and explicitly triggered previews.

Cheap operations may be evaluated automatically following debounced parameter changes.

More expensive operations should support explicit preview execution or appropriate background processing.

Provide:

- A configurable live-preview preference.
- Debounced parameter changes.
- Cancellation or supersession of obsolete requests.
- Protection against out-of-order responses.
- Reuse of cached compatible results.
- Bounded computational concurrency.
- Resource-aware scheduling.
- Clear preview progress and error reporting.

Each experimental result should communicate its state, such as:

- Not requested.
- Queued.
- Running.
- Current.
- Stale.
- Failed.
- Reused.
- Unavailable.

Users should be able to continue inspecting an older result while a newer result is calculated, provided the older result is clearly identified as stale.

Do not automatically execute an entire configuration-by-stage-by-input matrix whenever one parameter changes.

Prioritize the actively requested visualization and explicitly selected sample evaluations.

Interactive work should not unnecessarily consume resources required for production processing.

## 12. Experimental state and scientific persistence

Explorer requires a distinction between temporary preview products and durable scientific records.

Routine parameter adjustments should not create unlimited permanent production generations.

Temporary preview results may use a bounded, dependency-aware cache with an appropriate lifecycle.

However, explicitly retained experiment results should preserve the applicable scientific provenance and identities.

Support saving an Explorer session as a named experiment containing:

- Configuration snapshots.
- Configuration revision identities.
- Baseline designation.
- Exact scientific input membership.
- Sample selection provenance.
- Selected processing stages.
- Retained result references where requested.
- Comparative analysis settings.
- Relevant notes.

Users should be able to reopen a saved experiment and reproduce its applicable results.

Do not silently delete retained scientific records.

Distinguish clearly between:

- Temporary preview cache.
- Saved experiment definition.
- Retained experimental scientific products.
- Immutable preset revision.
- Durable production processing run.

Define explicit lifecycle and retention policies for these categories.

## 13. Integration with presets and production processing

Explorer should provide a natural transition from experimentation to operational processing.

Users should be able to:

1. Load or create a processing configuration.
2. Experiment with parameters on representative frames.
3. Clone and compare alternative configurations.
4. Inspect individual scientific differences.
5. Evaluate configurations across an experiment sample.
6. Select a preferred configuration.
7. Save it as an immutable preset revision.
8. Open Build Run in Process with that configuration.
9. Submit a durable processing run over the desired scientific population.

Explorer previews must not automatically modify preferred Production results.

Saving a preset must not automatically initiate production computation.

Submitting an experimental or production run must be an explicit operation using the existing processing-run architecture.

## 14. Shared scientific components

Reuse and improve the existing Pelagia v2 components wherever practical.

Explorer should share:

- Workspace shell and pane components.
- Scientific image viewer.
- Image rendering and coordinate-transform infrastructure.
- Gallery scaling and layout utilities.
- Filmstrip components.
- Scientific plotting infrastructure.
- Selection and focus models.
- Scientific inspectors.
- Query and caching infrastructure.
- Model evidence representations.
- Generation comparison utilities.
- Processing parameter schemas.
- Job and system status infrastructure.

Review and Explorer should not independently implement incompatible scientific image viewers or ROI comparison algorithms.

Capabilities developed for Explorer, particularly scientific comparisons, should also be reusable when comparing retained processing generations in Review.

Use the original PelagiaView Explorer, Registry, ROI Browser, Frame Browser, and Konva image components as feature and interaction references.

## 15. Visual design

Maintain the Pelagia scientific workbench aesthetic.

Explorer should be compact, visually sophisticated, image-forward, responsive, and suitable for sustained scientific work.

Use:

- Continuous workspace surfaces.
- Restrained semantic colors.
- Compact toolbars and controls.
- Subtle borders.
- Clear configuration identifiers.
- Scientifically meaningful overlays.
- High-quality interactive imagery.
- Persistent light and dark themes.

Configuration colors should be consistent across comparison imagery, overlays, legends, plots, and statistics.

Avoid excessive dashboard cards, oversized controls, duplicated headings, and decorative interface elements.

Do not sacrifice scientific image area to permanently visible controls that could be collapsed or contextually displayed.

## 16. Recommended implementation progression

Develop Explorer through coherent, tested vertical slices rather than attempting to implement every comparison capability simultaneously.

### Phase 1 — Experimental foundation

Establish the primary Explorer route, shared workspace layout, experiment state, configuration management, scientific input selection, processing stage navigation, and backend preview contracts.

### Phase 2 — Develop mode

Restore and improve the original interactive preprocessing, thresholding, segmentation, and refinement preview workflows.

Support stage-specific parameters, overlays, scientific inspection, and responsive preview execution.

### Phase 3 — Configuration comparison

Support multiple configurations, baseline designation, parameter differences, shared intermediate products, and synchronized image comparisons.

### Phase 4 — ROI population comparison

Implement independent population galleries, source-aligned overlays, comparative statistics, and candidate/refined comparisons.

### Phase 5 — Scientific correspondence

Implement explicit ROI correspondence, split and merge relationships, unmatched observations, and difference-focused inspection.

### Phase 6 — Overview and sample evaluation

Implement the configuration-by-stage overview matrix, representative frame samples, multi-input execution, and comparative aggregate results.

### Phase 7 — ML evidence and advanced evaluation

Integrate applicable classification and embedding products, model disagreement analysis, and evaluation against reference annotations where available.

### Phase 8 — Persistence and operational integration

Complete saved experiments, preview lifecycle management, preset revisions, and seamless transfer into the production processing workflow.

Adjust implementation order when necessary to accommodate actual architectural dependencies, but preserve the overall product objectives.

## 17. Acceptance criteria

Explorer should ultimately allow a scientist to perform the following complete workflow:

- Open a representative source frame.
- Inspect the original image.
- Develop preprocessing settings interactively.
- Examine threshold and candidate segmentation results.
- Clone the configuration.
- Modify segmentation or refinement settings.
- Compare the resulting scientific products side by side.
- Identify differences in detected or refined objects.
- Inspect corresponding, split, merged, and unmatched ROIs.
- Evaluate the configurations across a representative frame sample.
- Compare scientific distributions and computational costs.
- Save the experiment.
- Save a chosen configuration as a preset revision.
- Submit the configuration through the existing Process workflow.

Verify that upstream products are reused when scientifically compatible and that obsolete previews cannot replace newer results.

Verify that scientific image overlays, measurements, and correspondence operate in correct coordinate systems.

Verify that previews do not inadvertently modify production records.

Evaluate the actual running application using representative scientific imagery, both visual themes, realistic viewport sizes, and browser interaction tests.

Maintain a feature-parity inventory against the original PelagiaView Explorer and document any intentional improvements or replacements.

Successful compilation, static screenshots, and isolated controls are insufficient acceptance evidence.

## Final objective

Explorer should evolve from a processing preview utility into a genuine computational experiment design and evaluation environment for scientific imaging.

Its underlying architecture should support multiple configurations, multiple processing stages, multiple scientific inputs, dependency-aware execution, and scientifically appropriate comparison tools.

Despite this complexity, its default experience should remain intuitive:

**Select an input, adjust a parameter, and see what happens.**

Users should then be able to progressively introduce alternative configurations, richer comparisons, larger representative samples, and more sophisticated scientific evaluation without leaving the workspace.

The resulting Explorer should be a distinctive scientific capability of Pelagia rather than simply another interface for configuring its processing backend.