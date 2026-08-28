# -*- coding: utf-8 -*-
"""一次性清理存量项目里的谐音助记词（LLM 重写受影响句子，其余一字不动）。"""
import importlib.util
import io
import json
import os
import shutil
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

spec = importlib.util.spec_from_file_location("vc", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

PIDS = ["20260824004225_443382", "20260826181607_7f5d67"]

for pid in PIDS:
    path = os.path.join("data", "%s.json" % pid)
    d = json.load(open(path, encoding="utf-8"))
    phs = [w["phonetic"] for w in (d.get("words") or []) if w.get("phonetic")]
    if not phs:
        print("skip", pid, "无谐音词")
        continue
    scenes = d.get("scenes") or []
    lines = "\n".join("第%d幕：%s" % (s.get("n"), s.get("text", "")) for s in scenes)
    prompt = (
        "你是儿童故事编辑。下面的中文故事和分幕台词里混入了「谐音助记词」"
        "（用读音相近的中文字词帮助记忆英文发音）。现在要求全部去掉谐音，只保留自然流畅的中文。\n\n"
        "本项目需要清除的谐音词：" + "、".join(phs) + "\n\n"
        "规则：\n"
        "1. 只改动包含谐音词的句子：把谐音词去掉，用自然的中文表达重写该句（保持句意、语气和长度相近）。其余句子一字不改。\n"
        "2. 带读幕（以「小朋友们，跟我读！」开头的那一幕）：改成只保留英文单词本身，"
        "格式如「小朋友们，跟我读！fireman，fire truck，emergency！你们真棒！（每个单词之间停顿1秒）」，不要括号、不要谐音。\n"
        "3. 不要新增或删减场景，不要改动故事标题、人物、情节；英文台词（text_en）不在处理范围。\n\n"
        "只输出一个 JSON 对象：{\"story\": \"改写后的完整故事\", \"scenes\": {\"7\": \"第7幕改写后的台词\"}}，"
        "scenes 只包含有改动的幕（键为幕号字符串）。不要输出其他内容。\n\n"
        "【完整故事】\n" + (d.get("story") or "") + "\n\n【分幕台词】\n" + lines
    )
    out = None
    for provider in ("agnes", "bigmodel"):
        text = m.llm_chat([{"role": "user", "content": prompt}], provider=provider)
        if not text:
            continue
        try:
            cand = m.extract_json(text)
        except Exception:
            continue
        if isinstance(cand, dict) and cand.get("story"):
            out = cand
            break
    if not out:
        print("!!", pid, "LLM 改写失败，保留原文件")
        continue
    d["story"] = str(out["story"]).strip()
    changed = []
    for s in scenes:
        t = (out.get("scenes") or {}).get(str(s.get("n")))
        if t and str(t).strip() and str(t).strip() != s.get("text"):
            s["text"] = str(t).strip()
            changed.append(s.get("n"))
    # 校验：故事与全部台词不再含任何谐音词
    blob = d["story"] + "".join(s.get("text", "") for s in scenes)
    remain = [ph for ph in phs if ph in blob]
    if remain:
        print("!!", pid, "仍有谐音残留:", remain, "（不保存，原文件未动）")
        continue
    m.atomic_write_json(path, d)
    print("OK", pid, "改写幕:", changed)
    for s in scenes:
        if s.get("n") in changed:
            print("   第%s幕: %s" % (s["n"], s["text"][:60]))

print("DONE")
