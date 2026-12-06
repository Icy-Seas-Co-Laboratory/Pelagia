# Storage codec tradeoffs

Storage codecs are project policy, not preset parameters. A preset defines the scientific processing recipe; the project storage policy determines how newly published image products are encoded. Existing payloads keep their recorded encoding unless a separate, explicitly authorized datastore update is run.

## Codec characteristics

| Codec | Exact pixel values | Typical use in Pelagia | Operational notes |
| --- | --- | --- | --- |
| Zstandard (`zstd`) | Yes | Scientific arrays, masks and compact lossless intermediates | Preserves dtype and shape and is the general lossless choice. |
| PNG | Yes for supported `uint8`/`uint16` arrays | Lossless image products | Inspectable by common tools, but unsupported array dtypes should use Zstandard. |
| Raw | Yes | Uncompressed arrays and compatibility workflows | Simple and fast to decode, usually with the largest storage footprint. |
| JPEG (`jpg`) | No | Frames and ROI imagery when a project accepts lossy storage | Quality affects size and pixel values. Pelagia does not claim byte- or pixel-equivalence after encoding. |
| JPEG XL (`jxl`) | Depends on configured encoding path | Image products when the deployment codec is available | Requires `imagecodecs`; safe admission of untrusted descriptors is more restricted than PNG/JPEG. |
| JPEG XS (`jxs`) | Depends on configured encoding path | Low-latency image storage where a compatible deployment provides it | Requires an `imagecodecs` build with JPEG XS support, which public wheels may not provide. |

Binary masks must use a lossless codec (`zstd`, PNG or raw). Project policy can choose separate codecs for small and large ROI images, using the stored crop pixel count as the cutoff, and a separate quality for lossy ROI imagery.

## Before changing policy

- Confirm that every worker which may read the products supports the selected codec.
- Treat a lossy choice as a scientific storage decision, not only a disk-space setting.
- Test representative small, faint and high-contrast ROIs at the intended quality.
- Remember that source files and already published external Registry assets are not rewritten by a project datastore update.
- For a large existing project, verify backups and disk/WAL headroom before starting re-encoding. Re-encoding writes new blobs before references are updated and can temporarily increase storage use.

Project managers configure this policy from Project configuration. Updating existing datastores is a separate durable job with progress, cancellation and recorded history; it is not performed when a preset is saved.

Operational references: `docs/storage-reencode.md` and `Pelagia/services/scientific_array_io.py`.
