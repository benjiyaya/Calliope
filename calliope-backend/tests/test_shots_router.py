"""Director Desk router: v2 validation, v1 migrate-on-read (no updated_at
bump), optimistic concurrency, canvas-bound stage compositions (the canvas
'3D Stage' entity), and camera-stamped captures."""

from __future__ import annotations

import base64
import json

from calliope.config import settings
from calliope.db import get_db

_PNG_DATA_URL = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()


def _db_row(shot_id: int) -> dict:
    conn = get_db(settings.db_path)
    try:
        return dict(
            conn.execute("SELECT * FROM shot_composition WHERE id = ?", (shot_id,)).fetchone()
        )
    finally:
        conn.close()


def test_post_validates_and_returns_v2(client):
    res = client.post("/api/shots", json={"title": "Standalone"})
    assert res.status_code == 200
    out = res.json()
    assert out["scene"]["version"] == 2
    assert [a["id"] for a in out["scene"]["actors"]] == ["actor-a", "actor-b"]
    assert out["created"] is True
    bad = client.post(
        "/api/shots",
        json={"title": "Bad", "scene_json": json.dumps({"version": 2, "actors": [{"id": "a", "position": [0, 0, 0], "height": 99}]})},
    )
    assert bad.status_code == 422
    assert "Invalid stage" in bad.json()["detail"]


