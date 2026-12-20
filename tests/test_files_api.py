import os

from conftest import sha


def test_list_roots_and_dir(authed):
    roots = authed.get("/api/files").json()["entries"]
    assert {r["name"] for r in roots} == {"Docs", "Inbox"}
    entries = authed.get("/api/files", params={"path": "Docs"}).json()["entries"]
    names = [e["name"] for e in entries]
    assert names == ["sub", "hello.txt"]  # dirs first; escape symlink hidden
    assert "escape" not in names


def test_traversal_via_api(authed):
    for p in ["Docs/../outside", "Docs/escape", "Docs/escape/secret.txt", "/etc/passwd"]:
        r = authed.get("/api/files", params={"path": p})
        assert r.status_code in (403, 404), p
    r = authed.get("/api/files/download", params={"path": "Docs/escape/secret.txt"})
    assert r.status_code in (403, 404)


def test_download_range_and_signed_link(authed, client):
    r = authed.get("/api/files/download", params={"path": "Docs/hello.txt"})
    assert r.status_code == 200 and r.content == b"hello world"
    r = authed.get("/api/files/download", params={"path": "Docs/hello.txt"}, headers={"Range": "bytes=0-4"})
    assert r.status_code == 206 and r.content == b"hello"
    url = authed.post("/api/files/link", json={"path": "Docs/hello.txt"}).json()["url"]
    from fastapi.testclient import TestClient
    anon = TestClient(authed.app)
    assert anon.get(url).content == b"hello world"
    assert anon.get(url.replace("hello.txt", "sub%2Fdeep.md")).status_code == 401  # tampered


def test_search(authed):
    r = authed.get("/api/files/search", params={"path": "Docs", "q": "DEEP"}).json()
    assert [e["path"] for e in r["entries"]] == ["Docs/sub/deep.md"]


def test_rename_mkdir_delete(authed, env):
    assert authed.post("/api/files/rename", json={"path": "Docs/hello.txt", "new_name": "hi.txt"}).status_code == 200
    assert (env["docs"] / "hi.txt").exists()
    assert authed.post("/api/files/rename", json={"path": "Docs/hi.txt", "new_name": "../x"}).status_code == 400
    assert authed.post("/api/files/rename", json={"path": "Docs/hi.txt", "new_name": "sub"}).status_code == 409
    assert authed.post("/api/files/rename", json={"path": "Docs", "new_name": "x"}).status_code == 403
    assert authed.post("/api/files/mkdir", json={"path": "Docs", "name": "newdir"}).status_code == 200
    assert (env["docs"] / "newdir").is_dir()
    assert authed.delete("/api/files", params={"path": "Docs/hi.txt"}).status_code == 200
    assert not (env["docs"] / "hi.txt").exists()
    assert any(p.name.endswith("hi.txt") for p in env["svc"].trash_dir.iterdir())
    assert authed.delete("/api/files", params={"path": "Docs"}).status_code == 403


def _upload(authed, data, name="up.bin", path="Inbox", chunk=1000, digest=None):
    r = authed.post("/api/uploads", json={"path": path, "name": name, "size": len(data)})
    assert r.status_code == 200, r.text
    uid = r.json()["id"]
    off = r.json()["offset"]
    while off < len(data):
        r = authed.patch(f"/api/uploads/{uid}", params={"offset": off}, content=data[off:off + chunk])
        assert r.status_code == 200, r.text
        off = r.json()["offset"]
    return uid, authed.post(f"/api/uploads/{uid}/finish", json={"sha256": digest or sha(data)})


def test_upload_roundtrip(authed, env):
    data = os.urandom(3500)
    _, r = _upload(authed, data)
    assert r.status_code == 200 and r.json()["path"] == "Inbox/up.bin"
    assert (env["inbox"] / "up.bin").read_bytes() == data
    assert not list(env["inbox"].glob(".huginn-*"))
    # collision -> renamed, never overwritten
    _, r2 = _upload(authed, data)
    assert r2.json()["path"] == "Inbox/up (1).bin"
    assert (env["inbox"] / "up.bin").read_bytes() == data


def test_upload_resume_and_offset_conflict(authed, env):
    data = os.urandom(3000)
    r = authed.post("/api/uploads", json={"path": "Inbox", "name": "r.bin", "size": 3000}).json()
    uid = r["id"]
    assert authed.patch(f"/api/uploads/{uid}", params={"offset": 0}, content=data[:1000]).json()["offset"] == 1000
    bad = authed.patch(f"/api/uploads/{uid}", params={"offset": 0}, content=data[:1000])
    assert bad.status_code == 409 and bad.json()["offset"] == 1000
    again = authed.post("/api/uploads", json={"path": "Inbox", "name": "r.bin", "size": 3000}).json()
    assert again["id"] == uid and again["offset"] == 1000 and again["resumed"] is True
    authed.patch(f"/api/uploads/{uid}", params={"offset": 1000}, content=data[1000:])
    assert authed.post(f"/api/uploads/{uid}/finish", json={"sha256": sha(data)}).status_code == 200


def test_upload_checksum_mismatch_discards(authed, env):
    data = b"a" * 500
    _, r = _upload(authed, data, digest=sha(b"different"))
    assert r.status_code == 422
    assert not (env["inbox"] / "up.bin").exists()
    assert not list(env["inbox"].glob(".huginn-*"))


def test_upload_limits_and_validation(authed, env):
    assert authed.post("/api/uploads", json={"path": "Inbox", "name": "big", "size": 10**9}).status_code == 413
    assert authed.post("/api/uploads", json={"path": "Inbox", "name": "../evil", "size": 1}).status_code == 400
    assert authed.post("/api/uploads", json={"path": "Docs/escape", "name": "x", "size": 1}).status_code == 403
    uid = authed.post("/api/uploads", json={"path": "Inbox", "name": "s", "size": 10}).json()["id"]
    over = authed.patch(f"/api/uploads/{uid}", params={"offset": 0}, content=b"x" * 11)
    assert over.status_code == 413
    assert authed.get(f"/api/uploads/{uid}").json()["offset"] == 0
    assert authed.get("/api/uploads/../../etc").status_code in (404, 405)
    assert authed.get("/api/uploads/" + "g" * 32).status_code == 404
    early = authed.post(f"/api/uploads/{uid}/finish", json={"sha256": "0" * 64})
    assert early.status_code == 409


def test_upload_cancel(authed, env):
    uid = authed.post("/api/uploads", json={"path": "Inbox", "name": "c", "size": 5}).json()["id"]
    assert authed.delete(f"/api/uploads/{uid}").status_code == 200
    assert not list(env["inbox"].glob(".huginn-*"))
    assert authed.get(f"/api/uploads/{uid}").status_code == 404


def test_internal_part_files_hidden(authed, env):
    authed.post("/api/uploads", json={"path": "Inbox", "name": "h", "size": 5})
    names = [e["name"] for e in authed.get("/api/files", params={"path": "Inbox", "show_hidden": True}).json()["entries"]]
    assert not any(n.startswith(".huginn-") for n in names)
