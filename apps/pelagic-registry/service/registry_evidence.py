"""Read-only evidence projection shared by browse, ordering, and inspection."""

from __future__ import annotations

import sqlite3
from typing import Any

# Both the stored workspace packet and the image-inference response use named
# prototype blocks. Nearest-neighbor similarity is a separate scalar.
_PACKET = "(CASE WHEN json_valid(e.packet_json) THEN e.packet_json ELSE '{}' END)"
PROTOTYPE_SCORE = f"""coalesce(
    json_extract({_PACKET}, '$.prototype.nearest_similarity'),
    json_extract({_PACKET}, '$.prototype_similarity.nearest_similarity'),
    json_extract({_PACKET}, '$.evidence.prototype.nearest_similarity')
)"""
SELECT_EVIDENCE = f"""
    SELECT e.evidence_id,e.item_id,e.inference_run_id,e.created_at,
           label.name AS prediction_name,e.prediction_confidence,
           e.nearest_neighbor_similarity,
           CASE WHEN typeof({PROTOTYPE_SCORE}) IN ('real','integer')
                THEN {PROTOTYPE_SCORE} END AS prototype_similarity,
           r.name AS model_name,r.model_artifact_id,r.model_run_id,
           r.model_artifact_fingerprint_sha256,r.status AS run_status,
           e.logits_array_id,e.embedding_array_id,e.output_array_id
    FROM model_evidence e JOIN inference_runs r USING(inference_run_id)
    LEFT JOIN annotation_labels label ON label.label_id=e.predicted_label_id
"""


def evidence_rows(
    connection: sqlite3.Connection, item_ids: list[str], run_id: str | None = None
) -> dict[str, list[dict[str, Any]]]:
    if not item_ids:
        return {}
    slots = ",".join("?" for _ in item_ids)
    condition = " AND e.inference_run_id=?" if run_id else ""
    values = [*item_ids, run_id] if run_id else item_ids
    result: dict[str, list[dict[str, Any]]] = {}
    for row in connection.execute(
        f"""{SELECT_EVIDENCE} WHERE e.item_id IN ({slots}){condition}
        ORDER BY e.created_at DESC,e.evidence_id DESC""",
        values,
    ):
        result.setdefault(row["item_id"], []).append(dict(row))
    return result


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    completed = [row for row in rows if row["run_status"] == "complete"]
    predictions = [row for row in completed if row["prediction_name"]]
    best = max(
        predictions,
        key=lambda row: (
            row["prediction_confidence"]
            if row["prediction_confidence"] is not None
            else float("-inf")
        ),
        default=None,
    )
    names = sorted({row["prediction_name"] for row in predictions}, key=str.casefold)
    confidence = [
        row["prediction_confidence"]
        for row in completed
        if row["prediction_confidence"] is not None
    ]
    prototype = [
        row["prototype_similarity"]
        for row in completed
        if row["prototype_similarity"] is not None
    ]
    return {
        "count": len(rows),
        "prediction": best["prediction_name"] if best else None,
        "prediction_confidence": best["prediction_confidence"] if best else None,
        "prediction_names": names,
        "confidence": max(confidence, default=None),
        "prototype_similarity": max(prototype, default=None),
        "conflict": len({name.casefold() for name in names}) > 1,
    }
