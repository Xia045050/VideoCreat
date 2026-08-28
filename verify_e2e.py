# -*- coding: utf-8 -*-
"""端到端验证：10场景故事 → 10张图 → 批量视频链路（非视觉验证：API字段+磁盘文件）。"""
import json, os, sys, time, urllib.request

BASE = "http://127.0.0.1:8081"
IMG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "images")
ANIMALS = ["兔", "猫", "狗", "刺猬", "松鼠", "鸭", "鼠", "蛙", "熊", "狐", "企鹅", "龟",
           "鸡", "鸟", "猪", "羊", "牛", "马", "鹿", "象", "猴", "狮", "虎", "豹", "狼",
           "rabbit", "cat", "dog", "hedgehog", "squirrel", "duck", "mouse", "frog",
           "bear", "fox", "penguin", "turtle", "chick", "bird", "pig", "sheep",
           "calf", "pony", "deer", "elephant", "monkey", "lion", "tiger"]

def api(path, body=None):
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(BASE + path, data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
    else:
        req = urllib.request.Request(BASE + path)
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(r.read().decode("utf-8"))

def report(name, ok, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + name + ((" | " + detail) if detail else ""))
    sys.stdout.flush()
    return ok

ok_all = True

# 1) 创建项目：主题不含动物词，验证故事主角强制为小动物 + 正好10个场景 + 英语版
theme = "消防员的一天"
d = api("/api/projects", {"theme": theme})
proj = d.get("project", {})
pid = proj.get("id", "")
ok_all &= report("创建项目", bool(pid), "pid=" + pid)
scenes = proj.get("scenes", [])
ok_all &= report("场景数量==10", len(scenes) == 10, "count=%d" % len(scenes))
story = proj.get("story", "")
ok_all &= report("中文故事含小动物主角", any(a in story for a in ANIMALS), story[:60].replace("\n", " "))
words = proj.get("words", [])
ok_all &= report("谐音单词2-3个", 2 <= len(words) <= 3, str([w.get("zh") for w in words]))
story_en = proj.get("story_en", "")
wc = len(story_en.split())
ok_all &= report("英语版存在且90-280词", bool(story_en) and 90 <= wc <= 280, "words=%d" % wc)
texts_en = [s.get("text_en", "") for s in scenes]
ok_all &= report("每幕有英语文本", all(t for t in texts_en), "empty=%d" % texts_en.count(""))
prompts = [s.get("prompt_en", "") for s in scenes]
ok_all &= report("每幕有英文图片提示词", all(p for p in prompts), "empty=%d" % prompts.count(""))

# 2) 逐幕生成图片（验证 API url 字段 + 磁盘文件）
for s in scenes:
    n = s["n"]
    d2 = api(f"/api/projects/{pid}/scenes", {"n": n})
    sc = d2.get("scene", {})
    ok_img = bool(sc.get("img_url")) and bool(sc.get("file"))
    fpath = os.path.join(IMG_DIR, sc.get("file", ""))
    if ok_img and os.path.isfile(fpath):
        sz = os.path.getsize(fpath)
        ok_img = sz > 50000
        detail = "file=%s size=%dKB" % (sc["file"], sz // 1024)
    else:
        detail = "no file on disk"
    ok_all &= report("第%d幕图片生成" % n, ok_img, detail)
    time.sleep(3)

# 3) 批量视频：占位记录检查
d3 = api(f"/api/projects/{pid}/videos/batch", {})
queued = d3.get("queued", -1)
ok_all &= report("批量提交 queued==10", queued == 10, "queued=%d" % queued)

d4 = api("/api/projects/" + pid)
vids = d4.get("project", {}).get("videos", [])
ok_all &= report("占位记录10条", len(vids) == 10, "count=%d" % len(vids))
for v in vids:
    c = v.get("center")
    idxs = v.get("scene_idxs", [])
    expect = [c - 1]  # 单图模式：每张图独立生成，scene_idxs 只有本幕
    ok = v.get("task") is None and v.get("status") == "queued" and idxs == expect \
        and v.get("num_frames") == 169 and v.get("frame_rate") == 24
    ok_all &= report("第%d幕占位记录(单图)" % c,
                     ok, "scene_idxs=%s frames=%s" % (idxs, v.get("num_frames")))

# 4) 输出汇总报告
print("=" * 50)
print("SUMMARY:", "ALL PASS" if ok_all else "HAS FAILURES")
print("PROJECT_ID:", pid)
