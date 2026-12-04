I would describe the left sidebar as the **contextual navigation and scientific query control surface** of Pelagia. It should have a consistent structure across all four modes, while its contents adapt to the entities and workflows associated with each mode.

It should primarily control **what is displayed in the central workspace**, rather than serve as a collection of unrelated actions or links to independent pages.

## **1. Common sidebar anatomy**

BROWSE

Assets

Frames

ROIs

Datasets

Telemetry

SCOPE

Production profile

All collections

Filters

Reset

Search ROIs…

Annotation state

Labeled

Unlabeled

Review state

ROI geometry

Environmental context

Descriptors

ML evidence

Taxonomy

System ready

4 workers · 12 queued jobs

Theme

Invert

**1. Entity navigation**

Choose the type of scientific object being browsed.

**2. Scientific scope**

Define the population of records being considered.

**3. Filters and options**

Refine that population using contextual scientific criteria.

**4. Flexible content**

Expandable trees, taxonomy, facets, range controls and other applicable tools.

**5. Persistent footer**

System health, jobs, theme and image inversion. Always accessible.

Illustrative Review sidebar using the PelagiaView visual language.

The distinction between **entity, scope, and filter** is particularly important.

For example:

- Entity: ROIs
- Scope: Production results within the NGA 2026 collection
- Filters: Calanoida, 50–100 m depth, unverified classification

These decisions collectively define the scientific query represented in the central workspace.

## **2. Context-dependent content across modes**

### **Import**

Browse

Assets

Acquisition runs

Collections

Telemetry

Imported datasets

Contextual filters

Instrument

Source type

Registration date

Extraction status

Metadata completeness

### **Process**

Browse

Assets

Collections

Acquisition runs

Processing runs

Presets

Contextual filters

Pipeline stage

Processing status

Algorithm / preset

Generation availability

Processing profile

### **Review**

Browse

Assets

Frames

ROIs

Datasets

Telemetry

Contextual filters

Scientific scope

Geometry and measurements

Annotation and review

Taxonomy and descriptors

Model evidence

Environmental context

### **Export**

Browse

Assets

Observations

Datasets

Telemetry

Previous exports

Contextual filters

Collection / acquisition

Processing profile

Scientific measurements

Annotation state

Payload availability

These are proposed starting categories, rather than an exhaustive or rigid navigation hierarchy.

## **3. Design and interaction principles**

| Criterion    | Intended behavior                                                                  |
| ------------ | ---------------------------------------------------------------------------------- |
| Contextual   | Contents change according to mode, entity type, and active scientific tool         |
| Compact      | High information density, restrained typography and small controls                 |
| Persistent   | Retains applicable filters, expanded sections and preferences when switching views |
| Resizable    | Drag to resize, collapse when unnecessary, restore remembered width                |
| Hierarchical | Expandable trees for collections, taxonomy and other organizational structures     |
| Informative  | Counts, facets, availability indicators and active filter summaries                |
| Responsive   | Filtering updates the workspace without page reloads                               |
| Scalable     | Filters operate against the entire applicable server-side population               |
| Extensible   | Shared components allow new scientific filters without redesigning the sidebar     |

I would draw particularly heavily from the original Registry's collapsible filters, state chips, nonlinear range sliders, taxonomy browser and scientific counts.

## **4. Division of responsibilities**

One way to prevent the sidebar from becoming cluttered is to establish clear ownership of controls throughout the application.

| Interface region  | Responsibility                                             |
| ----------------- | ---------------------------------------------------------- |
| Header            | Which project and operating mode am I working in?          |
| Left sidebar      | What scientific data am I working with?                    |
| Central toolbar   | How do I want to visualize that data?                      |
| Central workspace | Show me the data                                           |
| Right inspector   | Tell me about this particular object                       |
| Lower pane        | What am I selecting, annotating, processing or assembling? |
| Specialized modal | Let me perform a focused or complex task                   |

For instance, gallery scale belongs in the central toolbar, while ROI size filtering belongs in the left sidebar. Classification assignment belongs in the inspector or annotation tray, while classification filtering belongs in the sidebar.

## **5. Design specification to give Codex**

# Pelagia — Left Sidebar Design Goal

The left sidebar should be a shared, contextual navigation and scientific query control surface used consistently across Import, Process, Review, and Export.

