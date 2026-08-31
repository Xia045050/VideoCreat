# -*- coding: utf-8 -*-
"""VideoCreat 生成图片校验（本地 Qwen2.5-VL）。

检查项：主体正确 / 动物单尾 / 正常四肢 / 无畸形。
用法:
  C:\\VLM\\venv\\Scripts\\python.exe qc_photo.py --image <图片绝对路径> --expect <JSON>
expect: {"kind": "protagonist|other|none", "desc": "主体预期英文描述(主角定妆)", "other": "其他动物英文(可选)"}
输出 JSON: {"ok": bool, "issues": [...], "error": "..."}
退出码: 0=通过, 1=不通过, 2=运行错误
"""
import argparse
import json
import os
import re
import sys

MODEL_DIR = r"C:\VLM\models\Qwen2.5-VL-3B-Instruct"
os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"

PROMPT_TPL = """你是儿童绘本图片质检员。仔细看这张图片，逐项检查，只输出一个 JSON 对象：
{{"people": 画面里人类总数（小朋友/大人/学生都算，背景里的小人影也算；没有人类就填 0）,
 "subject_ok": 布尔。主体是否正确：{subject_rule}，正确填 true，否则 false,
 "tail_ok": 布尔。每只动物最多一条尾巴，严禁多条/重复/分叉尾巴，正常填 true,
 "limbs_ok": 布尔。每只动物的腿/手数量正常，无多余肢体、多手多脚，正常填 true,
 "deformity_ok": 布尔。无畸形（脸/五官/肢体不扭曲、头身比不夸张），正常填 true,
 "outfit_ok": 布尔。{outfit_rule} 正常填 true,
 "helmet_color": 主角头上头盔/帽子的颜色（只填英文颜色词如 red/blue；没戴填 none）,
 "mouth_state": 主角嘴巴状态："closed_smile"（闭合微笑）或 "open"（张开）,
 "clothes_color": 主角身上衣服/制服的颜色（只填英文颜色词，可多个如 red blue；看不清填 none），
 "subject_size": 字符串。主体在画面里的大小："too_big"（大到撑满画面、占据大半画面、贴得太近）或 "too_small"（小到看不清）或 "normal",
 "issues": ["有问题的中文描述，最多3条；全部通过时空数组"]}}

注意：每个字段都必须是上述类型，不要省略。只输出这个 JSON，不要其他内容。"""


