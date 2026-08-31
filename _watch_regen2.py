# -*- coding: utf-8 -*-
"""等待全部视频完成后，补跑 2/7/10 幕（带说话规则的新提示词）。"""
import json
import time
import io
import sys
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
PID = "20260824004225_443382"
TOKEN = "045050"
TARGET = (2, 7, 10)
DONE_ST = ("completed", "succeeded", "done", "success")
BUSY_ST = ("queued", "submitting", "pending", "in_progress", "processing")


def get_project():
    r = urllib.request.urlopen("http://127.0.0.1:8081/api/projects/%s?token=%s" % (PID, TOKEN), timeout=30)
    return json.loads(r.read().decode("utf-8"))["project"]


def regen(n):
    body = json.dumps({"n": n, "photo_idxs": None, "prompt": ""}).encode("utf-8")
    req = urllib.request.Request(
        "http://127.0.0.1:8081/api/projects/%s/videos/regen?token=%s" % (PID, TOKEN),
        data=body, headers={"Content-Type": "application/json"})
    r = urllib.request.urlopen(req, timeout=600)
    return json.loads(r.read().decode("utf-8"))


deadline = time.time() + 2400
while time.time() < deadline:
    try:
        p = get_project()
    except Exception as e:
        print("get err", e, flush=True)
        time.sleep(30)
        continue
    busy = [v for v in p.get("videos") or [] if v.get("status") in BUSY_ST]
    st = {}
    for v in p.get("videos") or []:
        st[v.get("status")] = st.get(v.get("status"), 0) + 1
    print(time.strftime("%H:%M:%S"), st, "busy:", [v.get("center") for v in busy], flush=True)
    if not busy:
        break
    time.sleep(30)

print("批次全部完成，补跑 2/7/10 ...", flush=True)
for n in TARGET:
    try:
        r = regen(n)
        print("补跑第 %d 幕:" % n, json.dumps(r, ensure_ascii=False)[:120], flush=True)
    except Exception as e:
        print("补跑第 %d 幕失败:" % n, e, flush=True)
    time.sleep(3)
print("WATCH2_DONE", flush=True)
