"""Project-scoped Review collection catalog and explicit ROI working sets."""
from __future__ import annotations
from uuid import UUID
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from ...storage.review_collections import CollectionRenameConflict, ReviewCollectionRepository
from ...storage.selection_operations import SelectionOperationRepository, SelectionOperationConflict
from ...domain import PipelineStage
from ..auth import require_project_read, require_project_write
from ._common import get_repository
from ...storage.observation_visibility import require_visible_observation
router = APIRouter(tags=["v2 collections"])
class CreateCollection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=160)
class RenameCollection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=160)
    expected_name: str = Field(min_length=1, max_length=160)
class DeleteCollection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_name: str = Field(min_length=1, max_length=160)
class CollectionOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID; selection_id: UUID; action: str = Field(pattern="^(add|remove|copy|move)$"); source_collection_id: UUID | None = None
class MembershipChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(pattern="^(add|remove)$")
    expected_collection_ids: list[UUID] = Field(default_factory=list, max_length=250)
def _actor(auth):
    try: return str(UUID(auth.user_id))
    except (TypeError, ValueError): return None
@router.get('/collections')
def collections(request: Request, q: str | None = Query(None, max_length=160), after_name: str | None = Query(None, max_length=160), after_id: UUID | None = None, limit: int = Query(100, ge=1, le=250)):
    if (after_name is None) != (after_id is None): raise HTTPException(422,'after_name and after_id must be supplied together.')
    auth=require_project_read(request); rows=ReviewCollectionRepository(get_repository(request)).list(project_id=auth.project_id,query=q,after_name=after_name,after_id=None if after_id is None else str(after_id),limit=limit+1); page=rows[:limit]; last=page[-1] if len(rows)>limit else None; return {'collections':page,'next_after_name':None if last is None else last['name'],'next_after_id':None if last is None else last['id']}
@router.get('/collections/{collection_id}')
def collection(request: Request, collection_id: UUID):
    auth=require_project_read(request)
    row=ReviewCollectionRepository(get_repository(request)).get(project_id=auth.project_id,collection_id=str(collection_id))
    if row is None: raise HTTPException(404,'Collection unavailable in this project.')
    return row
@router.patch('/collections/{collection_id}')
def rename_collection(request: Request, collection_id: UUID, body: RenameCollection):
    auth=require_project_write(request)
    try:
        return ReviewCollectionRepository(get_repository(request)).rename(
            project_id=auth.project_id, collection_id=str(collection_id),
            expected_name=body.expected_name, name=body.name,
        )
    except KeyError as exc:
        raise HTTPException(404, 'Collection unavailable in this project.') from exc
    except CollectionRenameConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
@router.delete('/collections/{collection_id}')
def delete_collection(request: Request, collection_id: UUID, body: DeleteCollection):
    """Delete one collection tag without deleting its scientific source records."""
    auth=require_project_write(request)
    try:
        return ReviewCollectionRepository(get_repository(request)).delete(
            project_id=auth.project_id, collection_id=str(collection_id), expected_name=body.expected_name,
        )
    except KeyError as exc:
        raise HTTPException(404, 'Collection unavailable in this project.') from exc
    except CollectionRenameConflict as exc:
        raise HTTPException(409, str(exc)) from exc
@router.post('/collections', status_code=201)
def create(request: Request, body: CreateCollection):
    auth=require_project_write(request)
    try: return ReviewCollectionRepository(get_repository(request)).create(project_id=auth.project_id,name=body.name,actor_user_id=_actor(auth),actor_username=auth.username)
    except ValueError as exc: raise HTTPException(422,str(exc)) from exc
@router.get('/collections/{collection_id}/members/assets')
def assets(request: Request, collection_id: UUID, after_position: int | None = Query(None,ge=0), limit: int = Query(100,ge=1,le=200)):
    auth=require_project_read(request); rows=ReviewCollectionRepository(get_repository(request)).list_member_assets(project_id=auth.project_id,collection_id=str(collection_id),after_position=after_position,limit=limit+1); page=rows[:limit]; return {'collection_id':collection_id,'assets':page,'next_after_position':page[-1]['position'] if len(rows)>limit else None}
