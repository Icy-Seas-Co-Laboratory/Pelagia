# Configure a project

Open the **gear beside the project name**. Configuration applies to the active
project; it is separate from personal display preferences in the account menu.

| Section | Use it for |
| --- | --- |
| Vocabulary | Manage the labels and controlled descriptors available to annotators. |
| Collections | Create and inspect named working sets, including empty collections. |
| Storage codecs | Choose defaults for newly created scientific image products. |
| Postprocessing | Set the supported PCA sample and neighbor-graph parameters used at finalization. |

## Vocabulary and collections

Labels from models used in the project are included automatically. Human labels
and descriptors remain distinct from model predictions. Published vocabulary
concepts retain their identities; do not reuse a term for a different scientific
meaning merely to tidy a name.

Collections organize work. Annotation and batch membership changes belong in
Review, where the selected ROI population is visible. Import existing ROI
datasets through **Import → ROI collections**.

## Storage and postprocessing

Codec defaults affect future products, not a silent rewrite of existing images.
Masks use lossless storage. Check [storage tradeoffs](storage-codecs.md) before
choosing lossy image codecs or changing quality.

Postprocessing settings take effect when the project is finalized. A model's
compatible built-in PCA transform can supersede the need to fit a sample-based
transform. See [finalization](project-finalization.md) before changing an
analysis plan.

Editors may organize collections; storage and postprocessing defaults require
project management permission. Unavailable controls should identify the missing
permission or capability.