def _to_bool(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    s = str(v or "").strip().lower()
    return s in ("true", "yes", "1", "y")


def _to_people_count(v):
    """people 字段归一化为数字：0/[]/["无"] → 0；数字字符串 → int。"""
    if isinstance(v, (int, float)):
        return max(0, int(v))
    if isinstance(v, (list, tuple)):
        return 0 if not v else len(v)
    s = str(v or "").strip().lower()
    if not s or s in ("none", "null", "无", "没有", "零"):
        return 0
    try:
        return max(0, int(float(s)))
    except ValueError:
        return 0 if "no" in s or "没" in s or "无" in s or "0" in s else 1


def extract_json(text):
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        return json.loads(text[start:end + 1])
    raise ValueError("no json in output")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--expect", required=True, help='JSON: {"kind": "...", "desc": "...", "other": "..."}')
    ap.add_argument("--device", default="cuda:0")
    args = ap.parse_args()

    if not os.path.isfile(args.image):
        print(json.dumps({"ok": False, "error": "image not found: %s" % args.image}, ensure_ascii=False))
        return 2
    try:
        expect = json.loads(args.expect)
    except Exception:
        print(json.dumps({"ok": False, "error": "expect JSON invalid"}, ensure_ascii=False))
        return 2

    kind = expect.get("kind", "protagonist")
    desc = expect.get("desc") or ""
    other = expect.get("other") or ""
    if kind == "both":
        subject_rule = "画面中同时出现主角（%s）和%s，两个角色都必须在画面里" % (desc or "主角小动物", other or "其他角色")
    if kind == "other":
        subject_rule = ("画面主体是%s，主角（%s）绝对不能出现" % (other or "其他小动物", desc)) if desc else \
            "画面主体是%s，必须出现它，且不能出现主角" % (other or "其他小动物")
    elif kind == "none":
        subject_rule = "画面里不能出现任何小动物，只有环境/物品/声音场景"
    else:
        subject_rule = "画面中出现主角：" + desc
    outfit_rule = ""
    if kind in ("protagonist", "both") and desc:
        outfit_rule = ("对照主角设定：「%s」——主角的服装、头盔/帽子的颜色和款式是否与设定一致，"
                       "颜色明显不同就填 false" % desc)
    prompt = PROMPT_TPL.format(subject_rule=subject_rule, outfit_rule=outfit_rule or "永远填 true（无主角服饰设定可对照）")

    try:
        import torch
        from transformers import Qwen2_5_VLForConditionalGeneration, Qwen2_5_VLProcessor
        from qwen_vl_utils import process_vision_info
        torch_dtype = torch.bfloat16 if torch.cuda.is_available() else torch.float32
        device = "cuda:0" if args.device.startswith("cuda") and torch.cuda.is_available() else "cpu"
        processor = Qwen2_5_VLProcessor.from_pretrained(MODEL_DIR, trust_remote_code=True,
                                                        min_pixels=512 * 512, max_pixels=1024 * 1024)
        model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
            MODEL_DIR, trust_remote_code=True, torch_dtype=torch_dtype,
            device_map="auto" if device.startswith("cuda") else "cpu").eval()
        messages = [
            {"role": "user", "content": [
                {"type": "image", "image": args.image},
                {"type": "text", "text": prompt},
            ]},
        ]
        text = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        image_inputs, _ = process_vision_info(messages)
        inputs = processor(text=[text], images=image_inputs, return_tensors="pt").to(device)
        with torch.no_grad():
            gen = model.generate(**inputs, max_new_tokens=512, do_sample=False)
        out = processor.batch_decode(gen[:, inputs["input_ids"].shape[1]:], skip_special_tokens=True)[0]
        data = extract_json(out)
        # 程序化判定（不依赖模型自行综合打分）
        issues = []
        if _to_people_count(data.get("people")) > 0:
            issues.append("有小朋友/人物出现在画面里")
        if not _to_bool(data.get("subject_ok")):
            issues.append("主体不正确")
        if not _to_bool(data.get("tail_ok")):
            issues.append("动物尾巴有问题（多条/重复/分叉）")
        if not _to_bool(data.get("limbs_ok")):
            issues.append("肢体数量异常（多手多脚等）")
        if not _to_bool(data.get("deformity_ok")):
            issues.append("有畸形（脸/五官/肢体扭曲、头身比夸张）")
        if outfit_rule and not _to_bool(data.get("outfit_ok")):
            issues.append("主角服饰/头盔颜色与角色设定不一致：%s" % desc)
        if expect.get("sheet"):
            ms = str(data.get("mouth_state") or "").lower()
            if "open" in ms or ("closed" not in ms and "smile" not in ms):
                issues.append("参考图主角嘴巴张开（需要闭合微笑）: the character mouth must be fully CLOSED with a gentle closed-mouth smile, no open mouth, no teeth")
        if outfit_rule and desc:
            expected = set(c for c in re.findall(r"red|yellow|blue|orange|green|white|black|pink|purple|brown|gray|grey", desc.lower()))
            helmet_rep = str(data.get("helmet_color") or "").strip().lower()
            clothes_rep = str(data.get("clothes_color") or "").strip().lower()
            exp_en = "/".join(sorted(expected))
            if expected and helmet_rep not in ("none", "") and not any(c in helmet_rep for c in expected):
                issues.append("主角头盔颜色与设定不符（设定 %s，画面是 %s）: fix the helmet color to %s, matching the character reference sheet" % ("/".join(sorted(expected)), helmet_rep, exp_en))
            if expected and clothes_rep not in ("none", "") and not any(c in clothes_rep for c in expected):
                issues.append("主角衣服颜色与设定不符（设定 %s，画面是 %s）: repaint the uniform in bright %s, matching the character reference sheet" % ("/".join(sorted(expected)), clothes_rep, exp_en))
        size = str(data.get("subject_size") or "normal").strip().lower()
        if not expect.get("sheet"):
            # 参考图（全身立绘 character sheet）主体天生占画面大，豁免大小检查
            if size == "too_big":
                issues.append("主体太大，撑满/占据画面大半")
            elif size == "too_small":
                issues.append("主体太小，看不清")
        got = data.get("issues") or []
        if isinstance(got, list):
            issues += [str(x) for x in got][:3]
        ok = not issues
        print(json.dumps({"ok": ok, "issues": issues[:3]}, ensure_ascii=False))
        return 0 if ok else 1
    except Exception as e:
        print(json.dumps({"ok": False, "error": "vlm error: %s" % e}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())