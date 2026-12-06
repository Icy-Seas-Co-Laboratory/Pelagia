"""Project controlled-vocabulary and immutable Review tag APIs."""

from __future__ import annotations
from datetime import datetime
from typing import Any, Literal
from uuid import UUID
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ...services.taxonomy import default_registry_vocabulary
from ...storage.review_vocabularies import (
    ReviewVocabularyRepository,
    VocabularyConflict,
)
from ..auth import require_project_manager, require_project_read, require_project_write
from ._common import get_repository
from ...storage.observation_visibility import require_visible_observation

router = APIRouter(tags=["v2 vocabulary"])


class ConceptInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stable_concept_id: str = Field(min_length=1, max_length=200)
    kind: Literal["taxonomy", "target_tag", "image_tag"]
    name: str = Field(min_length=1, max_length=200)
    display_name: str | None = Field(default=None, max_length=200)
    parent_concept_id: UUID | None = None
    parent_stable_concept_id: str | None = Field(
        default=None, min_length=1, max_length=200
    )
    selectable: bool = True
    exclusive_within_parent: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class VocabularyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    use_builtin: bool = False
    source_key: str | None = Field(default=None, max_length=300)
    manifest: dict[str, Any] = Field(default_factory=dict)
    concepts: list[ConceptInput] = Field(default_factory=list, max_length=10_000)


class ConceptPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=200)
    display_name: str | None = Field(default=None, max_length=200)
    selectable: bool | None = None
    exclusive_within_parent: bool | None = None
    metadata: dict[str, Any] | None = None
    parent_concept_id: UUID | None = None
    deprecated_at: datetime | None = None


class VocabularyFork(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=200)


class Vocabulary(BaseModel):
    id: UUID
    project_id: UUID
    source_key: str | None = None
    name: str
    state: str
    revision: int
    manifest: dict[str, Any]
    created_at: datetime
    published_at: datetime | None = None


class VocabularyDetail(Vocabulary):
    concepts: list[dict[str, Any]] = []


class Tags(BaseModel):
    tags: list[dict[str, Any]]


class TagChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["add", "remove"]
    concept_ids: list[UUID] = Field(min_length=1, max_length=100)
    expected_assertion_ids: list[UUID] | None = Field(default=None, max_length=500)


class DescriptorChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["target_tag", "image_tag"]
    names: list[str] = Field(min_length=1, max_length=100)
    expected_assertion_ids: list[UUID] | None = Field(default=None, max_length=500)


class DescriptorCatalog(BaseModel):
    concepts: list[dict[str, Any]]


class DescriptorResult(Tags):
    concepts: list[dict[str, Any]]


def _actor(auth):
    try:
        return str(UUID(auth.user_id))
    except (ValueError, TypeError):
        return None


