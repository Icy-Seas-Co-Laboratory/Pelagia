# Choosing a thresholding method

Thresholding turns the preprocessed intensity image into the first binary foreground mask. It directly affects which objects become ROI candidates, so compare the mask against several representative frames before saving a preset.

Pelagia normalizes foreground polarity during preprocessing: thresholding expects foreground pixels to be brighter than the background. The Explorer preview is kept in memory and does not replace Production products.

## Methods

| Method | Best starting point | Important behavior |
| --- | --- | --- |
| Manual | Stable illumination and a known intensity cutoff | Uses one fixed cutoff. It is easy to interpret but sensitive to illumination drift. |
| Otsu | A frame with separable foreground and background intensities | Chooses a global cutoff from the frame histogram. The maximum threshold can cap that value. |
| Bounded Otsu | Otsu occasionally selects background noise or nearly the whole frame | Adds minimum-contrast and maximum-foreground safeguards. A frame above the foreground-fraction limit yields an empty mask rather than a misleading near-full mask. |
| Bounded Otsu + Canny | Objects need both filled regions and edge support | Starts with bounded Otsu and optionally adds Canny edges. If the bounded Otsu safeguard returns an empty mask, edge support is not added. |
| Canny | Object boundaries are more reliable than absolute intensity | Produces an edge mask after optional Gaussian blur. It does not produce a filled intensity region by itself. |
| Adaptive mean / Gaussian | Illumination varies within a frame | Computes local cutoffs. Block size controls the neighborhood; `C` shifts the local cutoff. |
| Percentile background | Background intensity is stable as a distribution, not a fixed value | Estimates a background percentile and adds a minimum contrast. |
| Hysteresis | Weak foreground should count only when connected to strong foreground | Keeps weak-threshold components only when they contain a strong-threshold seed. |
| Sobel edges | Gradient magnitude is the feature of interest | Thresholds Sobel gradient magnitude, either by a fixed value or a percentile. |

`Auto` is retained for compatibility. In immutable presets it resolves to Otsu because the transient threshold override is absent.

## A practical comparison

1. Pick frames that include typical objects, weak objects, background variation and acquisition artifacts.
2. Compare the threshold mask, not only the overlaid source image.
3. Check whether later mask augmentation is repairing small defects or compensating for a systematically unsuitable threshold.
4. Inspect candidate counts and object boundaries across frames before saving the preset.

Changing a threshold method retains the saved parameters for the other methods. Those inactive values do not affect the current preview.

## Scientific boundary

Non-`uint8` images are normalized to 8-bit for candidate thresholding. Refinement may still use original intensity units, so a displayed threshold value is not automatically comparable across source dtypes or preprocessing recipes.

Implementation references: `Pelagia/processing/frame_threshold.py` and `Pelagia/processing/segmentation_options.py`.
