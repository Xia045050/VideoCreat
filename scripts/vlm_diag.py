# -*- coding: utf-8 -*-
"""VideoCreat 画面诊断（本地 Qwen2.5-VL）：专门查「多余人物」「构图比例」。
用法:
  C:\\VLM\\venv\\Scripts\\python.exe vlm_diag.py --image <图片绝对路径> [--q <自定义问题>]
输出: 一行 JSON {"answer": "...", "error": "..."}
"""
import argparse
import json
import os
import re
import sys

MODEL_DIR = r"C:\VLM\models\Qwen2.5-VL-3B-Instruct"
os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"

DEFAULT_Q = ("仔细看这张图片，回答以下问题，只输出一个 JSON 对象："
             "\"people\":画面里总共有几个人类（含小朋友/儿童）？"
             "\"animals\":画面里有哪些动物（逐个列出）？"
             "\"main_subject\":画面的主体是什么？"
             "\"proportion\":主体的身体比例是否正常（头身比、四肢长度、体型）？normal 或 abnormal 并简述"
             "\"composition\":构图是否正常？主体是否过小、过于居中在单调空背景里？normal 或 abnormal 并简述"
             "\"background\":背景的详细描述")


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
    ap.add_argument("--q", default=DEFAULT_Q)
    ap.add_argument("--device", default="cuda:0")
    args = ap.parse_args()
    if not os.path.isfile(args.image):
        print(json.dumps({"error": "image not found: %s" % args.image}, ensure_ascii=False))
        return 2
    try:
        import torch
        from transformers import Qwen2_5_VLForConditionalGeneration, Qwen2_5_VLProcessor
        from qwen_vl_utils import process_vision_info
        torch_dtype = torch.bfloat16 if torch.cuda.is_available() else torch.float32
        device = "cuda:0" if args.device.startswith("cuda") and torch.cuda.is_available() else "cpu"
        processor = Qwen2_5_VLProcessor.from_pretrained(MODEL_DIR, trust_remote_code=True,
                                                        min_pixels=512 * 512, max_pixels=1280 * 1280)
        model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
            MODEL_DIR, trust_remote_code=True, torch_dtype=torch_dtype,
            device_map="auto" if device.startswith("cuda") else "cpu").eval()
        messages = [
            {"role": "user", "content": [
                {"type": "image", "image": args.image},
                {"type": "text", "text": args.q},
            ]},
        ]
        text = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        image_inputs, _ = process_vision_info(messages)
        inputs = processor(text=[text], images=image_inputs, return_tensors="pt").to(device)
        with torch.no_grad():
            gen = model.generate(**inputs, max_new_tokens=700, do_sample=False)
        out = processor.batch_decode(gen[:, inputs["input_ids"].shape[1]:], skip_special_tokens=True)[0]
        try:
            data = extract_json(out)
        except Exception:
            data = {"raw": out}
        print(json.dumps({"answer": data}, ensure_ascii=False))
        return 0
    except Exception as e:
        print(json.dumps({"error": "vlm error: %s" % e}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())