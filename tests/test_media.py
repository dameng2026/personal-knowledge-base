"""Offline, synthetic media plugin regression checks."""
import io
import json
import sqlite3
import os
from pathlib import Path
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(DA_DATA_DIR=tempfile.mkdtemp(), DA_DOMAIN="personal",
                  DA_LOGIN_USER="tester", DA_LOGIN_PASSWORD="test-only")
from fastapi.testclient import TestClient
import main

with TestClient(main.app) as c:
    root = "/api/media"
    assert c.get(root).status_code == 401
    assert c.get(root+"/observations").status_code == 401
    assert c.get(root+"/covers/1").status_code == 401
    token = c.post("/api/login", json={"username": "tester", "password": "test-only"}).json()["token"]
    c.headers["Authorization"] = "Bearer " + token
    assert c.get(root).status_code == 403
    assert c.put("/api/plugins/media", json={"enabled": True}).is_success
    assert c.get(root).json()["works"] == []
    with zipfile.ZipFile(io.BytesIO(c.get(root + "/bridge.zip").content)) as z:
        assert "worker.js" in z.namelist() and z.testzip() is None
        manifest = json.loads(z.read("manifest.json"))
        assert manifest["content_scripts"][0]["include_globs"] == ["http://testserver/*"]
        assert b"kuaishou" not in z.read("manifest.json")
        assert "client.js" in z.namelist() and "autosync.js" in z.namelist()
        assert "douyin.js" in z.namelist() and "alarms" in manifest["permissions"]
    work = dict(title="demo", filename="x.mp4", size=999,
                targets=dict.fromkeys(["douyin", "channels", "bilibili", "xhs"], "test"))
    assert c.post(root+"/works",json={**work, "targets":{"kuaishou":"demo"}}).status_code==422
    for change in (dict(targets={"x": "test"}), dict(targets={}), dict(password="bad"), dict(size=0)):
        assert c.post(root+"/works", json={**work, **change}).status_code == 422
    assert c.post(root+"/works", json=work).is_success
    posts = c.get(root).json()["posts"]
    assert len(posts) == 4 and all(p["state"] == "pending" for p in posts)
    post = root + "/posts/" + str(next(p["id"] for p in posts if p["platform"] == "douyin"))
    assert c.post(post+"/metrics", json={"views": 0}).status_code == 409
    for url in ["javascript:alert(1)", "https://douyin.com.evil.com/", "https://bilibili.com/"]:
        assert c.put(post, json=dict(revision=0, state="published", url=url)).status_code == 422
    rec = dict(revision=0, state="published", url="https://www.douyin.com/video/123")
    assert c.put(post, json=rec).is_success
    assert c.put(post, json=rec).status_code == 409
    for values in [{}, {"views": -1}, {"likes": True}, {"views": "0"}]:
        assert c.post(post+"/metrics", json=values).status_code == 422
    for n in [0, 10]:
        assert c.post(post+"/metrics", json={"views": n}).is_success
        assert c.post(root+"/fans", json=dict(platform="douyin", account="test", followers=n)).is_success
    assert c.put("/api/plugins/media", json={"enabled": False}).is_success
    assert c.get(root).status_code == c.post(post+"/metrics", json={"views": 8}).status_code == 403
    assert c.put("/api/plugins/media", json={"enabled": True}).is_success
    data = c.get(root).json()
    assert len(data["snapshots"]) == 2 and data["fans"][0]["followers"] == 10
    sync = dict(platform="douyin",account="test",uid="abc",followers=20,
                items=[dict(remote_id="123",title="renamed",metrics={"views":11})])
    assert c.post(root+"/sync",json=sync).json()["updated"]==1
    assert c.post(root+"/sync",json=sync).json()["updated"]==0
    assert c.post(root+"/sync",json={**sync,"uid":"def"}).status_code==409
    for bad in ({"platform":"kuaishou"},{"cookie":"x"},{"followers":-1},{"items":[dict(remote_id="../x", title="x",metrics={"views":3})]}):
        assert c.post(root+"/sync",json={**sync,**bad}).status_code==422
    data=c.get(root).json()
    assert len(data["works"])==1 and len(data["snapshots"])==3 and len(data["fans"])==3
    sync.update(platform="xhs",account="红薯",followers=0)
    assert c.post(root+"/sync",json=sync).json()["updated"]==1
    assert c.post(root+"/sync",json=sync).json()["updated"]==0
    data=c.get(root).json()
    assert len(data["works"])==2 and data["posts"][0]["url"]=="https://www.xiaohongshu.com/explore/123"
    assert data["fans"][0]["followers"]==0
    with sqlite3.connect(main.config.DATA_DIR/"media.sqlite") as con:
        con.execute("INSERT INTO posts(work,platform,account) VALUES(1,'kuaishou','old')")
        con.execute("INSERT INTO fans(platform,account,followers) VALUES('kuaishou','old',99)")
    assert "kuaishou" not in c.get(root).text
    with sqlite3.connect(main.config.DATA_DIR/"media.sqlite") as con:
        assert con.execute("SELECT count(*) FROM posts WHERE platform='kuaishou'").fetchone()[0]==1
    # Timed samples survive unchanged values, same-run retries do not duplicate them.
    obs=root+"/observations"
    kpi=dict(label="完播率",value=0,unit="%",group="播放表现")
    item=dict(remote_id="123",title="风景",published=1710000000,duration_ms=14000,
              metrics=dict(views=11),indicators=[kpi])
    measured=dict(platform="douyin",account="test",uid="abc",followers=20,items=[item],run="a"*24)
    for run in ["a","a","b"]:
        measured["run"]=run*24
        assert c.post(root+"/sync",json=measured).is_success
    observed=c.get(obs+"?platform=douyin&account=test&days=7").json()["items"]
    assert len(observed)==2 and observed[0]["post"]==observed[1]["post"]
    assert observed[0]["indicators"][0]["value"]==0 and observed[1]["published"]==1710000000
    assert observed[0]["metrics"]=={"views":11} and observed[0]["uid"]=="abc"
    assert c.get(obs+"?account=someone").json()["items"]==[]
    assert c.get(obs+"?platform=kuaishou").status_code==422
    assert c.get(obs+"?limit=1&full=false").json()["before"]==observed[0]["id"]
    assert "detail" not in c.get(obs+"?full=false").json()["items"][0]
    post_id=observed[0]["post"]
    changes=root+"/posts/"+str(post_id)
    assert c.post(changes+"/metrics",json={"likes":5}).is_success
    compact=c.get(root+"?compact=true").json()
    latest=[json.loads(s["metrics"]) for s in compact["snapshots"] if s["post"]==post_id]
    assert latest==[{"views":11,"likes":5}]
    assert len(c.get(changes+"/history").json()["items"])==4
    detail=dict(account="test",remote_id="123",run="b"*24,status="read",indicators=[kpi])
    assert c.post(root+"/insights",json={**detail,"account":"other"}).status_code==409
    assert c.post(root+"/insights",json={**detail,"remote_id":"377"}).status_code==409
    assert c.post(root+"/insights",json={**detail,"cover":"https://example.com"}).status_code==422
    assert c.post(root+"/insights",json={**detail,"indicators":[]}).status_code==422
    assert c.post(root+"/insights",json=detail).is_success
    assert c.post(root+"/insights",json={**detail,"indicators":[],"status":"failed"}).is_success
    assert c.get(obs).json()["items"][0]["detail"][0]["label"]=="完播率"
    assert next(p for p in c.get(root).json()["posts"] if p["id"]==post_id)["remote_title"]=="风景"
    with sqlite3.connect(main.config.DATA_DIR/"media.sqlite") as con:
        con.execute("UPDATE observations SET at=datetime('now','-16 days') WHERE run=?", ("a"*24,))
    assert len(c.get(obs+"?days=7").json()["items"])==1
    assert len(c.get(obs+"?days=30").json()["items"])==2
    trend=obs+"?full=false&limit=1&post="+str(post_id)
    assert len(c.get(trend+"&days=7").json()["series"])==1
    assert len(c.get(trend+"&days=30").json()["series"])==2
    series=c.get(trend+"&days=30&chart=true").json()["series"]
    assert len(series)==2 and series[0]["values"]=={"完播率":0} and series[0]["data"]=={"views":11}
    assert len(c.get(trend+"&days=7&chart=true").json()["series"])==1
    assert len(c.get(trend+"&days=0&chart=true").json()["series"])==2
    assert c.get(obs+"?full=false&chart=true").json()["series"]==[]
    assert c.post(root+"/sync",json={**measured,"platform":"xhs","uid":"example","account":"other"}).is_success
    assert len(c.get(obs+"?days=30").json()["items"])==3
    assert len(c.get(obs+"?post="+str(post_id)).json()["items"])==2
    c.put("/api/plugins/media",json={"enabled":False})
    assert c.get(obs).status_code==c.post(root+"/insights",json=detail).status_code==403
    assert c.post(root+"/sync",json=sync).status_code==403
    print("Media API checks passed")