def _http(exc: Exception):
    if isinstance(exc, KeyError):
        return HTTPException(404, "Resource unavailable in this project.")
    if isinstance(exc, VocabularyConflict):
        return HTTPException(409, str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(422, str(exc))
    return exc


@router.get("/vocabularies", response_model=list[Vocabulary])
def list_vocabularies(request: Request):
    auth = require_project_read(request)
    return ReviewVocabularyRepository(get_repository(request)).list_revisions(
        project_id=auth.project_id
    )


@router.post("/vocabularies", response_model=Vocabulary, status_code=201)
def create_vocabulary(request: Request, body: VocabularyCreate):
    auth = require_project_manager(request)
    repo = ReviewVocabularyRepository(get_repository(request))
    manifest = dict(body.manifest)
    source = body.source_key
    try:
        concepts = [concept.model_dump(mode="json") for concept in body.concepts]
        if body.use_builtin:
            builtin = default_registry_vocabulary()
            manifest = {
                **manifest,
                "builtin": builtin["vocabulary"],
                "catalog_key": builtin["catalog_key"],
            }
            source = builtin["catalog_key"]
            for group, kind in (
                ("taxonomy", "taxonomy"),
                ("target_tags", "target_tag"),
                ("image_tags", "image_tag"),
            ):
                for node in builtin[group]["nodes"]:
                    concepts.append(
                        {
                            "stable_concept_id": node["id"],
                            "kind": kind,
                            "name": node["name"],
                            "display_name": node.get("display_name"),
                            "parent_stable_concept_id": node.get("parent_id"),
                            "selectable": node.get("selectable", True),
                            "exclusive_within_parent": node.get(
                                "exclusive_within_parent", False
                            ),
                            "metadata": node,
                        }
                    )
        return repo.create_revision_with_concepts(
            project_id=auth.project_id,
            name=body.name.strip(),
            source_key=source,
            manifest=manifest,
            concepts=concepts,
            actor_user_id=_actor(auth),
            actor_username=auth.username,
        )
    except Exception as exc:
        raise _http(exc)


@router.get("/vocabularies/{vocabulary_id}", response_model=VocabularyDetail)
def get_vocabulary(request: Request, vocabulary_id: UUID):
    auth = require_project_read(request)
    row = ReviewVocabularyRepository(get_repository(request)).get_revision(
        project_id=auth.project_id, vocabulary_id=str(vocabulary_id)
    )
    if row is None:
        raise HTTPException(404, "Resource unavailable in this project.")
    return row


@router.post(
    "/vocabularies/{vocabulary_id}/concepts", response_model=dict, status_code=201
)
def add_concept(request: Request, vocabulary_id: UUID, body: ConceptInput):
    auth = require_project_manager(request)
    try:
        return ReviewVocabularyRepository(get_repository(request)).add_concept(
            project_id=auth.project_id,
            vocabulary_id=str(vocabulary_id),
            concept=body.model_dump(mode="json"),
        )
    except Exception as exc:
        raise _http(exc)


@router.patch(
    "/vocabularies/{vocabulary_id}/concepts/{concept_id}", response_model=dict
)
def edit_concept(
    request: Request, vocabulary_id: UUID, concept_id: UUID, body: ConceptPatch
):
    auth = require_project_manager(request)
    try:
        return ReviewVocabularyRepository(get_repository(request)).edit_concept(
            project_id=auth.project_id,
            vocabulary_id=str(vocabulary_id),
            concept_id=str(concept_id),
            changes=body.model_dump(exclude_unset=True, mode="json"),
        )
    except Exception as exc:
        raise _http(exc)


@router.post(
    "/vocabularies/{vocabulary_id}/fork", response_model=Vocabulary, status_code=201
)
def fork_vocabulary(request: Request, vocabulary_id: UUID, body: VocabularyFork):
    auth = require_project_manager(request)
    try:
        return ReviewVocabularyRepository(get_repository(request)).fork(
            project_id=auth.project_id,
            vocabulary_id=str(vocabulary_id),
            name=body.name or "Forked vocabulary",
            actor_user_id=_actor(auth),
            actor_username=auth.username,
        )
    except Exception as exc:
        raise _http(exc)


@router.post("/vocabularies/{vocabulary_id}/publish", response_model=Vocabulary)
def publish(request: Request, vocabulary_id: UUID):
    auth = require_project_manager(request)
    try:
        return ReviewVocabularyRepository(get_repository(request)).publish(
            project_id=auth.project_id, vocabulary_id=str(vocabulary_id)
        )
    except Exception as exc:
        raise _http(exc)


@router.get("/descriptors", response_model=DescriptorCatalog)
def descriptor_catalog(request: Request):
    auth = require_project_read(request)
    return {"concepts": ReviewVocabularyRepository(get_repository(request)).descriptor_choices(
        project_id=auth.project_id,
    )}


@router.post("/observations/{observation_id}/descriptors", response_model=DescriptorResult)
def add_descriptors(request: Request, observation_id: UUID, body: DescriptorChange):
    auth = require_project_write(request)
    try:
        return ReviewVocabularyRepository(get_repository(request)).add_descriptors(
            project_id=auth.project_id, observation_id=str(observation_id),
            kind=body.kind, names=body.names,
            actor_user_id=_actor(auth), actor_username=auth.username,
            expected_current_ids=None if body.expected_assertion_ids is None else [str(value) for value in body.expected_assertion_ids],
        )
    except Exception as exc:
        raise _http(exc)


@router.get("/observations/{observation_id}/tags", response_model=Tags)
def tags(request: Request, observation_id: UUID):
    auth = require_project_read(request)
    try:
        require_visible_observation(get_repository(request), project_id=auth.project_id, observation_id=str(observation_id))
    except KeyError as exc:
        raise HTTPException(404, "Observation unavailable in this project.") from exc
    return {
        "tags": ReviewVocabularyRepository(get_repository(request)).tags(
            project_id=auth.project_id, observation_id=str(observation_id)
        )
    }


@router.put("/observations/{observation_id}/tags", response_model=Tags)
def change_tags(request: Request, observation_id: UUID, body: TagChange):
    auth = require_project_write(request)
    try:
        require_visible_observation(get_repository(request), project_id=auth.project_id, observation_id=str(observation_id))
    except KeyError as exc:
        raise HTTPException(404, "Observation unavailable in this project.") from exc
    try:
        ReviewVocabularyRepository(get_repository(request)).apply_tags(
            project_id=auth.project_id,
            observation_id=str(observation_id),
            concept_ids=[str(value) for value in body.concept_ids],
            action=body.action,
            actor_user_id=_actor(auth),
            actor_username=auth.username,
            expected_current_ids=None
            if body.expected_assertion_ids is None
            else [str(value) for value in body.expected_assertion_ids],
        )
        return {
            "tags": ReviewVocabularyRepository(get_repository(request)).tags(
                project_id=auth.project_id, observation_id=str(observation_id)
            )
        }
    except Exception as exc:
        raise _http(exc)