@router.get('/observations/{observation_id}/collections')
def observation_collections(request: Request, observation_id: UUID):
    auth=require_project_read(request)
    try:
        require_visible_observation(get_repository(request), project_id=auth.project_id, observation_id=str(observation_id))
    except KeyError as exc:
        raise HTTPException(404, "Observation unavailable in this project.") from exc
    return {'collections': ReviewCollectionRepository(get_repository(request)).observation_collections(project_id=auth.project_id,observation_id=str(observation_id))}
@router.put('/observations/{observation_id}/collections')
def change_observation_collection(request: Request, observation_id: UUID, collection_id: UUID, body: MembershipChange):
    auth=require_project_write(request); store=ReviewCollectionRepository(get_repository(request))
    try:
        require_visible_observation(get_repository(request), project_id=auth.project_id, observation_id=str(observation_id))
    except KeyError as exc:
        raise HTTPException(404, "Observation unavailable in this project.") from exc
    with store.repository.connect() as connection, connection.cursor() as cursor:
        try:
            # Serialize compare-and-set with all membership writes for this ROI.
            cursor.execute(f"SELECT id FROM {store.repository.schema}.versioned_refined_rois WHERE id=%s AND project_id=%s FOR UPDATE", (str(observation_id),auth.project_id))
            if cursor.fetchone() is None: raise KeyError(observation_id)
            cursor.execute(f"SELECT collection_id FROM {store.repository.schema}.review_collection_members WHERE project_id=%s AND versioned_observation_id=%s FOR UPDATE", (auth.project_id,str(observation_id)))
            if {str(row['collection_id']) for row in cursor.fetchall()} != {str(value) for value in body.expected_collection_ids}:
                connection.rollback(); raise HTTPException(409,'Collection membership changed; refresh before retrying.')
            changed=store.apply_member_in_cursor(cursor,project_id=auth.project_id,collection_id=str(collection_id),observation_id=str(observation_id),action=body.action,source_collection_id=None,actor_user_id=_actor(auth),actor_username=auth.username); connection.commit()
        except (KeyError, ValueError) as exc: connection.rollback(); raise HTTPException(404,'Collection unavailable in this project.') from exc
    return {'changed':changed,'collections':store.observation_collections(project_id=auth.project_id,observation_id=str(observation_id))}
@router.post('/collections/{collection_id}/operations',status_code=202)
def submit(request: Request, collection_id: UUID, body: CollectionOperation):
    auth=require_project_write(request)
    if body.action=='move' and body.source_collection_id is None: raise HTTPException(422,'Move requires source_collection_id.')
    repository=get_repository(request); kind=f'collection_{body.action}'
    try:
        operations=SelectionOperationRepository(repository); operation=operations.submit(project_id=auth.project_id,selection_id=str(body.selection_id),request_id=str(body.request_id),kind=kind,request={'collection_id':str(collection_id),'source_collection_id':None if body.source_collection_id is None else str(body.source_collection_id)},actor_user_id=_actor(auth),actor_username=auth.username)
        if operation.get('job_id') is None:
            job=repository.create_job(PipelineStage.FEATURE_SPACE_ANALYSIS,project_id=auth.project_id,payload={'selection_operation_id':str(operation['id']),'total_count':operation['total_count']},summary='Review collection operation',submitted_by_user_id=_actor(auth),submitted_by_username=auth.username,idempotency_key=f"review-selection-operation:{operation['id']}")
            operation=operations.set_job(project_id=auth.project_id,operation_id=str(operation['id']),job_id=str(job['id']))
        return operation
    except KeyError as exc: raise HTTPException(404,'Frozen selection unavailable in this project.') from exc
    except SelectionOperationConflict as exc: raise HTTPException(409,str(exc)) from exc
