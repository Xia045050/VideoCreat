# -*- coding: utf-8 -*-
import json, time, io, sys, os, urllib.request
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
PID = "20260824004225_443382"
TOKEN = "045050"

def get_project():
    r = urllib.request.urlopen("http://127.0.0.1:8081/api/projects/%s?token=%s" % (PID, TOKEN), timeout=30)
    return json.loads(r.read().decode("utf-8"))["project"]

deadline = time.time() + 1500
while time.time() < deadline:
    p = get_project()
    v1 = [v for v in p.get("videos") or [] if v.get("center") == 1]
    newest = v1[-1] if v1 else {}
    print(time.strftime("%H:%M:%S"), newest.get("status"), newest.get("progress"), flush=True)
    if newest.get("url") and newest.get("status") in ("completed", "succeeded", "done", "success"):
        urllib.request.urlretrieve(newest["url"], "_s1e_test.mp4")
        print("DOWNLOAD_OK", os.path.getsize("_s1e_test.mp4"), flush=True)
        break
    time.sleep(20)
