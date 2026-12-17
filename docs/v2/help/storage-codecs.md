# Storage codec tradeoffs

Projects choose the frame storage codec independently of the processing preset. New candidate and refined ROI images and masks share one lossless Zstandard level 1 object. Existing payloads keep their recorded encoding until an explicitly authorized datastore update rewrites an eligible payload.

## Codec characteristics

| Codec | Exact pixel values | Typical use in Pelagia | Operational notes |
| --- | --- | --- | --- |
| Zstandard (`zstd`) | Yes | Scientific arrays, masks and compact lossless intermediates | Preserves dtype and shape and is the general lossless choice. |
| PNG | Yes for supported `uint8`/`uint16` arrays | Lossless image products | Inspectable by common tools, but unsupported array dtypes should use Zstandard. |
| Raw | Yes | Uncompressed arrays and compatibility workflows | Simple and fast to decode, usually with the largest storage footprint. |
| JPEG (`jpg`) | No | Frames and historical ROI imagery | Quality affects size and pixel values. Pelagia does not claim byte- or pixel-equivalence after encoding. |
| JPEG XL (`jxl`) | Depends on configured encoding path | Image products when the deployment codec is available | Requires `imagecodecs`; safe admission of untrusted descriptors is more restricted than PNG/JPEG. |
| JPEG XS (`jxs`) | Depends on configured encoding path | Low-latency image storage where a compatible deployment provides it | Requires an `imagecodecs` build with JPEG XS support, which public wheels may not provide. |

The stored ROI array has shape height × width × 2, with intensity in channel 0 and mask in channel 1. Both logical products retain their own shape and dtype. Pelagia still provides separate image and mask previews and interoperable exports. Interchange imports retain their source payload encodings for provenance. Small/large ROI codec tiers, ROI quality, and separate mask codec settings are deprecated and accepted for compatibility.

## Before changing policy

- Confirm that every worker which may read the products supports the selected codec.
- Treat a lossy choice as a scientific storage decision, not only a disk-space setting.
- Test representative small, faint and high-contrast ROIs at the intended quality.
- Remember that source files and already published external Registry assets are not rewritten by a project datastore update.
- For a large existing project, verify backups and disk/WAL headroom before starting re-encoding. Re-encoding writes new blobs before references are updated and can temporarily increase storage use.

Project managers configure this policy from Project configuration. Updating existing datastores is a separate durable job with progress, cancellation and recorded history; it is not performed when a preset is saved.

Operational references: `docs/storage-reencode.md` and `Pelagia/services/scientific_array_io.py`.
