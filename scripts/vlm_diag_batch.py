# -*- coding: utf-8 -*-
"""VideoCreat 批量画面诊断（本地 Qwen2.5-VL，模型只加载一次）。
用法:
  C:\\VLM\\venv\\Scripts\\python.exe vlm_diag_batch.py --images <JSON文件: {"name": "绝对路径", ...}> > out.json
输出: 每行一个 JSON {"name": ..., "answer": {...} / "raw": "..." / "error": "..."}
"""
import argparse
import json
import os
import re
import sys

MODEL_DIR = r"C:\VLM\models\Qwen2.5-VL-3B-Instruct"
os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"

DEFAULT_Q = ("仔细看这张图片，回答以下问题，只输出一个 JSON 对象："
             "\"people\":画面里总共有几个人类（含小朋友/儿童）？只填数字。"
             "\"animals\":画面里有哪些动物（逐个列出，没有就空数组）？"
             "\"main_subject\":画面的主体是什么？"
             "\"proportion\":主体的身体比例是否正常（头身比、四肢长度、体型）？normal 或 abnormal"
             "\"composition\":构图是否正常？主体是否过小、是否居中在单调空背景里、是否有被裁切？normal 或 abnormal")

Q_DETAIL = ("详细描述这张图片的画面：主体动物的大小（占画面比例）、位置、姿态、身体比例哪里异常、"
            "背景内容、画面里有没有人物。用中文回答，不要输出 JSON。")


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
    ap.add_argument("--images", required=True, help="JSON 文件: {\"name\": \"绝对路径\"}")
    ap.add_argument("--q", default=DEFAULT_Q)
    ap.add_argument("--device", default="cuda:0")
    args = ap.parse_args()
    with open(args.images, encoding="utf-8") as f:
        imgs = json.load(f)
    if not isinstance(imgs, dict) or not imgs:
        print(json.dumps({"error": "images 必须是 {name: path} 对象"}, ensure_ascii=False))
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
        for name, path in imgs.items():
            if not os.path.isfile(path):
                print(json.dumps({"name": name, "error": "image not found"}, ensure_ascii=False))
                continue
            try:
                messages = [
                    {"role": "user", "content": [
                        {"type": "image", "image": path},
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
                print(json.dumps({"name": name, "answer": data}, ensure_ascii=False), flush=True)
            except Exception as e:
                print(json.dumps({"name": name, "error": "vlm error: %s" % e}, ensure_ascii=False), flush=True)
        return 0
    except Exception as e:
        print(json.dumps({"error": "vlm init error: %s" % e}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())