Its primary purpose is to define what scientific entities and records are represented in the central workspace. It should not function as a conventional website navigation menu or a collection of unrelated operational controls.

## Structure

Organize the sidebar into four principal regions:

1. **Entity navigation:** Compact selection of the scientific entity types applicable to the current operating mode.
2. **Scientific scope:** Controls defining the applicable population of records, including collections, acquisition runs, datasets, processing runs, processing profiles, and generations where relevant.
3. **Contextual filters and options:** Scientific criteria specific to the selected entity type and active workflow.
4. **Persistent footer:** Compact system status, job information, theme selection, and image inversion.

The first three regions should adapt to the current operating mode, while retaining consistent visual organization and interaction conventions. The footer should remain consistent throughout the application.

## Visual and interaction design

Use the original PelagiaView Registry sidebar as the primary visual and interaction reference, particularly its compact controls, collapsible filter sections, hierarchical taxonomy browser, scientific counts, range sliders, and state chips.

The sidebar should be:

- Compact and information-dense without feeling cluttered.
- Resizable and collapsible, with persistent width preferences.
- Independently scrollable, with a pinned footer.
- Visually integrated into the continuous scientific workbench.
- Composed of reusable navigation, filter, hierarchy, range and facet components.
- Responsive to changes in the central workspace and scientific query.
- Accessible through both keyboard and pointer interactions.

Avoid excessive cards, large headings, unnecessary descriptive text, oversized controls, and decorative whitespace.

Use progressive disclosure to accommodate sophisticated scientific filters without overwhelming routine users. Collapsed filter sections should summarize their active criteria.

## Contextual behavior

The sidebar contents should reflect the active operating mode, selected entity type, scientific scope, and applicable tools.

For example:

- Import exposes source assets, acquisition runs, collections, telemetry and imported datasets, with source-management filters.
- Process exposes assets, collections, acquisition runs, processing runs and presets, with pipeline and processing-state filters.
- Review exposes assets, frames, ROIs, datasets and telemetry, with scientific measurement, environmental, annotation, taxonomy, descriptor and model-evidence filters.
- Export exposes eligible scientific products and selection scopes, with filters controlling the population available for export.

These categories should guide implementation but should not become independent pages requiring duplicated workspace components.

## Scientific query integration

The sidebar should be a visual interface to the common server-side scientific query model.

Filters must operate on the complete applicable scientific population, not merely the currently loaded browser records.

Provide meaningful result counts, filter facets, active filter summaries, and reset controls. Distinguish exact counts from estimates where appropriate.

Changing the central visualization from Gallery to Table, Filmstrip, Plot, or Hierarchy should not unnecessarily reset the scientific scope, filters, selection, or focused entity.

Preserve applicable state across mode transitions and restore previously used mode-specific preferences where practical.

## Hierarchical navigation

Support expandable scientific hierarchies wherever meaningful, including collections, acquisition runs, taxonomy and processing history.

Preserve the original Registry taxonomy browser's ability to display classification counts, distinguish verified and unverified human annotations from machine predictions, and navigate standardized vocabulary concepts.

Hierarchical controls should participate directly in filtering the central workspace.

## Separation of responsibilities

The left sidebar defines the scientific population being examined.

Renderer-specific controls, such as gallery scaling, plot-axis configuration and table column visibility, should primarily reside in the central workspace toolbar.

Focused-object details and applicable editing operations belong in the right inspector.

Selection baskets, annotation commands, and other contextual operational tools belong in the lower pane.

Complex ingestion, processing configuration, export configuration and scientific experimentation belong in dedicated dialogs or workbenches.

## System footer

Pin a compact footer to the bottom of the sidebar containing:

- Connection and system health.
- A concise active/queued job summary.
- Access to detailed system and job status.
- Theme selection.
- Global nondestructive image inversion.

System information should remain accessible without occupying significant scientific workspace area.

## Acceptance criteria

The left sidebar should feel recognizably consistent across all four modes while providing scientifically appropriate controls for each.

Implement it through shared components and common query infrastructure rather than four independently designed sidebars.

The result should resemble the control surface of a professional scientific imaging application: compact, precise, contextual, responsive, and capable of supporting sophisticated scientific exploration.

The overarching goal is **consistency of structure without uniformity of content**. The sidebar should always feel familiar, even when the scientific task changes completely.