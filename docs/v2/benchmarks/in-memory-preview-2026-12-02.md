# In-memory Explorer preview scaling check — 2026-12-02

This is a bounded synthetic check of the shared array pipeline and disposable
preview process. It is not acceptance for dense microscopy, full videos,
concurrent multi-user workloads or production processing.

## Environment and procedure

Darwin 25.6.0 on arm64, 16 logical CPUs, 128 GiB host memory; Python 3.12.2,
NumPy 2.4.6, OpenCV 4.13.0. Each measurement used a new child process with the
preview adapter's thread environment. No database or object store was used.

Inputs were uint8 grayscale PNGs with intensity-220 radius-4 circles on a zero
background, spaced 128 pixels apart starting at (64, 64). Registered foreground
polarity was explicitly bright. Settings were normalized through the preset
validator using `CoreConfig()`: no correction, mask or crop; manual threshold
100; mask augmentation disabled; connected-components assembly with connectivity
8; minimum area/width/height 1; padding 2; `heuristic_v2` refinement with maximum
growth 2, maximum iterations 1 and frame expansion disabled. Other modeled
parameters used the resulting frozen normalized defaults.

The [machine-readable record](in-memory-preview-2026-12-02.json) preserves the
complete normalized settings, settings hash, selected-frame array hashes,
environment and measured values.

For each input, the script constructed an authorized source descriptor, called
`ExplorerProcessingPreviewService.start`, polled the child and resource guards,
and consumed the actual stage/refinement response. Candidate and refinement
counts were asserted against the known circle population. Every child was
cancelled/reaped in a `finally` block. Wall time includes child startup, source
decoding, scientific execution and response serialization. RSS was sampled
every 10 ms; it can miss short-lived peaks.

| Frame | Candidates / refinements | Wall time | Sampled peak child RSS | JSON response |
|---|---:|---:|---:|---:|
| 512 × 512 | 16 / 16 | 0.762 s | 116.4 MiB | 38,086 bytes |
| 1024 × 1024 | 64 / 64 | 0.810 s | 134.5 MiB | 132,803 bytes |
| 2048 × 2048 | 256 / 256 | 1.021 s | 204.0 MiB | 500,221 bytes |

The last input's segmentation ROI recording took about 16.5 ms and refinement
about 145.0 ms in the returned scientific-stage timings. The remaining wall
time includes interpreter/library startup and adapter work. Sparse,
high-contrast, readily compressible inputs make these numbers unsuitable for
predicting arbitrary image latency or memory use.

## Remaining measurements

Dense representative imagery, high-entropy color/uint16 images, v1/v3 heuristic
costs, auxiliary correction/model bindings, concurrent previews and memory
pressure still require separate workload-specific measurements. No full user
movie was processed for this check. Production queue, storage codecs,
checkpoint publication and recovery were not involved.
