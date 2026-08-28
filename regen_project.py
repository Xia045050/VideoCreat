# -*- coding: utf-8 -*-
"""为现有项目重新生成10张图（附加主角定妆描述，保证服饰一致）+ 批量单图视频。用法: python regen_project.py <project_id>"""
import json, os, sys, time, urllib.request

BASE = "http://127.0.0.1:8081"
pid = sys.argv[1]
IMG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "images", pid)

def api(path, body=None):
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(BASE + path, data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
    else:
        req = urllib.request.Request(BASE + path)
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(r.read().decode("utf-8"))

# 1) 重新生成10张图（ensure_character 首次调用会先推导并缓存定妆描述）
for n in range(1, 11):
    t0 = time.time()
    d = api(f"/api/projects/{pid}/scenes", {"n": n})
    sc = d.get("scene", {})
    fpath = os.path.join(IMG_DIR, sc.get("file", ""))
    ok = bool(sc.get("img_url")) and os.path.isfile(fpath) and os.path.getsize(fpath) > 50000
    print(("[PASS]" if ok else "[FAIL]") + " 第%d幕 重新生成 %ds file=%s %dKB" % (
        n, int(time.time() - t0), sc.get("file"), os.path.getsize(fpath) // 1024 if ok else 0))
    sys.stdout.flush()
    time.sleep(2)

# 2) 校验定妆描述已缓存
d = api("/api/projects/" + pid)
proj = d["project"]
print("character:", repr(proj.get("character")))
assert proj.get("character"), "character 未生成"

# 3) 批量视频（旧衔接记录应被替换为单图模式）
d3 = api(f"/api/projects/{pid}/videos/batch", {})
print("batch queued:", d3.get("queued"))
assert d3.get("queued") == 10, "应排队10个"

d4 = api("/api/projects/" + pid)
vids = d4["project"]["videos"]
for v in vids:
    ok = v.get("scene_idxs") == [v.get("center") - 1] and v.get("status") == "queued" and v.get("task") is None
    print(("[PASS]" if ok else "[FAIL]") + " 第%d幕 scene_idxs=%s %s" % (v["center"], v["scene_idxs"], v["status"]))
print("DONE")
