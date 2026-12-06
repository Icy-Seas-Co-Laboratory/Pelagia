"""Assetless imported ROIs participate in sealing without invented geometry."""
from hashlib import sha256
import sqlite3
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.domain import PipelineStage
from Pelagia.services.context import AppContext
from Pelagia.services.roi_interchange import import_roi_dataset
from Pelagia.storage.project_finalization import ProjectFinalizationRepository
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401
from test_project_finalization import _finalizable_client
from test_refinement_generations import _worker
from test_roi_interchange_postgres import _operation, _source


def _import(repository, project_id, path, *, geometry=True):
    _source(path)
    operation = _operation(repository, str(project_id), path)
    result = import_roi_dataset(
        repository, path, project_id=str(project_id), import_id=operation,
        collection_name='Imported source collection', actor_user_id=None,
        actor_username='import fixture', duplicate_policy='reject',
        mask_policy='preserve', mask_preset_revision_id=None,
        expected_source_sha256=sha256(path.read_bytes()).hexdigest(),
    )
    if not geometry:
        with repository.connect() as connection:
            connection.execute(f'UPDATE {repository.schema}.versioned_refined_rois SET bbox_x=NULL,bbox_y=NULL,bbox_w=NULL,bbox_h=NULL,crop_bbox_x=NULL,crop_bbox_y=NULL,crop_bbox_w=NULL,crop_bbox_h=NULL,area=NULL,perimeter=NULL,major_axis_length=NULL,minor_axis_length=NULL WHERE project_id=%s', (project_id,))
            connection.commit()
    return result


def _client(repository, project):
    app=FastAPI(); app.include_router(router)
    app.state.context=AppContext(config=repository.config, repository=repository)
    return TestClient(app), _authorization(repository, project, 'manager')


def _seal(client, headers, repository, *, geometry=False):
    preview=client.get('/v2/project-finalization/preview',headers=headers)
    assert preview.status_code==200,preview.text
    assert preview.json()['ready_to_finalize'],preview.json()
    if geometry:
        ProjectFinalizationRepository(repository).seal(
            project_id=preview.json()['lifecycle']['project_id'], request_id=uuid4(),
            expected_revision=preview.json()['lifecycle']['revision'],
            requested_by_user_id=None, requested_by_username='import-geometry-test',
            recipes={'geometry_pca': {'required': True},
                     'embedding_umap_hdbscan': False,
                     'model_embedding_artifacts': {'enabled': False}},
        )
    else:
        response=client.post('/v2/project-finalizations',headers=headers,json={
            'request_id':str(uuid4()),'expected_lifecycle_revision':preview.json()['lifecycle']['revision'],
            'include_embedding_analysis':False,
        })
        assert response.status_code==202,response.text
    assert _worker(repository).run_once(stages=[PipelineStage.FEATURE_SPACE_ANALYSIS])==1
    finalization=client.get('/v2/project-finalization',headers=headers).json()
    assert finalization['lifecycle']['state']=='finalized',finalization
    return finalization


def test_import_only_project_seals_exact_assetless_population_and_thaws(postgres_repo,tmp_path):
    project=postgres_repo.create_project(f'import-finalize-{uuid4().hex}')['id']
    _import(postgres_repo,project,tmp_path/'known.sqlite')
    client,headers=_client(postgres_repo,project)
    state=_seal(client,headers,postgres_repo)
    assert state['finalization']['observation_count']==1
    assert state['finalization']['asset_count']==0
    with postgres_repo.connect() as connection:
        rows=connection.execute(f'SELECT asset_id FROM {postgres_repo.schema}.project_finalization_observations WHERE project_id=%s',(project,)).fetchall()
    assert rows==[{'asset_id':None}]
    finalization_id=state['finalization']['id']
    response=client.post(f'/v2/project-finalizations/{finalization_id}/thaw',headers=headers,json={
        'request_id':str(uuid4()),'expected_lifecycle_revision':state['lifecycle']['revision'],
    })
    assert response.status_code==200,response.text
    assert response.json()['finalization']['status']=='archived'
    reopened=client.get('/v2/project-finalization',headers=headers).json()
    assert reopened['lifecycle']['state']=='open'
    assert reopened['finalization'] is None
    products=client.get(f'/v2/project-finalizations/{finalization_id}/products',headers=headers).json()['products']
    # The current built-in recipe may legitimately create no analysis product
    # for an assetless, evidence-free import. Any product that was created must
    # remain inspectable as archived after thaw.
    assert all(product['status']=='archived' for product in products)


def test_unknown_import_geometry_is_not_pca_imputed_as_observed_zero(postgres_repo,tmp_path):
    project=postgres_repo.create_project(f'import-unknown-{uuid4().hex}')['id']
    _import(postgres_repo,project,tmp_path/'unknown.sqlite',geometry=False)
    client,headers=_client(postgres_repo,project)
    state=_seal(client,headers,postgres_repo,geometry=True)
    products=client.get(f"/v2/project-finalizations/{state['finalization']['id']}/products",headers=headers).json()['products']
    geometry=next(product for product in products if product['product_key']=='geometry_pca')
    assert geometry['status']=='unavailable'
    assert geometry['point_count']==0
    assert geometry['manifest']['geometry_eligible_count']==0
    assert geometry['manifest']['excluded_unknown_geometry_count']==1


def test_mixed_native_and_imported_seal_counts_each_observation_once(postgres_repo,tmp_path):
    client,project,_,_,headers,_,_=_finalizable_client(postgres_repo)
    _import(postgres_repo,project,tmp_path/'mixed.sqlite')
    state=_seal(client,headers,postgres_repo)
    assert state['finalization']['observation_count']==3
    assert state['finalization']['asset_count']==1