def test_patch_validates_preserves_gates_and_409s_on_stale_base(client):
    shot = client.post("/api/shots", json={"title": "Stage"}).json()
    shot_id = shot["id"]
    scene = shot["scene"]
    scene["gates"] = {"brief": {"approved_at": "2026-01-01T00:00:00Z", "source": "ui"}}
    ok = client.patch(f"/api/shots/{shot_id}", json={"scene_json": json.dumps(scene)})
    assert ok.status_code == 200
    updated_at = ok.json()["updated_at"]
    # A PATCH that omits gates keeps the server copy.
    next_scene = ok.json()["scene"]
    next_scene.pop("gates")
    next_scene["lightingPreset"] = "cyber"
    kept = client.patch(f"/api/shots/{shot_id}", json={"scene_json": json.dumps(next_scene)})
    assert kept.status_code == 200
    assert kept.json()["scene"]["gates"]["brief"]["source"] == "ui"
    assert kept.json()["scene"]["lightingPreset"] == "cyber"
    # Invalid document → 422 naming the field.
    bad = client.patch(
        f"/api/shots/{shot_id}",
        json={"scene_json": json.dumps({**next_scene, "cameras": [{"id": "c", "position": [0, 0, 0], "target": [0, 1, 0], "fov": 500}]})},
    )
    assert bad.status_code == 422
    assert "cameras.0.fov" in bad.json()["detail"]
    # Stale base_updated_at → 409 with the server token.
    stale = client.patch(
        f"/api/shots/{shot_id}",
        json={"scene_json": json.dumps(next_scene), "base_updated_at": "1999-01-01"},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "stale_scene"
    assert stale.json()["detail"]["updated_at"] == kept.json()["updated_at"]
    assert updated_at


def test_get_migrates_legacy_v1_without_bumping_updated_at(client):
    shot = client.post("/api/shots", json={"title": "Legacy"}).json()
    shot_id = shot["id"]
    legacy = {
        "objects": [
            {"id": "fig", "name": "Figure", "type": "male", "transform": {"position": [1, 0, 0]}},
            {"id": "box", "name": "Box", "type": "cube"},
        ],
        "playback": {"duration": 6},
    }
    conn = get_db(settings.db_path)
    try:
        conn.execute("UPDATE shot_composition SET scene_json = ?, updated_at = '2025-01-01 00:00:00' WHERE id = ?", (json.dumps(legacy), shot_id))
        conn.commit()
    finally:
        conn.close()
    got = client.get(f"/api/shots/{shot_id}")
    assert got.status_code == 200
    scene = got.json()["scene"]
    assert scene["version"] == 2
    assert scene["props"][0]["kind"] == "box"
    assert got.json()["updated_at"] == "2025-01-01 00:00:00"
    # Persisted back as v2 (and the concurrency token did not move).
    row = _db_row(shot_id)
    assert json.loads(row["scene_json"])["version"] == 2
    assert row["updated_at"] == "2025-01-01 00:00:00"


def test_session_composition_is_seeded_with_a_blank_stage(client):
    sid = client.post("/api/agent/sessions", json={"title": "Scene 1", "origin": "scene"}).json()["id"]
    first = client.get(f"/api/shots/by-session/{sid}").json()
    again = client.get(f"/api/shots/by-session/{sid}").json()
    assert first["id"] == again["id"]
    assert first["scene"]["version"] == 2
    assert first["created"] is True and again["created"] is False
    assert json.loads(_db_row(first["id"])["scene_json"])["version"] == 2


def test_canvas_stage_entity_binds_one_composition(client):
    pid = client.post("/api/projects", json={"title": "Film", "idea": "x"}).json()["id"]
    canvas = client.post("/api/canvas", json={"project_id": pid}).json()["canvas"]
    node = client.post(
        f"/api/canvas/{canvas['id']}/nodes",
        json={"type": "entity", "entity_type": "stage", "x": 10, "y": 20},
    )
    assert node.status_code == 200
    node_body = node.json()
    assert node_body["type"] == "entity"
    assert node_body["entity_type"] == "stage"
    assert node_body["title"] == "3D Stage"
    comp_id = node_body["entity_id"]
    assert comp_id
    row = _db_row(comp_id)
    assert row["canvas_id"] == canvas["id"]
    assert row["project_id"] == pid
    assert json.loads(row["scene_json"])["version"] == 2
    # The composition is reachable by canvas and reused (one per canvas).
    by_canvas = client.get(f"/api/shots/by-canvas/{canvas['id']}").json()
    assert by_canvas["id"] == comp_id
    assert by_canvas["canvas_id"] == canvas["id"]
    second = client.post(
        f"/api/canvas/{canvas['id']}/nodes", json={"type": "entity", "entity_type": "stage"}
    ).json()
    assert second["entity_id"] == comp_id
    listed = client.get(f"/api/shots?canvas_id={canvas['id']}").json()
    assert [c["id"] for c in listed] == [comp_id]
    # Only the stage entity type can be created by hand.
    bad = client.post(
        f"/api/canvas/{canvas['id']}/nodes",
        json={"type": "entity", "entity_type": "character"},
    )
    assert bad.status_code == 422
    # Auto-seed never invents stage cards.
    graph = client.get(f"/api/canvas/{canvas['id']}").json()
    assert all(n.get("entity_type") != "stage" or n["id"] in (node_body["id"], second["id"]) for n in graph["nodes"])


def test_stage_node_feeds_a_data_edge_and_its_media_is_the_latest_snapshot(client):
    pid = client.post("/api/projects", json={"title": "Film", "idea": "x"}).json()["id"]
    canvas = client.post("/api/canvas", json={"project_id": pid}).json()["canvas"]
    node = client.post(
        f"/api/canvas/{canvas['id']}/nodes",
        json={"type": "entity", "entity_type": "stage", "x": 10, "y": 20},
    ).json()
    comp_id = node["entity_id"]
    image = client.post(
        f"/api/canvas/{canvas['id']}/nodes",
        json={"type": "image", "title": "Still", "artifact_path": _PNG_DATA_URL},
    ).json()
    edge = client.post(
        f"/api/canvas/{canvas['id']}/edges",
        json={"src_node_id": node["id"], "dst_node_id": image["id"], "kind": "data", "dst_role": "image"},
    )
    assert edge.status_code == 200, edge.text
    # Once a capture is stamped, the stage card's media is its latest snapshot.
    cap = client.post(
        f"/api/shots/{comp_id}/captures",
        json={"data_url": _PNG_DATA_URL, "label": "Wide", "camera_id": "cam-1"},
    ).json()
    from calliope.routers import canvas as canvas_router

    conn = get_db(settings.db_path)
    try:
        media = canvas_router._edge_source_media(conn, canvas["id"], node["id"])
    finally:
        conn.close()
    assert media == cap["file_path"]


def test_capture_with_camera_id_stamps_pin_and_snapshot(client):
    shot = client.post("/api/shots", json={"title": "Capture test"}).json()
    shot_id = shot["id"]
    res = client.post(
        f"/api/shots/{shot_id}/captures",
        json={
            "data_url": _PNG_DATA_URL,
            "label": "Cam 2 OTS",
            "camera_id": "cam-2",
            "meta_json": json.dumps({"focalLengthMm": 50}),
        },
    )
    assert res.status_code == 200
    cap = res.json()
    assert cap["kind"] == "image"
    assert cap["meta"]["cameraId"] == "cam-2"
    assert cap["meta"]["focalLengthMm"] == 50
    assert cap["composition_updated_at"]
    stage = client.get(f"/api/shots/{shot_id}").json()["scene"]
    cam2 = next(c for c in stage["cameras"] if c["id"] == "cam-2")
    assert cam2["lastCapturePath"] == cap["file_path"]
    assert cam2["lastCaptureUrl"].startswith("/api/file?path=")
    assert stage["snapshots"][0]["cameraId"] == "cam-2"
    assert stage["snapshots"][0]["assetPath"] == cap["file_path"]
    assert stage["snapshots"][0]["label"] == "Cam 2 OTS"
    # A second capture prepends.
    second = client.post(
        f"/api/shots/{shot_id}/captures",
        json={"data_url": _PNG_DATA_URL, "label": "Cam 1 Wide", "camera_id": "cam-1"},
    ).json()
    stage = client.get(f"/api/shots/{shot_id}").json()["scene"]
    assert stage["snapshots"][0]["cameraId"] == "cam-1"
    assert stage["snapshots"][1]["assetPath"] == cap["file_path"]
    cam1 = next(c for c in stage["cameras"] if c["id"] == "cam-1")
    assert cam1["lastCapturePath"] == second["file_path"]
    # Captures without a camera leave the stage alone.
    plain = client.post(
        f"/api/shots/{shot_id}/captures", json={"data_url": _PNG_DATA_URL, "label": "Plain"}
    )
    assert plain.status_code == 200
    stage = client.get(f"/api/shots/{shot_id}").json()["scene"]
    assert len(stage["snapshots"]) == 2


def test_gate_route_records_on_v2_scene(client):
    shot = client.post("/api/shots", json={"title": "Gates"}).json()
    shot_id = shot["id"]
    res = client.post(f"/api/shots/{shot_id}/gates", json={"gate": "cut", "note": "ship it"})
    assert res.status_code == 200
    body = res.json()
    assert body["gates"]["cut"]["note"] == "ship it"
    assert body["gates"]["cut"]["source"] == "ui"
    scene = client.get(f"/api/shots/{shot_id}").json()["scene"]
    assert scene["gates"]["cut"]["note"] == "ship it"
