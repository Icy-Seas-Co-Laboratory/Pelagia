# ML evidence in Review

Pelagia shows the most recent successful recorded evidence packet for each ROI.
This is automatic: you do not need to choose an inference run to see available
evidence.

The thumbnail badge and inspector can show two independent signals:

| Signal | Meaning |
| --- | --- |
| Classifier | The model's predicted label and class probability. |
| Prototype | The nearest prototype label and its similarity. |

When those labels differ, Pelagia marks the ROI as a disagreement. A
disagreement is a useful review queue, not an error and not a human label.

Use the ML filter to limit results by model, evidence coverage, confidence,
similarity, or disagreement. Confidence filters use probabilities from 0 to 1
(for example, `0.8` means 80%); thumbnail badges display percentages. Prototype
similarity has its own model-defined scale. Selecting a model compares evidence from that
model source; its identity is the model artifact and fingerprint, not an
individual inference execution.

Evidence records provenance and does not overwrite human annotation. Missing
evidence means no compatible recorded result is available for that ROI, not
that the ROI has been classified as negative.
