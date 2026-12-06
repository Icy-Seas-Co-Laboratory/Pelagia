"""Regression coverage for server-side global list ordering."""

from __future__ import annotations

import uuid

import pytest

from test_postgres import postgres_repo  # noqa: F401


def test_projects_and_users_sort_across_offset_pages(postgres_repo):
    projects = [postgres_repo.create_project(key, project_name=name) for key, name in
                ((f"z-{uuid.uuid4().hex}", "Alpha"), (f"a-{uuid.uuid4().hex}", "Zulu"), (f"m-{uuid.uuid4().hex}", "Middle"))]
    rows = postgres_repo.list_projects(active_only=False, limit=2, offset=0, sort="project_name", direction="asc")
    selected = {str(item["id"]) for item in projects}
    ordered = [item["project_name"] for item in rows if str(item["id"]) in selected]
    rows2 = postgres_repo.list_projects(active_only=False, limit=10, offset=0, sort="project_name", direction="desc")
    ordered_desc = [item["project_name"] for item in rows2 if str(item["id"]) in selected]
    assert ordered == sorted(ordered)[:2]
    assert ordered_desc == sorted(ordered_desc, reverse=True)
    users = [postgres_repo.create_user(f"sort-user-{uuid.uuid4().hex}", display_name=name) for name in ("Zulu", "Alpha", "Middle")]
    for user in users:
        postgres_repo.add_project_member(str(user["id"]), str(projects[0]["id"]), role="viewer")
    listed = postgres_repo.list_users(project_id=str(projects[0]["id"]), sort="display_name", direction="asc", limit=10)
    names = [row["display_name"] for row in listed if str(row["id"]) in {str(u["id"]) for u in users}]
    assert names == sorted(names)
    with pytest.raises(ValueError):
        postgres_repo.list_users(project_id=str(projects[0]["id"]), sort="nope")


def test_exports_sort_and_remain_project_scoped(postgres_repo):
    project = postgres_repo.create_project(f"sort-export-{uuid.uuid4().hex}")
    other = postgres_repo.create_project(f"sort-export-other-{uuid.uuid4().hex}")
    artifacts = [postgres_repo.create_export_artifact(project_id=str(project["id"]), request={"i": i}) for i in range(3)]
    postgres_repo.create_export_artifact(project_id=str(other["id"]), request={"other": True})
    for index, artifact in enumerate(artifacts):
        postgres_repo.update_export_artifact(str(artifact["id"]), project_id=str(project["id"]), status=("queued", "succeeded", "failed")[index], size_bytes=(30, 10, 20)[index])
    asc = postgres_repo.list_export_artifacts(project_id=str(project["id"]), sort="byte_size", direction="asc", limit=2)
    desc = postgres_repo.list_export_artifacts(project_id=str(project["id"]), sort="byte_size", direction="desc", limit=3)
    assert [row["size_bytes"] for row in asc] == [10, 20]
    assert [row["size_bytes"] for row in desc] == [30, 20, 10]
    with pytest.raises(ValueError):
        postgres_repo.list_export_artifacts(project_id=str(project["id"]), sort="nope")
    assert all(str(row["project_id"]) == str(project["id"]) for row in desc)
