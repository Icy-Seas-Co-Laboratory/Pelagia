"""Unpublished import rows cannot be accessed through public Review surfaces."""
from hashlib import sha256
from uuid import uuid4
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from Pelagia.api.routes.v2 import router
from Pelagia.services.context import AppContext
from Pelagia.services.roi_interchange import import_roi_dataset
from Pelagia.storage.review_collections import ReviewCollectionRepository
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401
from test_roi_interchange_postgres import _source, _operation


def test_staged_import_is_hidden_from_reads_writes_freezes_and_membership(postgres_repo,tmp_path):
    repository=postgres_repo
    project=str(repository.create_project(f'staged-import-{uuid4().hex}')['id'])
    source=tmp_path/'staged.sqlite'; _source(source)
    operation=_operation(repository,project,source)
    def stop(completed,total,message):
        if completed==total: raise RuntimeError('Stop before publication')
    with pytest.raises(RuntimeError,match='Stop before publication'):
        import_roi_dataset(repository,source,project_id=project,import_id=operation,collection_name='Staged',actor_user_id=None,actor_username='tester',duplicate_policy='reject',mask_policy='preserve',mask_preset_revision_id=None,expected_source_sha256=sha256(source.read_bytes()).hexdigest(),progress_callback=stop)
    with repository.connect() as connection:
        staged=connection.execute(f'SELECT id,generation_id FROM {repository.schema}.versioned_refined_rois WHERE project_id=%s',(project,)).fetchone()
    assert staged is not None
    observation=str(staged['id'])
    app=FastAPI();app.include_router(router);app.state.context=AppContext(config=repository.config,repository=repository)
    client=TestClient(app);headers=_authorization(repository,project,'manager')
    for suffix in ['', '/context','/image','/tags','/collections']:
        response=client.get(f'/v2/observations/{observation}{suffix}',headers=headers)
        assert response.status_code==404,(suffix,response.text)
    for scope in [{'population':'retained'},{'generation_id':str(staged['generation_id'])}]:
        response=client.post('/v2/query/observations',headers=headers,json=scope)
        assert response.status_code in {200,404},response.text
        if response.status_code==200: assert response.json()['observations']==[]
    frozen=client.post('/v2/selections/observations',headers=headers,json={'request_id':str(uuid4()),'observation_ids':[observation]})
    assert frozen.status_code in {404,422},frozen.text
    catalog=ReviewCollectionRepository(repository)
    collection=catalog.create(project_id=project,name='Public',actor_user_id=None,actor_username='test')
    with repository.connect() as connection,connection.cursor() as cursor:
        assert catalog.attach_members_in_cursor(cursor,project_id=project,collection_id=str(collection['id']),observation_ids=[observation])['applied']==0
        connection.commit()
    response=client.put(f'/v2/observations/{observation}/collections?collection_id={collection["id"]}',headers=headers,json={'action':'add','expected_collection_ids':[]})
    assert response.status_code==404,response.text
