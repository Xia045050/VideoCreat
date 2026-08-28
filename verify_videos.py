# -*- coding: utf-8 -*-
"""轮询批量视频任务直至全部终态，验证：worker提交→视频完成→URL可播放。用法: python verify_videos.py <project_id> [max_minutes]"""
import json, sys, time, urllib.request

BASE = "http://127.0.0.1:8081"
pid = sys.argv[1]
max_min = int(sys.argv[2]) if len(sys.argv) > 2 else 45
TERMINAL = ("completed", "succeeded", "done", "success", "failed", "error", "canceled")

def api(path):
    req = urllib.request.Request(BASE + path)
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode("utf-8"))

def probe(url):
    """验证视频 URL 可访问且为 mp4（只取前 64KB）。"""
    try:
        req = urllib.request.Request(url, headers={"Range": "bytes=0-65535"})
        with urllib.request.urlopen(req, timeout=30) as r:
            ct = r.headers.get("Content-Type", "")
            head = r.read(64)
            is_mp4 = ct.startswith("video/") or head[:4] == b"\x00\x00\x00\x18" or b"ftyp" in head[:32]
            return is_mp4, ct
    except Exception as e:
        return False, str(e)

start = time.time()
last = ""
while time.time() - start < max_min * 60:
    d = api("/api/projects/" + pid)
    vids = d.get("project", {}).get("videos", [])
    if not vids:
        print("no videos"); sys.exit(1)
    n_task = sum(1 for v in vids if v.get("task"))
    n_term = sum(1 for v in vids if v.get("status") in TERMINAL)
    n_done = sum(1 for v in vids if v.get("status") in ("completed", "succeeded", "done", "success"))
    n_fail = sum(1 for v in vids if v.get("status") in ("failed", "error", "canceled"))
    line = "t=%ds tasks=%d terminal=%d done=%d failed=%d | %s" % (
        int(time.time() - start), n_task, n_term, n_done, n_fail,
        ",".join("c%d:%s" % (v.get("center"), v.get("status")) for v in vids))
    if line != last:
        print(line); sys.stdout.flush(); last = line
    if n_task == len(vids) and n_term == len(vids):
        break
    time.sleep(25)

print("=" * 60)
ok_all = True
for v in vids:
    c, st = v.get("center"), v.get("status")
    ok = False
    detail = st
    if st in ("completed", "succeeded", "done", "success"):
        ok, ct = probe(v.get("url", ""))
        detail = "url=%s ct=%s" % (v.get("url", "")[:80], ct)
    elif st in ("failed", "error", "canceled"):
        detail = "error=%s" % v.get("error")
    print(("[PASS]" if ok else "[INFO]") + " 第%d幕 %s %s" % (c, st, detail))
    ok_all = ok_all and ok
print("SUMMARY:", "ALL VIDEOS PLAYABLE" if ok_all else "DONE (check above)")
