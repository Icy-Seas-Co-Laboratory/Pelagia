"""Bounded operational projections for independently scheduled preset evidence."""
from __future__ import annotations

import json
from typing import Any, Sequence


class PresetMlStatusRepository:
    def __init__(self, repository: Any):
        self.repository = repository
        self.schema = repository.schema

    def jobs(self, *, project_id: str, job_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        if not job_ids:
            return {}
        with self.repository.connect() as connection:
            rows = connection.execute(f"""WITH requested AS (SELECT unnest(%s::uuid[]) AS job_id)
                SELECT requested.job_id, handoff.*, child.status::text AS consumer_status,
                    child.control_reason, child.error_message,
                    producer.status::text AS producer_status
                FROM requested JOIN LATERAL (
                    SELECT h.* FROM {self.schema}.preset_ml_handoffs h
                    WHERE h.project_id=%s AND (h.request_job_id=requested.job_id
                        OR h.producer_job_id=requested.job_id OR h.consumer_job_id=requested.job_id
                        OR EXISTS (SELECT 1 FROM {self.schema}.preset_ml_handoff_requests link
                            WHERE link.project_id=h.project_id AND link.handoff_id=h.id
                                AND link.request_job_id=requested.job_id))
                    ORDER BY (h.request_job_id=requested.job_id) DESC,
                        h.created_at DESC,h.id DESC LIMIT 1
                ) handoff ON TRUE
                JOIN {self.schema}.processing_jobs producer ON producer.id=handoff.producer_job_id
                    AND producer.project_id=handoff.project_id
                LEFT JOIN {self.schema}.processing_jobs child ON child.id=handoff.consumer_job_id
                    AND child.project_id=handoff.project_id""", (list(job_ids), project_id)).fetchall()
        return {str(row['job_id']): self._view(row) for row in rows}

    def assets(self, *, project_id: str, requests: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        if not requests:
            return {}
        with self.repository.connect() as connection:
            rows = connection.execute(f"""WITH requested AS (
                    SELECT * FROM jsonb_to_recordset(%s::jsonb) AS item(
                        asset_id uuid,job_id uuid,generation_id uuid,model_ref text,fingerprint text))
                SELECT requested.asset_id,handoff.*, child.status::text AS consumer_status,
                    child.control_reason,child.error_message,producer.status::text AS producer_status
                FROM requested JOIN LATERAL (
                    SELECT h.* FROM {self.schema}.preset_ml_handoffs h
                    JOIN {self.schema}.processing_jobs source ON source.id=h.producer_job_id
                        AND source.project_id=h.project_id
                    WHERE h.project_id=%s AND source.asset_id=requested.asset_id
                        AND (h.request_job_id=requested.job_id OR h.producer_job_id=requested.job_id
                            OR EXISTS (SELECT 1 FROM {self.schema}.preset_ml_handoff_requests link
                                WHERE link.project_id=h.project_id AND link.handoff_id=h.id
                                    AND link.request_job_id=requested.job_id))
                        AND h.pinned_target->>'model_ref'=requested.model_ref
                        AND h.pinned_target->>'model_fingerprint_sha256'=requested.fingerprint
                        AND (requested.generation_id IS NULL OR EXISTS (
                            SELECT 1 FROM {self.schema}.preset_ml_handoff_units unit
                            WHERE unit.project_id=h.project_id AND unit.handoff_id=h.id
                                AND unit.generation_id=requested.generation_id))
                    ORDER BY h.created_at DESC,h.id DESC LIMIT 1
                ) handoff ON TRUE
                JOIN {self.schema}.processing_jobs producer ON producer.id=handoff.producer_job_id
                    AND producer.project_id=handoff.project_id
                LEFT JOIN {self.schema}.processing_jobs child ON child.id=handoff.consumer_job_id
                    AND child.project_id=handoff.project_id""", (json.dumps(requests), project_id)).fetchall()
        return {str(row['asset_id']): self._view(row) for row in rows}

    @staticmethod
    def _view(row: dict[str, Any]) -> dict[str, Any]:
        consumer = row.get('consumer_status')
        producer = row.get('producer_status')
        if row['status'] == 'complete':
            state = 'complete'
        elif row['status'] == 'cancelled' or consumer == 'cancelled':
            state = 'cancelled'
        elif consumer in {'failed', 'dead_lettered'}:
            state = 'failed'
        elif consumer == 'paused' or producer == 'paused':
            state = 'paused'
        elif row.get('control_reason') == 'dependency_wait:oracle_builder':
            state = 'waiting_for_oracle'
        elif consumer in {'leased', 'working'}:
            state = 'running'
        elif producer in {'failed', 'dead_lettered', 'cancelled'} and row['status'] == 'open':
            state = 'waiting_for_producer'
        else:
            state = 'queued'
        return {
            'handoff_id': str(row['id']), 'state': state,
            'producer_job_id': str(row['producer_job_id']),
            'consumer_job_id': str(row['consumer_job_id']) if row.get('consumer_job_id') else None,
            'producer_closed': row.get('producer_closed_at') is not None,
            'completed_checkpoints': int(row.get('completed_checkpoint_count') or 0),
            'checkpoint_count': int(row.get('checkpoint_count') or 0),
            'completed_observations': int(row.get('completed_observation_count') or 0),
            'observation_count': int(row.get('observation_count') or 0),
            'inference_run_id': str(row['inference_run_id']) if row.get('inference_run_id') else None,
            'error_message': row.get('error_message'),
        }
