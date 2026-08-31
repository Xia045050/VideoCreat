#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
英语故事动画工坊 — 后端
=====================
儿童卡通风格英语启蒙视频制作工具。
零第三方依赖（标准库 + urllib）。
"""
import argparse
import hashlib
import io
import json
import mimetypes
import os
import random
import re
import threading
import time
import uuid
import zlib
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse
from urllib.request import Request, urlopen

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "data")
STATIC_DIR = os.path.join(ROOT, "static")
IMAGES_DIR = os.path.join(DATA_DIR, "images")

for d in (DATA_DIR, STATIC_DIR, IMAGES_DIR):
    os.makedirs(d, exist_ok=True)

# ---- API Keys ----
# 密钥不写进代码/仓库：优先读环境变量，其次读 scripts\secret.cmd（该文件不入库）。
# 需要的变量名：AGNES_CHAT_KEY / AGNES_IMAGE_KEY / AGNES_VIDEO_KEY / BIGMODEL_KEY
def _load_secret_cmd():
    secrets = {}
    path = os.path.join(ROOT, "scripts", "secret.cmd")
    if os.path.exists(path):
        with open(path, "rb") as f:
            for raw in f.read().decode("gbk", errors="ignore").splitlines():
                line = raw.strip()
                if line.lower().startswith("set ") and "=" in line:
                    k, _, v = line[4:].strip().partition("=")
                    secrets[k.strip().upper()] = v.strip()
    return secrets

_SECRETS = _load_secret_cmd()

def _sk(name):
    return os.environ.get(name) or _SECRETS.get(name, "")

AGNES_KEYS = {
    "chat": {
        "key": _sk("AGNES_CHAT_KEY"),
        "url": "https://apihub.agnes-ai.com/v1/chat/completions",
        "model": "agnes-2.0-flash",
    },
    "image": {
        "key": _sk("AGNES_IMAGE_KEY"),
        "url": "https://apihub.agnes-ai.com/v1/images/generations",
        "model": "agnes-image-2.1-flash",
    },
    "video": {
        "key": _sk("AGNES_VIDEO_KEY"),
        "create_url": "https://apihub.agnes-ai.com/v1/videos",
        "poll_url": "https://apihub.agnes-ai.com/agnesapi",
        "model": "agnes-video-2.5-flash",
    },
}
BIGMODEL_KEY = _sk("BIGMODEL_KEY")
BIGMODEL_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
BIGMODEL_MODEL = "glm-5.2"

# ---- Story Generation Prompt ----
STORY_PROMPT_TPL = """你是儿童英语启蒙故事编剧。用户会给一个主题，你要创作一个约1分钟的中文小故事（300-450字），用于3-6岁儿童快速记忆英语单词。

要求：
1. 故事主角必须是乖巧可爱的小动物（如小白兔、小猫、小狗、小刺猬、小松鼠、小鸭子、小老鼠、小青蛙、小熊、小狐狸、小企鹅、小乌龟等），主题内容由小动物来演绎（例如主题是"消防员"，就写"小兔子消防员"；主题是"游泳"，就写"小鸭子学游泳"）。
{words_rule}
3. 把每个单词的中文意思自然融入故事情节，帮助孩子理解记忆；严禁出现任何谐音、拟音词或拼音助记（例如"非儿门"这类读音词一个都不许有）。
4. 故事结尾自然地引出并重复这些英文单词。
5. 故事要口语化、有趣、有画面感，适合家长口播或配音。
6. 把故事切分为正好10个场景，每个场景给出：中文段落文本（每幕1-2句话）+ 适合AI生图的英文图片提示词（卡通绘本风，主角小动物形象一致）。英文图片提示词必须包含具体的动作动词（如奔跑、跳跃、挥手、泼水、扑火、飞驰、呼救、跳舞等），画面要有动感，避免静态摆拍。大多数场景画面里要出现主角小动物；但允许个别场景不出现主角（例如刺耳的警报声、着火的厨房、飞驰的消防车等以环境/事物为主的气氛画面），这样画面更丰富、不单调。若某幕不需要主角出现，在该幕JSON里加"no_protagonist": true，且其提示词只描述环境/事物的动态（如火焰翻腾、警灯闪烁）、不提到主角。
7. 额外输出主角的"定妆描述"："character"——一句英文，**非常详细**地描述主角固定不变的外观：物种与毛色、眼睛颜色、每一件服饰（衣服/帽子/背心/围巾/鞋子等）的颜色与样式细节、配饰、以及 1-2 个便于识别的特征（如尾巴尖是白色）。至少 40 个英文单词。这份描述会用于生成角色参考图并约束所有分镜，必须足够详细才能保证每张图高度一致。

只输出一个 JSON 对象，格式：
{{"title":"故事标题","words":[{{"en":"英文","zh":"中文意思"}}],"story":"完整故事文本","character":"主角固定服饰外观的英文描述（一句话，不超过25个词）","scenes":[{{"text":"场景中文段落","prompt_en":"英文图片提示词","no_protagonist":false}}]}}
不要输出任何其他内容。

主题：{theme}"""

ENGLISH_PROMPT_TPL = """你是儿童英语启蒙故事翻译。下面是一个中文故事（含分场景段落），请把它改写成一份约1分半钟（90秒）的英语故事讲解，用于3-6岁儿童英语启蒙动画配音。

要求：
1. 英语故事的第一句话必须以 "One day" 开头（例如：One day, a little rabbit wanted to be a firefighter.），用这个开头自然引出主角和故事。
2. 句式语法必须极其简单：短句为主，每句不超过8-10个词，一般现在时，不用从句和复杂时态，只用启蒙级词汇（颜色、动物、动作、日常物品等常见词）。
3. 保留中文故事里的2-3个英文单词教学点：开头用英语简单引入，结尾把英文单词重复说出来、停顿教读；不要出现任何谐音、拟音或拼音助记。
4. 全篇朗读时长约90秒，字数约150-200个英语单词。
5. 把英语故事按中文场景顺序切分，每个场景对应一段（场景数量与中文一致）。

只输出一个 JSON 对象，格式：
{{"story_en":"完整英语故事（约150-200词）","scenes":[{{"n":1,"text_en":"第1个场景的英语段落"}}]}}
不要输出任何其他内容。

【中文故事】
{story}"""

PROMPT_REWRITE_TPL = """你是儿童绘本分镜画面的提示词设计师。当前画面的英文提示词是：

"{prompt}"

用户的修改要求：{instruction}

请先理解这条要求的真正含义（可能是增加、删除、替换某个元素，也可能是更换场景/时间/天气/动作/角色状态，甚至要求整体重画），然后以设计师的身份重新组织出一版完整的新提示词。

要求：
1. 新提示词必须是完整重写的成品：描述自洽、元素自然衔接。绝对不允许把用户的要求原文拼到原提示词后面，也不允许保留与新要求矛盾的旧描述。
2. 要求删除的元素要彻底移除（不得只加"no xxx"敷衍），同时保持画面其余状态与原来一致——注意被删元素对画面的连带影响（例如删掉"手持水枪灭火"，火势/烟雾程度不应变得更猛烈，该是余烟就是余烟）；要求替换的元素直接写成新内容；更换场景时环境、光线、动作都要按新场景重新描述。
3. 与修改无关且不冲突的元素尽量保留，保持镜头连贯。
4. 保持卡通绘本风格、明亮柔和色彩、圆润可爱的角色造型；主角小动物的形象、颜色、服饰保持一致（除非用户明确要求改变）。如果提示词是单词闪卡（单个物品/动物），则保持纯色背景、主体居中突出的卡片构图。
5. 画面不出现任何文字、字母、水印；画面有动感、构图完整。
6. 只输出重新组织后的英文提示词本身，不要引号、不要解释、不要任何其他文字。绝对不要输出中文。

修改后的提示词："""

IMAGE_STYLE = ", cute cartoon storybook style, bright soft colors, cute rounded character design, simple clean background, gentle warm lighting, wide 16:9 composition, dynamic action, vivid motion, lively energetic scene, the main animal appears at a small to medium size within the scenery, surrounded by the scene environment, not filling the whole frame, healthy body proportions, balanced composition, no text, no letters, no watermark"

# 存量提示词的净化规则：旧提示词里的 "children's ... style" 会诱导画面出现小朋友，
# 生成/重新生成时先替换掉（IMAGE_ANATOMY_FIX 已全局禁止人物出现）
_PROMPT_CLEANUPS = (
    ("children's cartoon picture book style", "cute storybook cartoon style"),
    ("children's picture book style", "storybook style"),
    ("children's book illustration style", "storybook illustration style"),
    ("children's book style", "storybook style"),
    ("children's storybook style", "cute storybook style"),
    ("children's cartoon style", "storybook cartoon style"),
    ("children's flashcard illustration style", "cute flashcard illustration style"),
    ("teaching children to say the words", "teaching the words aloud to the audience"),
    ("teaching children", "teaching the audience"),
    ("the children", "the audience"),
)


def sanitize_scene_prompt(prompt):
    """把提示词里会误导画面出现人类的措辞清理掉（children → storybook 等）。"""
    if not prompt:
        return prompt
    for a, b in _PROMPT_CLEANUPS:
        prompt = prompt.replace(a, b)
    return prompt


# 按主体类型选用的解剖/内容约束（图片 API 不支持 negative_prompt，只能内嵌到提示词末尾）
# 默认（动物/场景）：腿的数量按物种（禽类两条腿），不硬编码 four legs
IMAGE_ANATOMY_FIX = ", exactly one tail, single tail only, no extra or duplicated tails, natural body anatomy, one head, two ears, two eyes, the correct number of legs for its species, no extra limbs, no deformities, no mutations, no distorted body, no people, no children, no kids, no humans anywhere in the picture, no extra characters in the background"
# 人物词闪卡（fireman/teacher/mother…主体本来就是人，不能禁人）
IMAGE_PERSON_FIX = ", natural human anatomy, one head, two arms, two legs, friendly cute face, natural body proportions, no deformities, no extra limbs, no text, no letters, no watermark"
# 禽类（两条腿、有喙、有翅膀）
IMAGE_BIRD_FIX = ", exactly one tail, natural bird anatomy, one head, two wings, two legs, a beak, no extra limbs, no deformities, no mutations, no distorted body, no people, no children, no humans anywhere in the picture, no text, no letters, no watermark"

# 人物词/禽类词识别（单词卡按主体类型选约束）
PERSON_EN_WORDS = {"fireman", "firefighter", "policeman", "police", "doctor", "teacher", "mother",
                   "father", "mom", "mum", "dad", "boy", "girl", "friend", "people", "person",
                   "student", "kid", "child", "baby", "brother", "sister", "grandma", "grandpa",
                   "family", "singer", "player", "clown", "king", "queen", "driver", "farmer",
                   "worker", "nurse", "soldier", "pilot", "cook", "man", "woman", "artist"}
PERSON_ZH_HINTS = ("妈妈", "爸爸", "男孩", "女孩", "朋友", "老师", "医生", "护士", "农民",
                   "司机", "士兵", "歌手", "工人", "厨师", "国王", "王后", "宝宝", "婴儿", "爷爷",
                   "奶奶", "哥哥", "姐姐", "弟弟", "妹妹", "家庭", "孩子", "夫人", "雪人")
BIRD_EN_WORDS = {"duck", "chicken", "hen", "rooster", "bird", "owl", "penguin", "parrot",
                 "goose", "swan", "eagle"}


def word_subject_type(en, zh=""):
    """单词主体类型：person（人物）/ bird（禽类）/ other（动物或物品）。"""
    enl = (en or "").strip().lower()
    if enl in PERSON_EN_WORDS or any(h in (zh or "") for h in PERSON_ZH_HINTS):
        return "person"
    if enl in BIRD_EN_WORDS:
        return "bird"
    return "other"

# 小动物主角关键词（用于生成结果的文字化校验：故事里必须出现小动物）
ANIMAL_KEYWORDS = ("小兔", "兔子", "小猫", "小猫咪", "小狗", "小狗狗", "小刺猬", "刺猬", "小松鼠",
                   "松鼠", "小鸭", "鸭子", "小老鼠", "老鼠", "小熊", "小狐狸", "狐狸", "小猪",
                   "小乌龟", "乌龟", "小鸡", "小羊", "小牛", "小蚂蚁", "小蜜蜂", "小蝴蝶",
                   "小青蛙", "青蛙", "小企鹅", "企鹅", "小猫头鹰", "猫头鹰", "小浣熊", "浣熊",
                   "小鹿", "梅花鹿", "小熊猫", "小考拉", "考拉", "小仓鼠", "仓鼠", "小猴子", "猴子")

VIDEO_PROMPT_TPL = "让这张绘本画面动起来：动作轻柔自然、流畅生动，保持角色的外形和服装完全一致，镜头轻微平移推拉，明亮愉快的氛围，绘本卡通风格，角色不说话（不要出现讲话般反复张合的口型），但喜怒哀乐表情自然呈现（大笑、哭泣时嘴巴自然张开没有问题），画面中不要出现任何文字。"

# 主角定妆描述模板：从已有故事推导主角固定服饰（用于旧项目的图片服饰一致性）
CHARACTER_TPL = """你是儿童绘本角色设计师。根据下面的中文故事和第一幕的英文图片提示词，用一句英文**非常详细**地描述主角小动物固定不变的外观：物种与毛色、眼睛颜色、每一件服饰的颜色与样式、配饰、1-2 个便于识别的特征，至少 40 个英文单词，供所有分镜图片保持一致。

【中文故事】
{story}

【第一幕提示词】
{first_prompt}

要求：只描述外观和服饰，不描述动作、场景、背景；不超过25个英文单词；以 "The protagonist is" 开头；只输出这一句话。"""

# 固定带读幕：主角带读重点词汇。中文台词「小朋友跟我读，XXX，XXX，XXX」，每个单词之间停顿1秒。
DRILL_SCENE_PROMPT = ("The little animal protagonist stands alone in front of a small classroom blackboard, "
                      "waving one paw and smiling warmly, teaching the words aloud to the audience, "
                      "bright cheerful classroom with crayons and picture books, the little animal is the "
                      "only character in the picture, no people, no children, no students, cute and friendly")

# 带读幕的识别标记（中文台词开头）：用于区分「旧项目第10幕已是带读幕」与「新项目需要追加第11幕」
DRILL_MARK = "小朋友们，跟我读！"

def fixed_drill_scene(proj):
    """构造固定带读幕（最后一幕）的台词与提示词，基于项目重点词汇。不足10幕或无词汇时返回 None。"""
    words = proj.get("words") or []
    scenes = proj.get("scenes") or []
    if len(scenes) < 10 or not words:
        return None
    zh = "，".join(w.get("en", "") for w in words if w.get("en"))
    if not zh:
        return None
    # 带读幕台词本身即中英混合（中文指令 + 英文单词），中英两行保持一致
    mixed = f"{DRILL_MARK}{zh}！你们真棒！（每个单词之间停顿1秒）"
    return {
        "text": mixed,
        "text_en": mixed,
        "prompt_en": DRILL_SCENE_PROMPT,
    }

def is_drill_scene(s):
    return bool(s) and str(s.get("text", "")).startswith(DRILL_MARK)

def apply_fixed_drill_scene(proj):
    """把最后一幕固定为带读幕。

    - 新项目：LLM 生成10幕故事 + 追加第11幕带读幕（共11幕）
    - 旧项目：第10幕已是带读幕则原地覆盖（保持10幕不动）
    成功返回 True。
    """
    s = fixed_drill_scene(proj)
    if not s:
        return False
    scenes = proj["scenes"]
    idx = None
    if len(scenes) >= 11:
        idx = 10  # 新项目结构：第11幕是带读幕
    elif len(scenes) == 10 and is_drill_scene(scenes[9]):
        idx = 9  # 旧项目：第10幕已是带读幕
    elif len(scenes) == 10:
        # 10幕但第10幕不是带读幕（异常情况）→ 按新项目处理，追加第11幕
        scenes.append({
            "n": 11,
            "text": "",
            "text_en": "",
            "prompt_en": "",
            "img_url": None,
            "file": None,
            "updated_at": now(),
        })
        idx = 10
    else:
        return False  # 不足10幕，不追加
    scene = scenes[idx]
    scene["text"] = s["text"]
    scene["text_en"] = s["text_en"]
    scene["prompt_en"] = s["prompt_en"]
    scene["updated_at"] = now()
    return True

# ---- Helpers ----
# 全局锁：串行化「读项目→修改→保存」的短临界区（保护 JSON 不被并发覆盖）。
# 生图/生视频等长网络操作不持此锁（否则一张图生成 1~4 分钟会堵死所有页面请求 → 整站白屏），
# 改用下面的项目级生成锁：同一项目串行，不同项目与页面浏览互不阻塞。
_MUTEX = threading.Lock()
_GEN_LOCKS = {}
_GEN_LOCKS_GUARD = threading.Lock()
_LONG_POST_KEYS = {"scenes", "character-ref", "word-images", "story-pdf", "collect", "videos", "eng", "voiceover"}
# 单次生图请求的总时间预算（秒）：外部生图/校验服务慢或故障时，
# 在预算内尽快返回明确错误，避免长时间占住项目生成锁导致其它任务全部卡住。
GEN_TIME_BUDGET = 360


def _gen_lock(pid):
    with _GEN_LOCKS_GUARD:
        if pid not in _GEN_LOCKS:
            _GEN_LOCKS[pid] = threading.Lock()
        return _GEN_LOCKS[pid]


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")

def ts():
    return int(time.time() * 1000)

def safe_join(root, *parts):
    root = os.path.normpath(root)
    p = os.path.normpath(os.path.join(root, *parts))
    if p != root and p.startswith(root + os.sep):
        return p
    return None

def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default

def atomic_write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)

def project_path(pid):
    return safe_join(DATA_DIR, pid + ".json")

AUDIO_DIR = os.path.join(DATA_DIR, "audio")


def project_audio_dir(pid):
    d = os.path.join(AUDIO_DIR, pid)
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    return d


def _ffprobe_duration(path):
    """用 ffprobe 读音频时长（秒），失败返回 0。"""
    import subprocess as _sp
    try:
        r = _sp.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                     "-of", "default=noprint_wrappers=1:nokey=1", path],
                    capture_output=True, text=True, timeout=60)
        return float(r.stdout.strip().splitlines()[-1])
    except Exception:
        return 0.0


def _ffmpeg_exe():
    import shutil
    p = shutil.which("ffmpeg")
    if p:
        return p
    import glob
    hits = glob.glob(r"C:\Users\80719\AppData\Local\Microsoft\WinGet\Packages\*ffmpeg*\bin\ffmpeg.exe")
    return hits[0] if hits else "ffmpeg"


def _concat_audio(files, out_path):
    """用 ffmpeg 把多段（可能不同格式）音频拼接为一个文件。返回 (成功, 错误信息)。"""
    import subprocess as _sp
    try:
        inputs = []
        fc = ""
        for i, f in enumerate(files):
            inputs += ["-i", f]
            fc += "[%d:a]" % i
        fc += "concat=n=%d:v=0:a=1[out]" % len(files)
        cmd = [_ffmpeg_exe(), "-y", *inputs, "-filter_complex", fc, "-map", "[out]", "-b:a", "128k", out_path]
        r = _sp.run(cmd, capture_output=True, timeout=600)
        if os.path.isfile(out_path) and os.path.getsize(out_path) > 1000:
            return True, ""
        err = (r.stderr or b"")[-300:].decode("utf-8", errors="replace")
        return False, err or ("输出文件异常: %s" % out_path)
    except Exception as e:
        return False, str(e)


def project_images_dir(pid):
    p = safe_join(IMAGES_DIR, pid)
    if p:
        os.makedirs(p, exist_ok=True)
    return p

def list_projects():
    items = []
    for fn in os.listdir(DATA_DIR):
        if not fn.endswith(".json") or fn in ("wordlist.json", "wordbank.json"):
            continue
        d = read_json(os.path.join(DATA_DIR, fn))
        if not d:
            continue
        items.append({
            "id": d["id"], "theme": d.get("theme", ""), "title": d.get("title", ""),
            "created_at": d.get("created_at", ""),
            "scene_count": len(d.get("scenes") or []),
            "image_count": sum(1 for s in (d.get("scenes") or []) if s.get("img_url")),
            "video_count": len(d.get("videos") or []),
        })
    items.sort(key=lambda x: x["created_at"], reverse=True)
    return items

def get_project(pid):
    p = project_path(pid)
    return read_json(p) if p else None

def save_project(proj):
    p = project_path(proj["id"])
    if p:
        atomic_write_json(p, proj)


# ---- 儿童启蒙 0-1000 词表 & 艾宾浩斯遗忘曲线单词库 ----
WORDLIST_PATH = os.path.join(DATA_DIR, "wordlist.json")
WORDBANK_PATH = os.path.join(DATA_DIR, "wordbank.json")
EBBINGHAUS_INTERVALS = (1, 2, 4, 7, 15, 30, 60, 120)  # 艾宾浩斯遗忘曲线复习间隔（天）
WORD_CARD_COLORS = ["light blue", "light green", "light pink", "light yellow", "light purple",
                    "peach", "mint", "sky blue", "lavender", "cream", "coral", "pale orange"]
WORD_IMG_PROMPT_TPL = "A cute cartoon {en} ({zh}), the {en} is the only subject, big and centered, solid {color} plain background, cute flashcard illustration style, simple clean composition, bright cheerful colors, no text, no letters, no watermark, no other objects"


def load_wordlist():
    """加载儿童启蒙 0-1000 词表。返回 [{en, zh, phonetic}, ...]"""
    raw = read_json(WORDLIST_PATH) or []
    out = []
    for w in raw:
        if isinstance(w, (list, tuple)) and len(w) >= 3:
            en = str(w[0]).strip()
            if en:
                out.append({"en": en, "zh": str(w[1]).strip(), "phonetic": str(w[2]).strip()})
    return out


def load_wordbank():
    """加载单词库。返回 {en_lower: {en, zh, phonetic, first_seen, seen_count, last_seen, next_review, history}, ...}"""
    d = read_json(WORDBANK_PATH) or {}
    return d.get("words") or {}


def save_wordbank(words):
    """持久化单词库。"""
    atomic_write_json(WORDBANK_PATH, {"updated_at": now(), "words": words})


def next_review_date(seen_count, last_seen):
    """按艾宾浩斯遗忘曲线计算下次复习日期。"""
    idx = min(max(seen_count - 1, 0), len(EBBINGHAUS_INTERVALS) - 1)
    days = EBBINGHAUS_INTERVALS[idx]
    try:
        base = datetime.strptime(last_seen, "%Y-%m-%d")
    except (TypeError, ValueError):
        base = datetime.now()
    return (base + timedelta(days=days)).strftime("%Y-%m-%d")


def pick_core_words(n=3):
    """按艾宾浩斯遗忘曲线挑选 n 个核心单词：

    1) 优先选「今天到期复习」的已入库单词（next_review <= 今天），按到期先后排序
    2) 不够补「从未出现在词库」的新单词（来自 0-1000 词表，随机）
    3) 还不够补「出现次数最少」的词库单词（频率低优先）
    """
    wordlist = load_wordlist()
    bank = load_wordbank()
    today = time.strftime("%Y-%m-%d")
    # 到期复习词：按下次复习日期升序
    due = sorted(
        (w for w in bank.values() if (w.get("next_review") or "") <= today),
        key=lambda w: w.get("next_review") or "9999-99-99")
    picked = []
    for w in due:
        if len(picked) >= n:
            break
        picked.append({"en": w["en"], "zh": w["zh"], "phonetic": w.get("phonetic", ""),
                       "pos": w.get("pos", ""), "ipa": w.get("ipa", ""), "bl": w.get("bl", 0)})
    # 补从未出现的新词
    if len(picked) < n:
        known = {w["en"].lower() for w in bank.values()}
        fresh = [w for w in wordlist if w["en"].lower() not in known]
        random.shuffle(fresh)
        for w in fresh:
            if len(picked) >= n:
                break
            picked.append(w)
    # 词表用尽？补出现次数最少 | 最近最久未用
    if len(picked) < n:
        rare = sorted(bank.values(), key=lambda w: (w.get("seen_count", 0), w.get("last_seen") or ""))
        for w in rare:
            if len(picked) >= n:
                break
            if any(p["en"].lower() == w["en"].lower() for p in picked):
                continue
            picked.append({"en": w["en"], "zh": w["zh"], "phonetic": w.get("phonetic", ""),
                           "pos": w.get("pos", ""), "ipa": w.get("ipa", ""), "bl": w.get("bl", 0)})
    return picked[:n]


def record_project_words(proj):
    """把项目的核心单词记入单词库（日期+项目名），按艾宾浩斯曲线更新复习计划。"""
    words = proj.get("words") or []
    if not words:
        return
    bank = load_wordbank()
    today = time.strftime("%Y-%m-%d")
    changed = False
    for w in words:
        en = str(w.get("en") or "").strip()
        if not en:
            continue
        key = en.lower()
        rec = bank.get(key)
        if not rec:
            rec = {"en": en, "zh": w.get("zh", ""), "phonetic": w.get("phonetic", ""),
                   "pos": w.get("pos", ""), "ipa": w.get("ipa", ""), "bl": w.get("bl", 0),
                   "first_seen": today, "seen_count": 0, "last_seen": None,
                   "next_review": today, "history": []}
            bank[key] = rec
        else:
            # 项目里有但词库缺的词性/音标，顺手补上（跨项目累积）
            if w.get("pos") and not rec.get("pos"):
                rec["pos"] = w.get("pos")
            if w.get("ipa") and not rec.get("ipa"):
                rec["ipa"] = w.get("ipa")
        # 同一项目不重复记录
        if any(h.get("project_id") == proj.get("id") for h in rec.get("history", [])):
            continue
        rec["seen_count"] = rec.get("seen_count", 0) + 1
        rec["last_seen"] = today
        rec["next_review"] = next_review_date(rec["seen_count"], today)
        rec.setdefault("history", []).append({
            "date": today, "project": proj.get("title", ""), "project_id": proj.get("id", "")})
        changed = True
    if changed:
        save_wordbank(bank)


def sync_wordbank_from_projects():
    """扫描所有项目，把历史项目的核心单词补录进单词库（幂等，按项目创建日期记录）。"""
    bank = load_wordbank()
    changed = False
    for fn in sorted(os.listdir(DATA_DIR)):
        if not fn.endswith(".json") or fn in ("wordlist.json", "wordbank.json"):
            continue
        proj = read_json(os.path.join(DATA_DIR, fn))
        if not proj or not proj.get("id"):
            continue
        words = proj.get("words") or []
        if not words:
            continue
        created = str(proj.get("created_at") or "")[:10] or time.strftime("%Y-%m-%d")
        for w in words:
            en = str(w.get("en") or "").strip()
            if not en:
                continue
            key = en.lower()
            rec = bank.get(key)
            if not rec:
                rec = {"en": en, "zh": w.get("zh", ""), "phonetic": w.get("phonetic", ""),
                       "pos": w.get("pos", ""), "ipa": w.get("ipa", ""), "bl": w.get("bl", 0),
                       "first_seen": created, "seen_count": 0, "last_seen": None,
                       "next_review": created, "history": []}
                bank[key] = rec
            else:
                if w.get("pos") and not rec.get("pos"):
                    rec["pos"] = w.get("pos")
                if w.get("ipa") and not rec.get("ipa"):
                    rec["ipa"] = w.get("ipa")
            if any(h.get("project_id") == proj["id"] for h in rec.get("history", [])):
                continue
            rec["seen_count"] = rec.get("seen_count", 0) + 1
            rec["last_seen"] = created
            rec["next_review"] = next_review_date(rec["seen_count"], created)
            rec.setdefault("history", []).append({
                "date": created, "project": proj.get("title", ""), "project_id": proj.get("id", "")})
            changed = True
    if changed:
        save_wordbank(bank)


WORD_INFO_PROMPT_TPL = """给出下面每个英文单词的「词性」「标准音标（IPA）」和「难度等级（BL）」：
- 词性直接用中文：名词 / 动词 / 形容词 / 副词 / 介词 / 连词 / 代词 / 数词 / 感叹词 / 短语（不要用 n. v. 这类缩写）
- 音标是 IPA，用斜杠包起来，例如 /ˈæpl/，英式/美式选一种即可
- 难度 BL 是面向 3-6 岁孩子的相对难度（参考蓝思风格，整百数）：
  最基础高频词 BL200，常用词 BL300-400，进阶词 BL500-600，较高阶 BL700-800，超出幼儿阶段 BL900-1000

单词列表：
{items}

只输出一个纯 JSON 对象，键为单词小写，值为 {{"pos": "名词", "ipa": "/音标/", "bl": 300}}（bl 是 100-1000 的整百数字）。不要 markdown 代码块，不要其他文字。"""


def enrich_word_info(words):
    """用 LLM 批量补齐缺失的「词性(pos)/音标(ipa)」。只做网络调用与解析，不写任何文件。

    words: [{en, zh, pos?, ipa?}, ...]，缺啥补啥，无缺失直接返回空 dict。
    返回 {en_lower: {"pos","ipa"}}；LLM 失败返回空 dict（不阻塞页面）。
    调用方拿到结果后必须在 _MUTEX 内用 apply_word_info 写回（遵守锁纪律）。
    """
    missing = []
    for w in words or []:
        en = str(w.get("en") or "").strip()
        if not en:
            continue
        if not (w.get("pos") and w.get("ipa") and w.get("bl")):
            missing.append({"en": en, "zh": str(w.get("zh") or "")})
    if not missing:
        return {}
    items = "\n".join(f"- {m['en']}（{m['zh']}）" for m in missing)
    prompt = WORD_INFO_PROMPT_TPL.format(items=items)
    info = {}
    for provider in ("agnes", "bigmodel"):
        text = llm_chat([{"role": "user", "content": prompt}], provider=provider)
        if not text:
            continue
        try:
            data = extract_json(text)
        except Exception:
            continue
        if isinstance(data, dict):
            for k, v in data.items():
                if isinstance(v, dict):
                    pos = str(v.get("pos") or "").strip()
                    ipa = str(v.get("ipa") or "").strip()
                    try:
                        bl = int(float(str(v.get("bl") or "0").strip()))
                    except (TypeError, ValueError):
                        bl = 0
                    if bl > 0:
                        bl = min(1000, max(100, int(round(bl / 100.0)) * 100))  # 归整到整百
                    if pos or ipa or bl:
                        info[str(k).strip().lower()] = {"pos": pos, "ipa": ipa, "bl": bl}
        if info:
            break
    return info


def apply_word_info(proj, info):
    """把 enrich_word_info 的结果写回项目（words + word_cards）与词库。必须在 _MUTEX 内调用。"""
    if not info:
        return False
    words = proj.get("words") or []
    cards = proj.setdefault("word_cards", [])
    dirty = False
    for i, w in enumerate(words):
        got = info.get(str(w.get("en") or "").strip().lower())
        if not got:
            continue
        w["pos"] = got["pos"]
        w["ipa"] = got["ipa"]
        w["bl"] = got["bl"]
        while len(cards) < len(words):
            cards.append({"en": w.get("en", ""), "zh": w.get("zh", ""), "phonetic": w.get("phonetic", ""),
                          "pos": w.get("pos", ""), "ipa": w.get("ipa", ""), "bl": w.get("bl", 0),
                          "img_url": None, "file": None, "updated_at": None})
        cards[i]["pos"] = got["pos"]
        cards[i]["ipa"] = got["ipa"]
        cards[i]["bl"] = got["bl"]
        dirty = True
    if dirty:
        save_project(proj)
        # 同步词库（跨项目累积：以后选词直接带出词性/音标，不再调用 LLM）
        try:
            bank = load_wordbank()
            changed = False
            for en in info:
                rec = bank.get(en)
                if rec:
                    rec["pos"] = info[en]["pos"]
                    rec["ipa"] = info[en]["ipa"]
                    rec["bl"] = info[en]["bl"]
                    changed = True
            if changed:
                save_wordbank(bank)
        except Exception as e:
            print(f"[word_info] 词库回写失败: {e}")
        print(f"[word_info] 已补全 {len(info)} 个单词的词性/音标/难度")
    return dirty


def word_image_prompt(word):
    """生成单词图片提示词：纯色背景、主体突出。"""
    color = WORD_CARD_COLORS[zlib.crc32(word["en"].encode("utf-8")) % len(WORD_CARD_COLORS)]
    return WORD_IMG_PROMPT_TPL.format(en=word["en"], zh=word.get("zh", ""), color=color)


def build_story_prompt(theme, core_words=None):
    """构造中文故事提示词，若给定 core_words 则强制使用这些单词。"""
    if core_words:
        lines = "\n".join(f"{i+1}. {w['en']}（{w['zh']}）" for i, w in enumerate(core_words))
        words_rule = (
            f"2. 本故事必须教读以下 {len(core_words)} 个指定单词，一个都不许换：\n{lines}\n"
            "   把每个单词的中文意思自然融入故事情节，帮助孩子理解记忆；严禁出现任何谐音、拟音词或拼音助记。")
    else:
        words_rule = "2. 围绕主题选择2-3个英语单词/短语，难度适合启蒙（名词/简单短语优先）。"
    return STORY_PROMPT_TPL.format(theme=theme, words_rule=words_rule)


# ---- LLM call ----
def llm_chat(messages, max_tokens=4000, provider="agnes"):
    """Call LLM chat API. Returns response text or None on failure."""
    if provider == "agnes":
        conf = AGNES_KEYS["chat"]
        body = json.dumps({"model": conf["model"], "messages": messages, "max_tokens": max_tokens}).encode("utf-8")
        req = Request(conf["url"], data=body, headers={
            "Authorization": "Bearer " + conf["key"],
            "Content-Type": "application/json"})
        try:
            with urlopen(req, timeout=120) as r:
                d = json.loads(r.read().decode("utf-8"))
            return d["choices"][0]["message"].get("content") or ""
        except Exception as e:
            print(f"[llm] agnes error: {e}")
            return None
    elif provider == "bigmodel":
        body = json.dumps({"model": BIGMODEL_MODEL, "messages": messages, "max_tokens": max_tokens}).encode("utf-8")
        req = Request(BIGMODEL_URL, data=body, headers={
            "Authorization": "Bearer " + BIGMODEL_KEY,
            "Content-Type": "application/json"})
        try:
            with urlopen(req, timeout=120) as r:
                d = json.loads(r.read().decode("utf-8"))
            return d["choices"][0]["message"].get("content") or ""
        except Exception as e:
            print(f"[llm] bigmodel error: {e}")
            return None
    return None

def extract_json(text):
    """Extract first JSON object from text (handle markdown fences)."""
    text = text.strip()
    # Remove markdown fences
    text = re.sub(r'^```(?:json)?\s*', '', text)
    text = re.sub(r'\s*```$', '', text)
    text = text.strip()
    if not text.startswith("{"):
        idx = text.index("{")
        if idx >= 0:
            text = text[idx:]
    # Balance braces
    depth = 0
    start = -1
    for i, ch in enumerate(text):
        if ch == "{":
            if start < 0:
                start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start >= 0:
                try:
                    return json.loads(text[start:i+1])
                except json.JSONDecodeError:
                    return None
    return None


def extract_json_list(text):
    """Extract first JSON array from text (handle markdown fences)."""
    text = text.strip()
    text = re.sub(r'^```(?:json)?\s*', '', text)
    text = re.sub(r'\s*```$', '', text)
    text = text.strip()
    start = text.find("[")
    end = text.rfind("]")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except Exception:
            pass
    try:
        return json.loads(text)
    except Exception:
        return None


def translate_chunks_to_zh(chunks):
    """把英文字幕短句逐条翻译成简短中文（儿童字幕，一条对一条，不合并不省略）。

    要求模型返回「编号→中文」JSON 对象，用编号一一对应，杜绝数组错位/漏条导致的对不齐。
    成功返回与 chunks 等长的中文列表；失败返回 None（调用方回退到原配对逻辑）。
    """
    if not chunks:
        return None
    body = "\n".join("%d. %s" % (i + 1, c) for i, c in enumerate(chunks))
    prompt = (
        "把下面每条英文短句翻译成简短、口语化的中文儿童字幕。要求：\n"
        "1. 逐条按顺序翻译，一条对一条，不要合并、不要省略、不要新增、不要解释\n"
        "2. 每条中文不超过 25 个汉字，用儿童语气\n"
        "3. 本来就是中文的行保持原样；单词卡类专有名词（如 fireman/fire truck）保留英文原词\n"
        "发你下面这些短句：\n" + body +
        "\n只输出一个 JSON 对象：键是编号（\"1\"、\"2\"…），值是对应的中文翻译。"
        "例如 {\"1\":\"在森林里\",\"2\":\"住着一个\"}。不要输出数组或其他任何内容。"
    )
    for provider in ("agnes", "bigmodel"):
        try:
            text = llm_chat([{"role": "user", "content": prompt}], max_tokens=4000, provider=provider)
            data = extract_json(text) if text else None
            if isinstance(data, dict):
                mapping = {str(k): str(v).strip() for k, v in data.items() if isinstance(v, str)}
                # 缺失的编号：原本就是中文的行用原文兜底；其余留空（只有英文行）
                out = [mapping.get(str(i)) or
                       (chunks[i - 1] if re.search(r"[\u4e00-\u9fff]", chunks[i - 1]) else "")
                       for i in range(1, len(chunks) + 1)]
                if any(out):
                    return out
        except Exception as e:
            print(f"[subtitle translate] {provider} error: {e}")
    return None

def validate_story(data):
    if not isinstance(data, dict):
        return False
    scenes = data.get("scenes")
    if not isinstance(scenes, list) or len(scenes) < 2:
        return False
    for s in scenes:
        if not isinstance(s.get("text"), str) or not isinstance(s.get("prompt_en"), str):
            return False
    words = data.get("words")
    if not isinstance(words, list):
        data["words"] = []
    if not isinstance(data.get("story"), str):
        data["story"] = "\n\n".join(s["text"] for s in scenes)
    if not isinstance(data.get("title"), str):
        data["title"] = "小故事"
    if not isinstance(data.get("character"), str) or not data["character"].strip():
        data["character"] = ""  # 缺省时生成图片时再根据故事推导
    return True

def fallback_story(theme):
    """Build a minimal story when LLM fails."""
    return {
        "title": f"{theme}的小动物故事",
        "words": [],
        "story": f"小朋友们，今天我们来认识{theme}！小动物们都来帮忙啦，真有趣！",
        "character": "The protagonist is a cute little bunny rabbit wearing a small round firefighter helmet and a bright yellow vest.",
        "scenes": [
            {"text": f"一只可爱的小动物在{theme}里玩耍。", "prompt_en": f"A cute cartoon baby bunny rabbit as a little {theme}, children's picture book style, bright colors, simple background, no text"},
            {"text": f"小动物真有意思！", "prompt_en": f"Adorable cartoon small animals having fun, cartoon style, warm lighting, storybook illustration, no text"},
        ]
    }

def story_has_animal(text):
    """文字化校验：故事文本里是否出现小动物主角。"""
    return any(k in text for k in ANIMAL_KEYWORDS)

def ensure_character(proj):
    """确保项目有主角定妆描述（用于所有分镜图片的服饰一致性）。返回描述字符串。

    新项目故事 JSON 自带 character；旧项目缺省时根据故事+第一幕提示词推导一次并缓存。
    """
    c = (proj.get("character") or "").strip()
    if c:
        return c
    scenes = proj.get("scenes") or []
    first = scenes[0].get("prompt_en", "") if scenes else ""
    prompt = CHARACTER_TPL.format(story=proj.get("story", ""), first_prompt=first)
    for provider in ("agnes", "bigmodel"):
        text = llm_chat([{"role": "user", "content": prompt}], provider=provider)
        if text:
            c = text.strip().strip('"').strip()
            if len(c) > 5:
                proj["character"] = c
                save_project(proj)
                return c
    # 兜底：取第一幕提示词的开头部分
    c = first.split(",")[0].strip()
    proj["character"] = c
    save_project(proj)
    return c

def generate_story(theme, core_words=None):
    """生成中文小故事（主角必须是小动物）。core_words 为词表/遗忘曲线选定的核心单词，强制使用。"""
    prompt = build_story_prompt(theme, core_words)

    # Try agnes, then bigmodel
    for provider in ("agnes", "bigmodel"):
        text = llm_chat([{"role": "user", "content": prompt}], provider=provider)
        if text is None:
            continue
        data = extract_json(text)
        if data and validate_story(data):
            combined = data["story"] + "\n" + "\n".join(s["text"] for s in data["scenes"])
            ok = len(data["scenes"]) == 10 and story_has_animal(combined)
            if core_words:
                missing = [w["en"] for w in core_words if w["en"].lower() not in combined.lower()]
                ok = ok and not missing
            if ok:
                if core_words:
                    data["words"] = core_words  # 核心单词以词表为准，不用 LLM 自选
                return data
            # 场景数不是10 / 主角不是小动物 / 没用到指定单词 → 重试一次并强调要求
            hints = ["①故事主角必须是乖巧可爱的小动物", "②故事必须切分为正好10个场景",
                     "③必须包含character字段（主角服饰的英文描述, 不超过25词）"]
            if core_words:
                hints.append(f"④故事里必须用到并教读全部指定单词（不许更换）："
                             + "、".join(f"{w['en']}({w['zh']})" for w in core_words))
            hint = "刚才的JSON不满足要求。请重写：" + "；".join(hints) + "。结尾教读英文单词等其他要求不变，仍输出同样的JSON格式。"
            text2 = llm_chat([{"role": "user", "content": prompt}, {"role": "assistant", "content": text}, {"role": "user", "content": hint}], provider=provider)
            if text2:
                data2 = extract_json(text2)
                if data2 and validate_story(data2):
                    if core_words:
                        data2["words"] = core_words
                    return data2
            if core_words:
                data["words"] = core_words
            return data
        # Retry with stricter instruction
        retry = "刚才输出的格式不是合法JSON。请只输出一个纯JSON对象，不要带markdown标记，不要有其他文字。格式：{\"title\":\"...\",\"words\":[...],\"story\":\"...\",\"character\":\"主角服饰外观英文描述\",\"scenes\":[{\"text\":\"...\",\"prompt_en\":\"...\",\"no_protagonist\":false}]}"
        text2 = llm_chat([{"role": "user", "content": prompt}, {"role": "assistant", "content": text}, {"role": "user", "content": retry}], provider=provider)
        if text2:
            data2 = extract_json(text2)
            if data2 and validate_story(data2):
                if core_words:
                    data2["words"] = core_words
                return data2
        # If first provider failed both tries, try next provider
    fb = fallback_story(theme)
    if core_words:
        fb["words"] = core_words  # 兜底故事也强制使用词表单词
    return fb

def format_story_for_en(story):
    parts = [story.get("story", "")]
    for i, s in enumerate(story.get("scenes", []), 1):
        parts.append(f"[场景{i}] {s.get('text', '')}")
    return "\n\n".join(parts)

def en_word_count(text):
    return len(re.findall(r"[A-Za-z][A-Za-z'\-]*", text))

def parse_en_result(data):
    """解析英语版 JSON，返回 {"story_en": str, "scenes": {n: text_en}} 或 None。"""
    if not isinstance(data, dict):
        return None
    se = data.get("story_en")
    if not isinstance(se, str) or not se.strip():
        return None
    scene_map = {}
    for s in data.get("scenes") or []:
        if not isinstance(s, dict):
            continue
        try:
            n = int(s.get("n"))
        except (TypeError, ValueError):
            continue
        if isinstance(s.get("text_en"), str) and s["text_en"].strip():
            scene_map[n] = s["text_en"]
    return {"story_en": se.strip(), "scenes": scene_map}

def generate_story_en(story):
    """把中文故事改写成约1分半的简单英语版。

    返回 {"story_en": str, "scenes": {n: text_en}} 或 None。
    """
    prompt = ENGLISH_PROMPT_TPL.format(story=format_story_for_en(story))
    for provider in ("agnes", "bigmodel"):
        text = llm_chat([{"role": "user", "content": prompt}], provider=provider)
        if text is None:
            continue
        data = extract_json(text)
        res = parse_en_result(data)
        if res is not None:
            wc = en_word_count(res["story_en"])
            se_stripped = res["story_en"].strip()
            starts_oneday = se_stripped.lower().startswith("one day")
            if 90 <= wc <= 280 and starts_oneday:
                return res
            # 文字化校验不通过（字数不合适 或 没以 One day 开头）→ 重试一次
            issues = []
            if not starts_oneday:
                issues.append("第一句话必须以 One day 开头（如 One day, a little rabbit wanted to be a firefighter.）")
            if not (90 <= wc <= 280):
                issues.append(f"英语故事长度不合适（约{wc}个词）")
            hint = "刚才的输出不满足要求：" + "；".join(issues) + "。请控制在约150-200个单词（朗读约90秒）并以 One day 开头，其他要求不变，仍输出同样的JSON格式。"
            text2 = llm_chat([{"role": "user", "content": prompt}, {"role": "assistant", "content": text}, {"role": "user", "content": hint}], provider=provider)
            if text2:
                data2 = extract_json(text2)
                res2 = parse_en_result(data2)
                if res2 is not None and 90 <= en_word_count(res2["story_en"]) <= 280 and res2["story_en"].strip().lower().startswith("one day"):
                    return res2
            return res
        # Retry with stricter instruction
        retry = "刚才输出的格式不是合法JSON。请只输出一个纯JSON对象：{\"story_en\":\"...\",\"scenes\":[{\"n\":1,\"text_en\":\"...\"}]}"
        text2 = llm_chat([{"role": "user", "content": prompt}, {"role": "assistant", "content": text}, {"role": "user", "content": retry}], provider=provider)
        if text2:
            data2 = extract_json(text2)
            res2 = parse_en_result(data2)
            if res2 is not None:
                return res2
    return None

def rewrite_prompt(prompt, instruction):
    """用 LLM 深入理解修改要求并重新组织英文图片提示词（模型不看图，只改文字）。

    要求模型完整重写（删除/替换/换场景都要落实到提示词本身），而不是把要求拼接上去；
    输出混入中文（说明模型偷懒回显了要求原文）则换下一个 provider 重试。
    """
    prompt_t = PROMPT_REWRITE_TPL.format(prompt=prompt, instruction=instruction)
    for provider in ("agnes", "bigmodel"):
        text = llm_chat([{"role": "user", "content": prompt_t}], provider=provider)
        if not text or not text.strip():
            continue
        out = text.strip().strip('"').strip()
        if re.search(r"[\u4e00-\u9fff]", out):
            continue  # 输出里混着中文要求原文 = 没有真正重组，换模型重试
        return out
    return None


# 主角服饰相关词：出现这些词的提示词在生成前要做"与定妆描述一致性"修正
OUTFIT_WORDS = re.compile(r"(helmet|hat|vest|uniform|suit|jacket|clothes|outfit|gear|apron|scarf|bow)", re.I)


def normalize_outfit_prompt(prompt_en, character):
    """对照主角定妆描述，修正提示词中与设定不一致的服饰/颜色描述（LLM）。

    无冲突则原样返回；LLM 失败也原样返回（不阻塞生成）。
    """
    prompt = (
        "你是儿童绘本提示词审核员。主角的固定形象设定是：「" + character + "」\n"
        "下面是故事某一幕的画面提示词：「" + prompt_en + "」\n\n"
        "检查提示词中关于主角服饰的描述（头盔/帽子/服装/背心/围巾/颜色等），"
        "凡是与主角设定不一致的（颜色不同、款式不同、多了设定里没有的服饰件），"
        "一律改成与设定完全一致；提示词没提到服饰的部分不要添加；与服饰无关的内容一字不改。\n"
        "只输出修正后的英文提示词本身（完全没有冲突就原样输出）。不要中文，不要解释，不要引号。"
    )
    for provider in ("agnes", "bigmodel"):
        text = llm_chat([{"role": "user", "content": prompt}], provider=provider)
        out = (text or "").strip().strip('"').strip()
        if out and not re.search(r"[一-鿿]", out):
            return out
    return prompt_en


GARMENT_WORDS = ("uniform", "vest", "helmet", "hat", "clothes", "jacket", "suit")


def ensure_color_lock(proj):
    """从主角定妆描述提取「服饰件 = 颜色」对照锁（一次性，缓存 proj['color_lock']）。

    生成参考图与主角/双角色场景时以强调语法附加，硬约束服饰颜色，
    防止生成模型受"消防员制服=深色"之类先验影响而随机变色。返回空串表示无。
    """
    cl = proj.get("color_lock")
    if cl:
        return cl
    character = (proj.get("character") or "").strip()
    if not character:
        return ""
    data = _pdf_llm_json(
        "从下面主角形象设定中提取每个服饰件的颜色对照（键用英文服饰词）：\n「" + character + "」\n\n"
        '只输出 JSON：{"pairs": [["uniform", "bright red"], ["helmet", "red"], ["vest", "neon yellow"]]}'
        "（pairs 里每项是 [服饰英文词, 颜色英文短语]，有几种列几种）。不要其他文字。")
    pairs = [p for p in (data.get("pairs") or []) if isinstance(p, list) and len(p) == 2
             and all(isinstance(x, str) and x.strip() for x in p)]
    if not pairs:
        return ""
    cl = "; ".join("%s = %s" % (a.strip(), b.strip()) for a, b in pairs)
    proj["color_lock"] = cl
    return cl
COLOR_WORDS = ("red", "yellow", "blue", "orange", "green", "white", "black", "pink", "purple", "brown", "gray", "grey")


CHARACTER_DETAIL_TPL = """你是儿童绘本角色设计师。把下面的主角形象描述扩充成一份「详细定妆描述」，画师将严格按它生成角色参考图和所有分镜：
「{character}」

要求：
1. 必须包含：物种与毛色、眼睛颜色、每一件服饰（衣服/帽子/背心/围巾/鞋子等）的颜色与样式细节、配饰、以及 1-2 个便于识别的特征。
2. 已有明确颜色的服饰件必须保持原颜色、原款式不变；缺颜色或缺细节的补上鲜艳和谐的儿童绘本配色与细节。
3. 只描述外观，不要动作、不要场景；长度 40-70 个英文单词；只输出这一句英文描述，不要其他内容。"""


def ensure_character_detail(proj):
    """主角定妆描述不够详细（少于 20 词或全无颜色词）时，LLM 扩写成详细版并写回。

    详细描述是参考图与所有分镜一致性的基础（颜色锁也从它提取）。返回（描述, 是否修改过）。
    """
    character = (proj.get("character") or "").strip()
    if not character:
        return character, False
    if len(character.split()) >= 20 and any(c in character.lower() for c in COLOR_WORDS):
        return character, False  # 已足够详细且带颜色
    prompt = CHARACTER_DETAIL_TPL.format(character=character)
    for provider in ("agnes", "bigmodel"):
        text = llm_chat([{"role": "user", "content": prompt}], provider=provider)
        out = (text or "").strip().strip('"').strip()
        if out and not re.search(r"[一-鿿]", out) and len(out.split()) >= 20:
            return out, True
    return character, False


def ensure_character_colors(proj):
    """保证主角定妆描述里每个主要服饰件都有明确颜色。

    参考图严格跟随定妆描述绘制：描述里"uniform/helmet"等缺颜色词时，
    参考图会随机选色（如棕色制服），场景图又跟随参考图 → 全项目颜色随机漂移。
    缺颜色时用 LLM 补全（如 firefighter uniform → bright red firefighter uniform）。
    返回（描述, 是否修改过）。
    """
    character = (proj.get("character") or "").strip()
    if not character:
        return character, False
    low = character.lower()
    need = False
    for g in GARMENT_WORDS:
        p = low.find(g)
        if p >= 0:
            window = low[max(0, p - 40):p]
            if not any(c in window for c in COLOR_WORDS):
                need = True
                break
    if not need:
        return character, False
    prompt = (
        "你是儿童绘本角色设计师。把下面的主角形象描述补全：给每一个服饰件"
        "（制服/头盔/帽子/背心等）明确指定一个鲜艳和谐的儿童绘本配色"
        "（例如消防员制服补成 bright red）；已经有明确颜色的服饰件必须保持原颜色不变，"
        "保持原句结构和内容不变，只增加缺失的颜色词，长度不超过 32 个英文单词：\n「" + character + "」\n"
        "只输出补全后的英文句子，不要其他内容。"
    )
    for provider in ("agnes", "bigmodel"):
        text = llm_chat([{"role": "user", "content": prompt}], provider=provider)
        out = (text or "").strip().strip('"').strip()
        if out and not re.search(r"[一-鿿]", out) and len(out) > 10:
            return out, True
    return character, False


# 常见动物英文词（用于从主角定妆描述里提取"主角物种词"，判断提示词是否写了主角）
_ANIMAL_EN_WORDS = {"squirrel", "rabbit", "bunny", "cat", "kitten", "dog", "puppy", "duck", "bear",
                    "fox", "frog", "mouse", "chicken", "hen", "rooster", "sheep", "goat", "penguin",
                    "turtle", "tortoise", "elephant", "deer", "hedgehog", "monkey", "pig", "bird",
                    "owl", "hamster", "wolf", "panda", "koala", "raccoon", "goose", "swan"}


def prompt_mentions_protagonist(prompt, character=""):
    """判断画面提示词是否写了主角（物种词来自项目主角定妆描述，不再硬编码松鼠/阿布）。

    提示词混入中文也算（需要重写为纯英文）。
    """
    if not prompt:
        return False
    if re.search(r"[\u4e00-\u9fff]", prompt):
        return True
    p = prompt.lower()
    for w in re.findall(r"[a-zA-Z]+", (character or "").lower()):
        if w in _ANIMAL_EN_WORDS and re.search(r"\b%s\b" % re.escape(w), p):
            return True
    return False


def judge_scene_subject(scene, character="", context="", prompt_hint=""):
    """根据该幕的画面句子判定画面主体是谁。

    判定必须结合整个故事的上下文（context = 全部分幕台词）——台词是切分出来的片段，
    单看一句会割裂误判（如"驶向小兔子家"只是目的地，不代表小兔子出现在画面里；
    上一幕主角跳上消防车，下一幕"消防车驶向…"开车的就是主角）。
    返回 dict {"kind": "protagonist"|"other"|"none", "other_en": "其他小动物的英文描述（kind=other 时）"}。
    no_protagonist 标记 → none；旧 with_character 缓存兼容；未判定时用 LLM 解析（失败默认 protagonist）。
    """
    if scene.get("no_protagonist"):
        return {"kind": "none", "other_en": ""}
    cached = scene.get("scene_subject")
    if isinstance(cached, dict) and cached.get("kind") in ("protagonist", "other", "none", "both"):
        return cached
    wc = scene.get("with_character")  # 兼容旧判定缓存
    if isinstance(wc, bool):
        return {"kind": "protagonist" if wc else "none", "other_en": ""}
    text = (scene.get("text") or "").strip()
    text_en = (scene.get("text_en") or "").strip()
    if not text and not text_en:
        return {"kind": "protagonist", "other_en": ""}
    # 规则兜底：中文台词提到其他小动物（且没有主角在动作）→ 其他动物幕
    rule = _other_animal_from_text(text)
    ctx_block = ""
    if context:
        ctx_block = (
            "\n【完整故事的分幕台词（判断时必须结合上下文，不要只看当前幕）】\n"
            + context + "\n"
            "结合上下文的重要提示：\n"
            "- 台词提到某角色的家/名字作为地点、归属或称呼（如「驶向小兔子家」「小兔子家的厨房」），"
            "不代表该角色出现在画面里。\n"
            "- 注意前后幕的动作连续性：上一幕主角做了某动作（如跳上消防车），当前幕延续这个动作时，"
            "做动作的人仍是主角（如「消防车一路驶向…」开车的就是主角）。\n\n"
        )
    hint_block = ""
    if prompt_hint:
        hint_block = ("\n【这一幕当前的画面提示词（判定时结合参考，画面里写明了谁出现谁就会出现）】\n"
                      + prompt_hint[:400] + "\n")
    prompt_t = (
        "你是儿童绘本分镜师。故事主角是一只小动物" + ("（" + character + "）" if character else "") + "。\n"
        + ctx_block + hint_block
        + f"现在要判断的是下面这一幕的画面里主要出现谁：\n中文：【{text}】\n英语：【{text_en}】\n\n"
        "三种可能：\n"
        '1. 主角小动物在画面中（讲的是它的动作/对话/状态，含它驾驶、奔跑等延续性动作）→ "protagonist"\n'
        '2. 画面里是其他小动物（不是主角），主角不出现 → "other"，并用英语给出该动物的简短描述（other_en，如 "a little rabbit"）。'
        '注意：只有当结合上下文确认画面主体确实是该动物、且主角不在画面里时才算 other'
        '（比如「小兔子家的厨房着火了」且前后文表明只有小兔子在场→画面是小兔子站在着火的厨房前）；'
        '其他小动物是这一幕的视觉主体。\n'
        '3. 画面只有环境/物品/声音（如刺耳的警报、熊熊火焰、空房间），没有出现任何小动物 → "none"\n'
        '4. 主角和其他角色同时出现在画面里（如对话、道谢、一起行动、一个在做事另一个在旁边看）→ "both"，'
        '并在 other_en 给出其他动物的英文描述（如 "a little rabbit"）\n'
        '只输出一个 JSON 对象：{"subject": "protagonist" 或 "other" 或 "none" 或 "both", "other_en": "..."}，不要输出其他内容。'
    )
    for provider in ("agnes", "bigmodel"):
        out = llm_chat([{"role": "user", "content": prompt_t}], provider=provider)
        if not out or not out.strip():
            continue
        try:
            d = extract_json(out)
            if isinstance(d, dict) and d.get("subject") in ("protagonist", "other", "none", "both"):
                if d["subject"] == "none" and rule:
                    return rule  # 规则修正：提到其他小动物就不该是纯环境
                other_en = (d.get("other_en") or "").strip()
                if d["subject"] == "both" and not other_en and rule:
                    other_en = rule["other_en"]  # both 但没给其他动物描述时用规则推断
                return {"kind": d["subject"], "other_en": other_en}
        except Exception:
            continue
    return rule or {"kind": "protagonist", "other_en": ""}


_OTHER_ANIMAL_MAP = [
    ("兔子", "a little rabbit"), ("兔", "a little rabbit"), ("rabbit", "a little rabbit"),
    ("猴子", "a little monkey"), ("monkey", "a little monkey"),
    ("小熊", "a little bear cub"), ("熊", "a little bear"), ("bear", "a little bear"),
    ("小鸭", "a little duckling"), ("鸭子", "a little duck"), ("duck", "a little duck"),
    ("刺猬", "a little hedgehog"), ("hedgehog", "a little hedgehog"),
    ("青蛙", "a little frog"), ("frog", "a little frog"),
    ("小老鼠", "a little mouse"), ("老鼠", "a little mouse"), ("mouse", "a little mouse"),
    ("小猫", "a little kitten"), ("猫咪", "a little kitten"), ("cat", "a little cat"),
    ("小狗", "a little puppy"), ("狗狗", "a little puppy"), ("dog", "a little dog"),
    ("小鸡", "a little chick"), ("chicken", "a little chicken"),
    ("小羊", "a little lamb"), ("羊", "a little sheep"), ("sheep", "a little sheep"),
    ("企鹅", "a little penguin"), ("penguin", "a little penguin"),
    ("乌龟", "a little turtle"), ("turtle", "a little turtle"),
    ("大象", "a little elephant"), ("elephant", "a little elephant"),
    ("小鹿", "a little deer"), ("鹿", "a little deer"), ("deer", "a little deer"),
    ("小狐狸", "a little fox"), ("狐狸", "a little fox"), ("fox", "a little fox"),
]


def _other_animal_from_text(text):
    """中文/英文台词里的其他小动物 → {"kind":"other","other_en":...}；没有则 None。"""
    if not text:
        return None
    for kw, en in _OTHER_ANIMAL_MAP:
        if kw in text:
            return {"kind": "other", "other_en": en}
    return None


def rephrase_scene_prompt(prompt_en, kind, other_en, character=""):
    """当前幕画面主体不是主角时，重写图片提示词让主角不出现（画面主体为其他小动物或环境）。"""
    if kind == "other":
        subject_desc = f"画面主体是其他小动物（{other_en or '其他小动物'}），只有它出现"
    else:
        subject_desc = "画面只有环境/物品/声音（如警报、火焰、消防车等），没有任何小动物出现"
    prompt_t = (
        "下面是儿童绘本一幕的英文图片提示词，画面主体需要重新定义：\n"
        f"原提示词：【{prompt_en}】\n"
        f"主角（必须不出现）：{character or '故事主角小动物'}\n"
        f"新的画面要求：{subject_desc}。\n\n"
        "请重写英文图片提示词：保持儿童绘本卡通风格、画面动态有细节；"
        "主角绝对不能出现；如果主体是其他小动物，描述它的动作和表情；"
        "如果主体是环境，细致描述环境与物体（火焰翻腾、警灯闪烁、消防车飞驰等）的动态。\n"
        "提示词必须全部使用英文，不允许出现中文。只输出改写后的提示词，不要输出任何其他内容。"
    )
    for provider in ("agnes", "bigmodel"):
        out = llm_chat([{"role": "user", "content": prompt_t}], provider=provider)
        if out and out.strip():
            out = out.strip().strip('"').strip()
            if re.search(r"[\u4e00-\u9fff]", out):
                continue  # 输出混入中文 → 视为失败，换下一个源
            return out
    return None


def split_scene_completion(old_zh, old_en, first_zh, second_zh, character=""):
    """切分一幕台词时，用 LLM 为两段分别补齐英语台词和各自的图片提示词（画面重新生成，不沿用原画面）。

    返回 dict {first_en, first_prompt_en, second_en, second_prompt_en, second_no}；失败返回 None（调用方兜底）。
    """
    prompt_t = (
        "你是儿童英语启蒙故事的编剧和绘本分镜师。下面是一幕场景的台词，被切分成了前后两段：\n"
        f"原中文：【{old_zh}】\n原英语：【{old_en}】\n"
        f"前半段中文：【{first_zh}】\n后半段中文：【{second_zh}】\n\n"
        f"故事主角的定妆（画面里出现主角时必须完全保持这个形象）：{character or '一只小动物'}\n\n"
        "请为两段各自重新设计画面并输出一个 JSON 对象（不要输出其他内容）：\n"
        '{"first_en": "前半段的英语台词（极简单词、1-2句、与中文对应）",\n'
        ' "first_prompt_en": "前半段的英文图片提示词（全新画面，按前半段台词设计；卡通绘本风，若画面有主角小动物则保持主角形象与服饰一致并含动作，若主要是环境/事物则只描述环境事物动态，绝不要沿用原场景画面）",\n'
        ' "second_en": "后半段的英语台词（同样极简单词）",\n'
        ' "second_prompt_en": "后半段的英文图片提示词（全新画面，按后半段台词设计；同样规则：有主角则带主角且服饰一致，环境则只写环境）",\n'
        ' "second_no": false}\n'
        "提示词必须全部使用英文。只输出 JSON。"
    )
    for provider in ("agnes", "bigmodel"):
        text = llm_chat([{"role": "user", "content": prompt_t}], provider=provider)
        if not text or not text.strip():
            continue
        try:
            d = extract_json(text)
            if isinstance(d, dict) and d.get("second_en") and d.get("second_prompt_en"):
                return {
                    "first_en": (d.get("first_en") or "").strip(),
                    "first_prompt_en": (d.get("first_prompt_en") or "").strip(),
                    "second_en": str(d["second_en"]).strip(),
                    "second_prompt_en": str(d["second_prompt_en"]).strip(),
                    "second_no": bool(d.get("second_no")),
                }
        except Exception:
            continue
    return None


def fallback_prompt_from_text(text_en):
    """LLM 补齐失败时：用该段台词英文直接构建全新画面提示词（不沿用任何原画面）。"""
    t = (text_en or "").strip()
    if not t:
        t = "a story moment"
    return ("A cute cartoon storybook illustration: {}, "
            "bright cheerful colors, dynamic, storybook style").format(t)


VLM_PY = r"C:\VLM\venv\Scripts\python.exe"


def qc_photo(dest, expect):
    """本地 VLM 校验生成图片（主体/单尾/肢体/畸形）。返回 dict 或 None（VLM 故障）。"""
    try:
        import subprocess as _sp
        qc_py = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts", "qc_photo.py")
        r = _sp.run([VLM_PY, qc_py, "--image", dest, "--expect", json.dumps(expect)],
                    capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
        for line in reversed((r.stdout or "").strip().splitlines()):
            line = line.strip()
            if line.startswith("{"):
                return json.loads(line)
    except Exception:
        return None
    return None

SCENE_END_PROMPT_TPL = "{prompt}, the same scene and the same character, but a moment later: the action has just finished and reached its final state, character in a dynamic finishing pose, consistent outfit and colors"

# 主角形象参考图模板（1:1 全身立绘，独立于 16:9 场景风格；不含 IMAGE_STYLE 的宽幅构图描述）
CHARACTER_SHEET_TPL = ("Full body standalone character design of the main character: {character}, "
                       "standing upright, front view, centered, plain light solid-color background, "
                       "whole body clearly visible from head to feet, single character only, no other "
                       "characters, no props, no text, mouth completely CLOSED with a gentle closed-mouth smile "
                       "(no open mouth, no teeth showing), cute cartoon storybook "
                       "style, bright soft colors, cute rounded character design")

# 角色标识规范化：去常见修饰词、别名归一到基础动物名
OTHER_KEY_MODS = ("a ", "an ", "the ", "little ", "cute ", "small ", "big ", "brave ", "kind ",
                  "young ", "old ", "angry ", "happy ", "lovely ", "sweet ", "tiny ", "naughty ")
OTHER_KEY_ALIASES = {"bunny": "rabbit", "bunny rabbit": "rabbit", "kitty": "cat", "kitten": "cat",
                     "puppy": "dog", "pup": "dog", "doggy": "dog", "duckling": "duck", "chick": "chicken",
                     "piggy": "pig", "froggy": "frog", "birdie": "bird", "mr fox": "fox", "mr rabbit": "rabbit"}
ANIMAL_ZH = {"rabbit": "小兔子", "cat": "小猫咪", "kitten": "小猫咪", "dog": "小狗", "puppy": "小狗",
             "duck": "小鸭子", "bear": "小熊", "fox": "小狐狸", "frog": "小青蛙", "mouse": "小老鼠",
             "chicken": "小鸡", "sheep": "小羊", "goat": "小山羊", "penguin": "小企鹅", "turtle": "小乌龟",
             "elephant": "小象", "deer": "小鹿", "hedgehog": "小刺猬", "monkey": "小猴子", "pig": "小猪",
             "bird": "小鸟", "squirrel": "小松鼠", "hamster": "小仓鼠", "owl": "小猫头鹰", "wolf": "小灰狼"}


def character_key(kind, other_en=""):
    """角色参考图标识：主角固定 'protagonist'；其他角色取规范化动物名（小写、去修饰、别名归并）。"""
    if kind == "protagonist":
        return "protagonist"
    en = " ".join((other_en or "").strip().lower().split())
    changed = True
    while changed:
        changed = False
        for m in OTHER_KEY_MODS:
            if en.startswith(m):
                en = en[len(m):]
                changed = True
    en = OTHER_KEY_ALIASES.get(en, en)
    return en or "other"


def animal_zh(key):
    """角色中文显示名（用于角色卡标题），未知的兜底「小动物」。"""
    return ANIMAL_ZH.get(key, "小动物")


def other_sheet_prompt(animal_en):
    """非主角角色的形象参考图提示词（1:1 全身立绘，与主角模板同构，嘴巴同样闭合微笑）。"""
    cleaned = character_key("other", animal_en)
    if cleaned in ("other", ""):
        cleaned = "little animal"
    return (f"Full body standalone character design of a cute cartoon {cleaned}, "
            "standing upright, front view, centered, plain light solid-color background, "
            "whole body clearly visible from head to feet, single character only, no other "
            "characters, no people, no children, no props, no text, mouth completely CLOSED "
            "with a gentle closed-mouth smile (no open mouth, no teeth showing), cute cartoon "
            "storybook style, bright soft colors, cute rounded character design")


def migrate_character_ref(proj):
    """旧版单张 proj['character_ref']（主角）迁移为新版 proj['character_refs']['protagonist']。

    返回是否发生过迁移（调用方据此持久化）。
    """
    refs = proj.get("character_refs")
    if not isinstance(refs, dict):
        refs = {}
        proj["character_refs"] = refs
    had_old = "character_ref" in proj
    if had_old:
        old = proj["character_ref"]
        if isinstance(old, dict) and (old.get("img_url") or old.get("file")) and "protagonist" not in refs:
            refs["protagonist"] = old
        proj.pop("character_ref", None)
    return had_old


def character_list(proj):
    """项目角色清单（GET 详情时注入响应，不落盘）：主角 + 其他动物。

    来源有两路（取并集）：① 已生成参考图的角色（proj['character_refs']，持久化，
    不依赖瞬时判定缓存——缓存被清/未判定时角色卡也不会丢）；② 场景判定缓存里
    解析出的其他动物（还没生成参考图的也会列出，供点击生成）。
    """
    refs = proj.get("character_refs") or {}
    out = []
    desc = (proj.get("character") or "").strip()
    out.append({"key": "protagonist", "kind": "protagonist",
                "en": desc or "main character", "zh": "主角",
                "has_ref": bool(refs.get("protagonist") and
                                (refs["protagonist"].get("img_url") or refs["protagonist"].get("file")))})
    seen = set()
    # ① 持久化的参考图记录（兔子等已建卡角色永远在列表里）
    for k, rec in refs.items():
        if k == "protagonist" or not isinstance(rec, dict):
            continue
        seen.add(k)
        out.append({"key": k, "kind": "other", "en": rec.get("en") or k, "zh": animal_zh(k),
                    "has_ref": bool(rec.get("img_url") or rec.get("file"))})
    # ② 场景解析出的其他动物（尚未建参考图卡的）
    for s in proj.get("scenes") or []:
        subj = s.get("scene_subject") or {}
        if subj.get("kind") == "other" and subj.get("other_en"):
            k = character_key("other", subj["other_en"])
            if k in seen:
                continue
            seen.add(k)
            out.append({"key": k, "kind": "other", "en": subj["other_en"], "zh": animal_zh(k),
                        "has_ref": bool(refs.get(k) and
                                        (refs[k].get("img_url") or refs[k].get("file")))})
    return out

def pick_photo_urls(scene, photo_idxs):
    """按照片索引取 img_url 列表（视频生成用：1 张单图 / 2 张首尾帧）。"""
    photos = scene_photos(scene)
    urls = []
    for i in photo_idxs:
        if 0 <= i < len(photos) and photos[i].get("img_url"):
            urls.append(photos[i]["img_url"])
    return urls


def parse_photo_idxs(raw):
    """把请求里的 photo_idxs 解析为 int 列表；非法返回 None。"""
    if raw is None:
        return None
    try:
        if isinstance(raw, (list, tuple)):
            return [int(x) for x in raw]
        return [int(raw)]
    except (TypeError, ValueError):
        return None


def scene_photos(scene):
    """场景照片列表 [{file,img_url,prompt_en,updated_at}]。

    每幕默认 1 张（首张与 img_url/file 同步），可手动添加更多张。
    旧数据（无 photos 字段）惰性补：第一张图 + 已有的结束帧。
    """
    ph = scene.get("photos")
    if isinstance(ph, list) and ph:
        return ph
    out = []
    if scene.get("img_url"):
        out.append({"file": scene.get("file"), "img_url": scene.get("img_url"),
                    "prompt_en": scene.get("prompt_en"), "updated_at": scene.get("updated_at")})
    if scene.get("end_img_url"):
        out.append({"file": scene.get("end_file"), "img_url": scene.get("end_img_url"),
                    "prompt_en": scene.get("end_prompt_en"), "updated_at": scene.get("end_updated_at")})
    return out

# ---- Image generation ----
def generate_image(prompt_en, size="2K", ratio="16:9", attempts=2, reference=None, anatomy_fix=True):
    """Call Agnes image API. Returns (url, error).

    reference: 参考图 URL 或 URL 列表（图生图 reference 模式，用于角色一致性引用）。
    anatomy_fix: 是否追加默认解剖约束（动物场景用）；人物/禽类词闪卡由调用方传定制约束并关掉默认值。
    """
    conf = AGNES_KEYS["image"]
    # 统一追加解剖正确性约束（多尾巴/畸形等缺陷）
    if anatomy_fix:
        prompt_en = (prompt_en or "").strip() + IMAGE_ANATOMY_FIX
    else:
        prompt_en = (prompt_en or "").strip()
    extra = {"response_format": "url"}
    if reference:
        extra["image"] = reference if isinstance(reference, (list, tuple)) else [reference]
        extra["mode"] = "reference"
        print(f"[image] reference mode: {len(extra['image'])} 张参考图")
    body = json.dumps({
        "model": conf["model"],
        "prompt": prompt_en,
        "size": size,
        "ratio": ratio,
        "extra_body": extra,
    }).encode("utf-8")
    req = Request(conf["url"], data=body, headers={
        "Authorization": "Bearer " + conf["key"],
        "Content-Type": "application/json"})
    for i in range(attempts):
        try:
            with urlopen(req, timeout=120) as r:
                d = json.loads(r.read().decode("utf-8"))
            url = d.get("data", [{}])[0].get("url")
            if url:
                return url, None
            return None, "no URL in response"
        except Exception as e:
            print(f"[image] attempt {i+1} failed: {e}")
            if i + 1 < attempts:
                time.sleep(5)
    return None, str(e)

def make_thumbnail(src, dst, max_w=640, quality=82):
    """用 PIL 生成 JPEG 缩略图（宽边不超过 max_w）。失败返回 False，调用方回退原图。"""
    try:
        from PIL import Image
        im = Image.open(src)
        im.load()
        w, h = im.size
        if w > max_w:
            nh = max(1, round(h * max_w / w))
            im = im.resize((max_w, nh), Image.LANCZOS)
        tmp = dst + ".tmp"
        im.convert("RGB").save(tmp, "JPEG", quality=quality, optimize=True)
        os.replace(tmp, dst)
        return True
    except Exception:
        try:
            if os.path.exists(dst):
                os.remove(dst)
        except OSError:
            pass
        return False


def download_image(url, dest):
    """Download image from URL to local file. Returns True/False."""
    try:
        with urlopen(url, timeout=120) as r:
            data = r.read()
        with open(dest, "wb") as f:
            f.write(data)
        return True
    except Exception as e:
        print(f"[download] failed: {e}")
        return False

# ---- 单词卡片合成（上插画 / 下单词+词性+音标+中文，一整张卡片图）----
# 文字由本地 PIL 排版渲染（AI 直接生成中文/音标文字必然乱码），插画仍由 AI 生成
# ---- 故事 PDF（A4：标题 + 英文段落重点词高亮 + 重点词卡 + 重点插图）----
PDF_FONT_PATHS = {
    "zh": r"C:\Windows\Fonts\msyh.ttc",
    "zhb": r"C:\Windows\Fonts\msyhbd.ttc",
    "en": r"C:\Windows\Fonts\segoeui.ttf",
    "enb": r"C:\Windows\Fonts\segoeuib.ttf",
}


def _pdf_font(kind, size):
    from PIL import ImageFont
    try:
        return ImageFont.truetype(PDF_FONT_PATHS[kind], size)
    except Exception:
        return ImageFont.load_default()


def _pdf_llm_json(prompt):
    """绘本 PDF 用的 LLM JSON 辅助（agnes → bigmodel），失败返回 {}。"""
    for provider in ("agnes", "bigmodel"):
        text = llm_chat([{"role": "user", "content": prompt}], provider=provider)
        if not text:
            continue
        try:
            data = extract_json(text)
            if isinstance(data, dict):
                return data
        except Exception:
            continue
    return {}


def generate_story_pdf(proj):
    """生成 A4 绘本 PDF：
    封面 → 每页上下两幕（图+英文，页底标注本页重点词/句式/中文辅助阅读）
    → 故事回顾（5W + 3 个小问题）→ 词汇表（本书核心词 + 故事中较难词与词组）。

    重点词全文只在第一次出现时橙色高亮；音标用 Segoe UI。
    返回文件名，失败返回 None。
    """
    try:
        from PIL import Image, ImageDraw
        img_dir = project_images_dir(proj["id"])
        if not img_dir:
            return None
        W, H = 1654, 2339          # A4 @200dpi
        M = 110
        ORANGE = "#ff6b35"
        INK = "#3a2e28"
        GRAY = "#8a6d50"
        LINE = "#f0e0cc"
        CREAM = "#fff4e8"

        f_title = _pdf_font("zhb", 96)
        f_sub = _pdf_font("zh", 38)
        f_en = _pdf_font("en", 34)
        f_enb = _pdf_font("enb", 34)
        f_head = _pdf_font("zhb", 48)
        f_chip_en = _pdf_font("enb", 32)
        f_chip_zh = _pdf_font("zh", 30)
        f_small = _pdf_font("zh", 28)
        f_ipa = _pdf_font("en", 34)
        f_wl_en = _pdf_font("enb", 36)
        f_wl_zh = _pdf_font("zh", 34)
        f_foot = _pdf_font("zh", 26)

        scenes = [s for s in proj.get("scenes") or [] if (s.get("text_en") or "").strip()]
        all_scenes = proj.get("scenes") or []
        keymap = {}
        for w in proj.get("words") or []:
            en = str(w.get("en") or "").strip()
            if en:
                keymap[en.lower()] = w
        title = str(proj.get("title") or proj.get("theme") or "English Story").strip()
        story_all = " ".join(re.sub(r"\([^)]*\)", "", s["text_en"]).strip() for s in scenes)

        # —— LLM 辅助内容：5W 回顾 + 3 个小问题 + 扩展词汇表（失败优雅降级）——
        character = (proj.get("character") or "").strip()
        rev = _pdf_llm_json(
            "你是幼儿英语启蒙编辑。下面是绘本故事的分幕英文台词"
            + ("（主角：" + character + "）" if character else "") + "：\n" + story_all[:3000] +
            "\n\n用极简单的幼儿英语总结故事五要素，每项给英文和中文：\n"
            '只输出 JSON：{"who": {"en": "...", "zh": "..."}, "what": {...}, "when": {...}, '
            '"where": {...}, "why": {...}}（why 是结果或学到的道理）。不要其他文字。')
        qa = _pdf_llm_json(
            "你是幼儿英语启蒙编辑。根据下面绘本故事出 3 个简单理解小问题（孩子能听懂的程度），"
            "每个问题给英文、中文翻译、简短英文参考答案：\n" + story_all[:3000] +
            '\n\n只输出 JSON：{"questions": [{"q": "...", "qzh": "...", "a": "...", "azh": "..."}]}，正好 3 个。不要其他文字。')
        wl = _pdf_llm_json(
            "你是幼儿英语启蒙编辑。从下面绘本故事整理一份词汇表：必须包含核心词 " +
            "、".join(w.get("en", "") for w in (proj.get("words") or [])) +
            "，再挑出故事里出现的其他适合幼儿进阶的单词和词组（短语要收录，稍微难一点的也要列），共 10-16 个。"
            "每个给：词性（中文，如 名词/动词/短语）、IPA 音标、中文意思、BL 难度（100-1000 整百数）。\n故事：\n" + story_all[:3000] +
            '\n\n只输出 JSON：{"words": [{"en": "...", "pos": "名词", "ipa": "/.../", "zh": "...", "bl": 300}]}。不要其他文字。')

        # 合并词汇表：确保核心词在内（LLM 漏了就补上，词性/音标用项目已有数据）
        wl_words, seen_en = [], set()
        for it in (wl.get("words") or []):
            if not isinstance(it, dict):
                continue
            en = str(it.get("en") or "").strip()
            if not en or en.lower() in seen_en:
                continue
            seen_en.add(en.lower())
            try:
                bl = int(float(str(it.get("bl") or 0)))
            except (TypeError, ValueError):
                bl = 0
            wl_words.append({"en": en, "pos": str(it.get("pos") or ""), "ipa": str(it.get("ipa") or ""),
                             "zh": str(it.get("zh") or ""), "bl": bl})
        for en_l, w in keymap.items():
            if en_l in seen_en:
                continue
            seen_en.add(en_l)
            wl_words.append({"en": w.get("en", ""), "pos": w.get("pos") or "", "ipa": w.get("ipa") or "",
                             "zh": w.get("zh") or "", "bl": w.get("bl") or 0})

        # —— 排版基建 ——
        seen_keys = set()
        new_keys = set()   # 本场景首次高亮的重点词（draw_scene_block 返回）
        PUNCT = ".,!?;:'\"()"
        d0 = ImageDraw.Draw(Image.new("RGB", (8, 8)))

        def para_segments(text):
            text = re.sub(r"\([^)]*\)", "", text).strip()
            toks = text.split(" ")
            out, i = [], 0
            while i < len(toks):
                hit = None
                for k in (3, 2, 1):
                    if i + k <= len(toks):
                        cand = " ".join(toks[i:i + k])
                        core = cand.strip(PUNCT).lower()
                        if core in keymap:
                            hit = (cand, core)
                            i += k
                            break
                if hit:
                    full, core = hit
                    low = full.lower()
                    pos = low.find(core)
                    lead, trail = full[:pos], full[pos + len(core):]
                    first = core not in seen_keys
                    if first:
                        seen_keys.add(core)
                        new_keys.add(core)
                    if lead:
                        out.append((lead, False))
                    out.append((core, first))
                    if trail:
                        out.append((trail, False))
                else:
                    out.append((toks[i], False))
                    i += 1
            return out

        def wrap_plain(text, font, max_w):
            toks = text.split(" ")
            lines, line, x = [], [], 0.0
            sp = d0.textlength(" ", font=font)
            for t in toks:
                w = d0.textlength(t, font=font)
                add = w if not line else w + sp
                if line and x + add > max_w:
                    lines.append(" ".join(line))
                    line, x = [t], w
                else:
                    line.append(t)
                    x += add
            if line:
                lines.append(" ".join(line))
            return lines

        pages = []
        cur = [None, None, 0]

        def new_page():
            page_no = len(pages) + 1
            img = Image.new("RGB", (W, H), "#fffdf9")
            d = ImageDraw.Draw(img)
            d.rectangle((0, 0, W, 16), fill=ORANGE)
            d.text((W // 2, H - 56), "英语故事动画工坊 · %s · 第 %d 页" % (title, page_no),
                   font=f_foot, fill=GRAY, anchor="mm")
            cur[0], cur[1], cur[2] = img, d, M
            pages.append(img)

        def ensure(h):
            if cur[0] is None or cur[2] + h > H - 100:
                new_page()

        # —— 封面 ——
        new_page()
        d = cur[1]
        cur[2] = M + 60
        d.text((W // 2, cur[2]), title, font=f_title, fill=INK, anchor="mm")
        cur[2] += 100
        d.text((W // 2, cur[2]), "英语启蒙绘本 · 主题：%s" % (proj.get("theme") or ""),
               font=f_sub, fill=GRAY, anchor="mm")
        cur[2] += 36
        d.rectangle((W // 2 - 90, cur[2], W // 2 + 90, cur[2] + 8), fill=ORANGE)
        cur[2] += 50
        feat_file = None
        for s in all_scenes:
            ph = (s.get("photos") or [{}])[0].get("file")
            if ph and (s.get("scene_subject") or {}).get("kind") == "protagonist":
                feat_file = ph
                break
        if not feat_file:
            for s in all_scenes:
                ph = (s.get("photos") or [{}])[0].get("file")
                if ph:
                    feat_file = ph
                    break
        if feat_file:
            fp = os.path.join(img_dir, feat_file)
            if os.path.isfile(fp):
                CW = W - 2 * M - 160
                CH = int(CW * 9 / 16)
                try:
                    im = Image.open(fp).convert("RGB").resize((CW, CH), Image.LANCZOS)
                    x = (W - CW) // 2
                    yy = cur[2] + 20
                    cur[0].paste(im, (x, yy))
                    dd = cur[1]
                    dd.rectangle((x, yy, x + CW, yy + CH), outline=LINE, width=3)
                    core_names = " · ".join(w.get("en", "") for w in (proj.get("words") or []))
                    dd.text((W // 2, yy + CH + 56), "核心词：%s" % core_names,
                            font=f_sub, fill=GRAY, anchor="mm")
                except Exception:
                    pass

        # —— 场景页：每页上下两幕 + 页底重点/句式/辅助阅读 ——
        IMG_W = 1150
        IMG_H = int(IMG_W * 9 / 16)
        page_pairs = [scenes[i:i + 2] for i in range(0, len(scenes), 2)]

        def draw_scene_block(s):
            new_keys.clear()
            text = re.sub(r"\([^)]*\)", "", s["text_en"]).strip()
            ph = (s.get("photos") or [{}])[0].get("file")
            fp = os.path.join(img_dir, ph) if ph else None
            segs = para_segments(text)
            need = 40 + (IMG_H + 14 if fp and os.path.isfile(fp) else 0)
            need += max(1, len(wrap_plain(text, f_en, W - 2 * M - 40))) * 48 + 30
            ensure(need)
            dd = cur[1]
            if fp and os.path.isfile(fp):
                try:
                    im = Image.open(fp).convert("RGB").resize((IMG_W, IMG_H), Image.LANCZOS)
                    x = (W - IMG_W) // 2
                    yy = cur[2]
                    cur[0].paste(im, (x, yy))
                    dd.rectangle((x, yy, x + IMG_W, yy + IMG_H), outline=LINE, width=2)
                    cur[2] += IMG_H + 14
                except Exception:
                    pass
            # 英文台词（重点词首次出现高亮）
            sp = d0.textlength(" ", font=f_en)
            x = float(M + 20)
            first_line = True
            for tok, is_key in segs:
                fnt = f_enb if is_key else f_en
                w = d0.textlength(tok, font=fnt)
                add = w if first_line else w + sp
                if not first_line and x + add > W - M - 20:
                    cur[2] += 48
                    x = float(M + 20)
                    first_line = True
                    add = w
                dd.text((x, cur[2]), tok, font=fnt, fill=ORANGE if is_key else INK)
                if is_key:
                    bb = dd.textbbox((x, cur[2]), tok, font=fnt)
                    dd.rectangle((x, bb[3] + 4, x + w, bb[3] + 8), fill=ORANGE)
                x += add
                first_line = False
            cur[2] += 52
            return set(new_keys)

        def draw_page_strip(page_scenes, page_words):
            """页底：本页新出现重点词 + 句式 + 中文辅助阅读。"""
            ensure(170)
            dd = cur[1]
            x0, x1 = M, W - M
            dd.rounded_rectangle((x0, cur[2], x1, cur[2] + 168), radius=18,
                                 fill=CREAM, outline="#f0dcbc", width=2)
            y = cur[2] + 18
            dd.text((x0 + 24, y), "★ 本页重点", font=f_chip_zh, fill=ORANGE)
            xx = x0 + 24 + d0.textlength("★ 本页重点", font=f_chip_zh) + 20
            if page_words:
                for w in page_words:
                    if xx > x1 - 120:
                        break
                    dd.text((xx, y), w.get("en", ""), font=f_chip_en, fill=ORANGE)
                    xx += d0.textlength(w.get("en", ""), font=f_chip_en) + 6
                    dd.text((xx, y + 3), w.get("zh", ""), font=f_chip_zh, fill=INK)
                    xx += d0.textlength(w.get("zh", ""), font=f_chip_zh) + 18
            else:
                dd.text((xx, y), "—", font=f_chip_zh, fill=GRAY)
            y += 46
            sent, sent_zh = "", ""
            for s in page_scenes:
                t = re.sub(r"\([^)]*\)", "", s.get("text_en") or "").strip()
                z = (s.get("text") or "").strip()
                if len(t) > len(sent):
                    sent, sent_zh = t, z
            if sent:
                dd.text((x0 + 24, y), "句式", font=f_chip_zh, fill=ORANGE)
                for ln in wrap_plain(sent, f_chip_en, x1 - x0 - 130)[:2]:
                    dd.text((x0 + 90, y), ln, font=f_chip_en, fill=INK)
                    y += 38
                if sent_zh:
                    dd.text((x0 + 90, y), "辅助阅读：" + sent_zh, font=f_small, fill=GRAY)
                    y += 34
            cur[2] += 178

        for pair in page_pairs:
            new_page()
            page_words = []
            for s in pair:
                page_words += [keymap[k] for k in draw_scene_block(s) if k in keymap]
                cur[2] += 8
            draw_page_strip(pair, page_words)

        # —— 故事回顾：5W + 3 个小问题 ——
        new_page()
        cur[1].text((M, cur[2]), "故事回顾 Story Review", font=f_head, fill=ORANGE)
        cur[2] += 90
        labels = (("who", "Who 谁"), ("what", "What 什么"), ("when", "When 何时"),
                  ("where", "Where 何地"), ("why", "Why 结果"))
        for key, label in labels:
            item = rev.get(key) or {}
            en = str(item.get("en") or "").strip()
            zh = str(item.get("zh") or "").strip()
            if not en and not zh:
                continue
            ensure(120)
            d = cur[1]
            d.rounded_rectangle((M, cur[2], M + 150, cur[2] + 52), radius=14, fill=CREAM, outline="#f0dcbc", width=2)
            d.text((M + 75, cur[2] + 26), label, font=f_chip_zh, fill=ORANGE, anchor="mm")
            yy = cur[2] + 4
            if en:
                d.text((M + 180, yy), en, font=f_wl_en, fill=INK)
                yy += 48
            if zh:
                d.text((M + 180, yy), zh, font=f_wl_zh, fill=GRAY)
                yy += 44
            cur[2] = max(cur[2] + 64, yy + 8)
        cur[2] += 36
        ensure(130)
        cur[1].text((M, cur[2]), "想一想 Think & Answer", font=f_head, fill=ORANGE)
        cur[2] += 90
        for i, q in enumerate((qa.get("questions") or [])[:3]):
            if not isinstance(q, dict):
                continue
            ensure(160)
            d = cur[1]
            d.text((M, cur[2]), "Q%d %s" % (i + 1, q.get("q") or ""), font=f_wl_en, fill=INK)
            cur[2] += 46
            if q.get("qzh"):
                d.text((M + 40, cur[2]), q.get("qzh"), font=f_wl_zh, fill=GRAY)
                cur[2] += 42
            if q.get("a"):
                d.text((M + 40, cur[2]), "参考答案：%s %s" % (q.get("a"), q.get("azh") or ""),
                       font=f_small, fill=GRAY)
                cur[2] += 40
            cur[2] += 16

        # —— 词汇表 ——
        new_page()
        cur[1].text((M, cur[2]), "词汇表 Word List", font=f_head, fill=ORANGE)
        cur[2] += 26
        cur[1].text((M, cur[2]), "本书核心词 + 故事里的进阶单词与词组", font=f_small, fill=GRAY)
        cur[2] += 66
        for w in wl_words:
            ensure(66)
            d = cur[1]
            x = M
            d.text((x, cur[2]), w["en"], font=f_wl_en, fill=ORANGE)
            x += d0.textlength(w["en"], font=f_wl_en) + 18
            for seg, fnt, col in (
                    (w["pos"] + " ", f_wl_zh, INK),
                    (w["ipa"] + " ", f_ipa, GRAY),
                    (w["zh"] + " ", f_wl_zh, INK),
                    (("BL%d" % w["bl"]) if w["bl"] else "", f_ipa, GRAY)):
                if seg.strip():
                    d.text((x, cur[2] + 3), seg, font=fnt, fill=col)
                    x += d0.textlength(seg, font=fnt) + 16
            cur[2] += 58

        if not pages:
            return None
        fname = "story_%d.pdf" % int(time.time())
        dst = os.path.join(img_dir, fname)
        pages[0].save(dst, "PDF", save_all=True, append_images=pages[1:], resolution=200.0)
        return fname
    except Exception as e:
        print(f"[story_pdf] 生成失败: {e}")
        import traceback
        traceback.print_exc()
        return None

CARD_FONTS = {
    "word": [r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\msyhbd.ttc"],
    "meta": [r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arial.ttf"],
    "zh": [r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\segoeuib.ttf"],
    "zhb": [r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc"],  # 徽章用：中英混排不缺字
}


def _load_font(paths, size):
    from PIL import ImageFont
    for p in paths:
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            continue
    return ImageFont.load_default()


# 词性 → 卡片背景色（不同词性不同颜色，柔和粉彩系）
POS_CARD_COLORS = {
    "名词": "#e3f2fd",   # 浅蓝
    "动词": "#e8f5e9",   # 浅绿
    "形容词": "#fce4ec",  # 浅粉
    "副词": "#f3e5f5",   # 浅紫
    "介词": "#fff8e1",   # 浅黄
    "连词": "#fff8e1",
    "代词": "#fff8e1",
    "数词": "#fff8e1",
    "感叹词": "#fff8e1",
    "短语": "#efefef",   # 浅灰
    # 英文缩写（兼容存量数据）
    "n": "#e3f2fd", "v": "#e8f5e9", "adj": "#fce4ec", "adv": "#f3e5f5",
    "prep": "#fff8e1", "conj": "#fff8e1", "pron": "#fff8e1", "num": "#fff8e1",
    "int": "#fff8e1", "phrase": "#efefef",
}


def pos_card_color(pos):
    """按词性取卡片背景色（中英文词性都支持），未知词性回退暖米色。"""
    p = str(pos or "").strip().rstrip(".").strip().lower()
    return POS_CARD_COLORS.get(p, "#fdf3e7")


def compose_word_card(illus_path, dest, en, zh, pos="", ipa="", bl=0):
    """把插画与单词信息合成一整张卡片图。

    布局：上半 AI 插画；左上角「词性 · BL难度」徽章；下半信息带按词性着色，
    依次是大号单词、音标、中文。文字由本地排版渲染（AI 直接生成中文/音标必然乱码）。
    成功返回 True，失败返回 False（调用方回退用原图）。
    """
    try:
        from PIL import Image, ImageDraw
        im = Image.open(illus_path)
        im.load()
        W = 1600
        side = min(im.size)
        left = (im.size[0] - side) // 2
        top = (im.size[1] - side) // 2
        im = im.crop((left, top, left + side, top + side)).resize((W, W), Image.LANCZOS).convert("RGB")
        BAND = 640
        band_color = pos_card_color(pos)
        card = Image.new("RGB", (W, W + BAND), band_color)
        card.paste(im, (0, 0))
        draw = ImageDraw.Draw(card)
        cx = W // 2

        # 左上角徽章：词性 · BL难度（盖在插画左上，颜色与信息带呼应）
        try:
            bl_num = int(float(str(bl or 0).strip()))
        except (TypeError, ValueError):
            bl_num = 0
        badge_bits = [p for p in (str(pos or "").strip(), ("BL%d" % bl_num) if bl_num > 0 else "") if p]
        if badge_bits:
            btxt = " · ".join(badge_bits)
            f_badge = _load_font(CARD_FONTS["zhb"], 72)  # 雅黑粗体：中文词性+英文 BL 混排不缺字
            bb = draw.textbbox((0, 0), btxt, font=f_badge)
            bw, bh = bb[2] - bb[0] + 64, bb[3] - bb[1] + 48
            box = (32, 32, 32 + bw, 32 + bh)
            try:
                draw.rounded_rectangle(box, radius=28, fill=band_color, outline="#d8c2a6", width=4)
            except Exception:
                draw.rectangle(box, fill=band_color, outline="#d8c2a6", width=4)
            draw.text((32 + 32 - bb[0], 32 + 24 - bb[1]), btxt, font=f_badge, fill="#4a3b2c")

        def fit(font_paths, text, start, max_w, minimum=40):
            size = start
            while size > minimum:
                f = _load_font(font_paths, size)
                if draw.textbbox((0, 0), text, font=f)[2] <= max_w:
                    return f
                size -= 6
            return _load_font(font_paths, minimum)

        y = W + 168
        draw.text((cx, y), en, font=fit(CARD_FONTS["word"], en, 156, W - 140),
                  fill="#ff6b35", anchor="mm")
        y += 152
        meta = str(ipa or "").strip()
        if meta:
            draw.text((cx, y), meta, font=fit(CARD_FONTS["meta"], meta, 76, W - 200, 48),
                      fill="#8a6d50", anchor="mm")
            y += 118
        if zh:
            draw.text((cx, y + 12), zh, font=fit(CARD_FONTS["zh"], zh, 108, W - 160),
                      fill="#4a3b2c", anchor="mm")
        tmp = dest + ".tmp"
        card.save(tmp, "JPEG", quality=88, optimize=True)
        os.replace(tmp, dest)
        return True
    except Exception as e:
        print(f"[word_card] 合成失败: {e}")
        return False


# ---- Video ----
def create_video_task(prompt, image_urls, seconds=7):
    """Create video task (agnes-video-2.5, 2K 档位). Returns (task_id, error).

    2.5 参数体系：mode（reference 单图 / keyframe 首尾帧）+ size 档位 + aspect_ratio + seconds。
    队列满(503)/速率限制(429)/瞬时故障时自动重试。
    """
    conf = AGNES_KEYS["video"]
    payload = {
        "model": conf["model"],
        "prompt": prompt,
        "size": "720P",  # 2.5-flash 固定 720P 档
        "aspect_ratio": "16:9",
        "seconds": str(max(4, min(12, int(seconds)))),
    }
    if image_urls:
        if len(image_urls) == 1:
            payload["mode"] = "reference"
            payload["images"] = image_urls
        elif len(image_urls) == 2:
            payload["mode"] = "keyframe"
            payload["first_frame"] = image_urls[0]
            payload["last_frame"] = image_urls[1]
        else:
            return None, "最多只能选 2 张图片生成视频（2.5 keyframe 模式仅支持首尾帧）"
    body = json.dumps(payload).encode("utf-8")

    last_err = ""
    for attempt in range(6):
        _wait_video_rate()  # 全局限速：每次真实提交至少间隔 32 秒（含重试）
        req = Request(conf["create_url"], data=body, headers={
            "Authorization": "Bearer " + conf["key"],
            "Content-Type": "application/json"})
        try:
            with urlopen(req, timeout=120) as r:
                d = json.loads(r.read().decode("utf-8"))
            vid = d.get("id") or d.get("task_id") or d.get("video_id")
            if vid:
                return vid, None
            return None, "no video_id in response"
        except Exception as e:
            code = getattr(e, "code", None)
            detail = ""
            try:
                detail = e.read().decode("utf-8")[:300]
            except Exception:
                pass
            last_err = f"{e} {detail}".strip()
            print(f"[video] attempt {attempt+1} failed: {last_err}")
            low = last_err.lower()
            if "quota" in low or "insufficient" in low or "balance" in low:
                break  # 余额/配额不足：重复重试无意义，直接返回错误
            if code == 503:      # 队列满
                time.sleep(20)
            elif code == 429:    # 速率限制（每分钟2次）
                time.sleep(35)
            elif attempt < 5:
                time.sleep(10)
            else:
                break
    return None, last_err or str(e)

def poll_video(task_id, timeout=15):
    """Poll video status via legacy endpoint (returns metadata.url when done)."""
    conf = AGNES_KEYS["video"]
    url = f"https://apihub.agnes-ai.com/v1/videos/{task_id}"
    req = Request(url, headers={"Authorization": "Bearer " + conf["key"]})
    try:
        with urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
        meta = d.get("metadata") or {}
        vurl = meta.get("url") or d.get("url") or d.get("video_url") or d.get("remixed_from_video_id")
        return {
            "status": d.get("status", "unknown"),
            "progress": d.get("progress", 0),
            "url": vurl,
            "error": d.get("error"),
            "internal_status": d.get("internal_status", ""),
        }
    except Exception as e:
        # 兜底：老接口轮询
        try:
            url2 = f"{conf['poll_url']}?video_id={task_id}&model_name={conf['model']}"
            req2 = Request(url2, headers={"Authorization": "Bearer " + conf["key"]})
            with urlopen(req2, timeout=timeout) as r2:
                d2 = json.loads(r2.read().decode("utf-8"))
            return {
                "status": d2.get("status", "unknown"),
                "progress": d2.get("progress", 0),
                "url": d2.get("url") or d2.get("remixed_from_video_id"),
                "error": d2.get("error"),
                "internal_status": d2.get("internal_status", ""),
            }
        except Exception as e2:
            return {"status": "error", "progress": 0, "url": None, "error": str(e2)}

ACTIVE_STATUS = ("pending", "queued", "submitting", "processing", "in_progress", "running", "")

def refresh_videos(pid, proj):
    """锁外轮询项目的进行中视频任务并写回。

    原实现在 _MUTEX 内串行轮询全部任务，Agnes API 响应慢时会长时间占锁，
    其它请求（含 health）全部排队，表现为网站打不开。现在改为：
    锁内只做快照读取，轮询（网络 IO）在锁外逐任务执行，最后锁内写回。
    每轮最多轮询 5 个任务，避免单次响应过久（其余任务下轮再查）。
    """
    videos = proj.get("videos") or []
    active = [v for v in videos if v.get("task") and v.get("status") in ACTIVE_STATUS]
    if not active:
        return
    results = {}
    deadline = time.time() + 20  # 单轮轮询总预算：避免单次 GET 响应过久
    for v in active[:5]:
        if time.time() > deadline:
            break
        try:
            results[v["task"]] = poll_video(v["task"])
        except Exception:
            pass  # 瞬时故障：本轮无结果，保留状态下轮再查
    if not results:
        return
    with _MUTEX:
        proj = get_project(pid)
        if not proj:
            return
        dirty = False
        for v in proj.get("videos") or []:
            task = v.get("task")
            if task not in results:
                continue
            result = results[task]
            if result["status"] == "error" and not result["url"]:
                # 轮询基础设施瞬时故障（两个端点都异常）：不立即判失败，
                # 保留 pending 稍后重试；连续失败满 5 次才标记 error
                v["poll_errors"] = (v.get("poll_errors") or 0) + 1
                if v["poll_errors"] < 5:
                    v["status"] = "pending"
                else:
                    v["status"] = "error"
                v["error"] = result["error"]
                v["last_poll"] = now()
                dirty = True
                continue
            v["poll_errors"] = 0
            v["status"] = result["status"]
            v["progress"] = result["progress"]
            if result["url"]:
                v["url"] = result["url"]
            if result["status"] in ("completed", "succeeded", "done", "success") and not v.get("completed_at"):
                v["completed_at"] = now()
            if result["error"]:
                v["error"] = result["error"]
            v["last_poll"] = now()
            dirty = True
        if dirty:
            proj["updated_at"] = now()
            save_project(proj)

# 批量视频提交间隔（秒）。API 限速约每分钟 2 次，间隔 32 秒可避开 429。
VIDEO_BATCH_PACE = 32
# 每段视频 7 秒（num_frames 需为 8n+1：169 = 8×21+1，@24fps 约 7.04 秒）
VIDEO_BATCH_FRAMES = 169
VIDEO_BATCH_FPS = 24

def seconds_to_frames(seconds, fps=24):
    """把用户选的秒数换算为 8n+1 帧（旧版 v2.0 用帧数；2.5 直接传秒数，此处仅兼容旧记录）。"""
    n = max(1, round((seconds * fps - 1) / 8))
    return 8 * n + 1


def frames_to_seconds(frames):
    """旧记录 num_frames → 秒数（2.5 支持 4-12 秒）。"""
    return {121: 5, 169: 7, 241: 10, 361: 12}.get(frames or 0, 7)

# 全局限速器：所有项目共用，确保每秒不超过 1 次提交
_VIDEO_RATE_LOCK = threading.Lock()
_LAST_VIDEO_SUBMIT = 0.0

def _wait_video_rate():
    """等待直到距上次提交超过 VIDEO_BATCH_PACE 秒"""
    global _LAST_VIDEO_SUBMIT
    while True:
        with _VIDEO_RATE_LOCK:
            now_t = time.time()
            elapsed = now_t - _LAST_VIDEO_SUBMIT
            if _LAST_VIDEO_SUBMIT == 0 or elapsed >= VIDEO_BATCH_PACE:
                _LAST_VIDEO_SUBMIT = now_t
                return
            remaining = VIDEO_BATCH_PACE - elapsed
        time.sleep(min(remaining, 5.0))

# 正在运行的视频批处理工作线程（项目ID → True），防止同一项目重复启动
_VIDEO_WORKERS = {}


def _start_worker(pid):
    """同一项目只允许一个 worker 线程：多 worker 并发提交会互相踩限速导致全部卡死。"""
    if pid in _VIDEO_WORKERS:
        return
    _VIDEO_WORKERS[pid] = True
    threading.Thread(target=video_batch_worker, args=(pid,), daemon=True).start()


def _iter_projects():
    """遍历 data 目录下的全部项目文件（含非法文件跳过）。"""
    for fn in os.listdir(DATA_DIR):
        if not fn.endswith(".json"):
            continue
        try:
            d = read_json(os.path.join(DATA_DIR, fn))
        except Exception:
            continue
        if isinstance(d, dict) and d.get("id"):
            yield d["id"], d


def _video_poll_loop():
    """后台轮询线程：不依赖页面是否打开，持续推进所有项目的视频任务状态。

    同时兜底恢复两类遗留记录：排队/提交中但没有 task 的（服务重启断开），
    以及卡在中间状态的（下次轮询继续推进）。
    """
    while True:
        try:
            for pid, proj in _iter_projects():
                videos = proj.get("videos") or []
                if not videos:
                    continue
                stuck = [v for v in videos
                         if not v.get("task") and v.get("status") in ("queued", "submitting")]
                if stuck:
                    _start_worker(pid)  # 重启遗留的提交队列 → 重新拉起 worker
                refresh_videos(pid, proj)
        except Exception as e:
            print(f"[video poll] error: {e}")
        time.sleep(25)

def extract_dialogue(text):
    """从台词中提取角色"说出的话"（用于视频口型与台词对应）。没有返回空串。"""
    text = (text or "").strip()
    if not text:
        return ""
    if "跟我读" in text:  # 带读幕：带读的单词就是"说的话"
        m = re.search(r"跟我读[!！]?\s*(.+?)(?:！你们|。|$)", text)
        if m:
            return m.group(1).strip()
    m = re.search(r"[说喊讲道问答][:：]\s*([^。！？\n]{2,60})", text)
    if m:
        return m.group(1).strip()
    m = re.search(r"[“\u201c]([^”\u201d]{2,60})[”\u201d]", text)
    if m:
        return m.group(1).strip()
    return ""


def video_fuse_prompt(keywords, scene_en="", scene_zh="", base="", frames=None, no_talk=True, dialogue_line=""):
    """no_talk=True（默认）→ 角色不出现说话口型；False（最后一幕带读）→ 主角张嘴带读。"""
    """把用户输入的关键词/一句话理解融合成完整的视频提示词（中文）。

    frames=(首帧画面描述, 尾帧画面描述) 时生成「过渡式」提示词：描述从首帧自然演变到
    尾帧的连续运动（首尾帧模式的关键——否则两张图差异大时过渡会非常生硬）。
    无关键词返回 base（默认模板）；LLM 失败时退化为「默认提示词 + 额外要求」。
    """
    kw = (keywords or "").strip()
    base = (base or "").strip() or VIDEO_PROMPT_TPL
    # 说话口型规则：台词中有对话 → 说话口型与台词对应；无对话 → 角色不说话（表情仍可）
    if dialogue_line:
        talk_rule = ("该幕有角色在说话（台词：「%s」）——说话角色的嘴巴要有与这句台词对应的说话口型，"
                     "自然开合把这句话说完，说完后闭合" % dialogue_line)
    else:
        talk_rule = "该幕没有对话：角色不说话，不要出现讲话般反复张合的口型；喜怒哀乐表情自然呈现（大笑哭泣时嘴巴张开没问题）"
    if frames and len(frames) == 2 and (frames[0] or frames[1]):
        prompt_t = (
            "你是儿童绘本动画视频提示词设计师。一段视频由首尾两帧定义：\n"
            "【首帧画面】" + (frames[0] or "")[:320] + "\n"
            "【尾帧画面】" + (frames[1] or "")[:320] + "\n"
            + ("这一幕的台词：" + (scene_zh or scene_en or "") + "\n" if (scene_zh or scene_en) else "")
            + ("用户的额外要求：" + kw + "\n" if kw else "")
            + "\n请写这个视频的生成提示词：描述从首帧到尾帧自然连续的运动过程——"
            "镜头如何运动、角色和场景如何从首帧状态平滑演变到尾帧状态，过程有因果关系、不跳跃；"
            "首尾画面必须与上述两帧吻合；保持角色外形与服装完全一致；" + talk_rule + "；"
            "明亮愉快的儿童绘本风格；画面中不要出现文字。中文输出，只输出提示词本身，不要解释。"
        )
    else:
        prompt_t = (
            "你是儿童绘本动画视频提示词设计师。当前的视频生成提示词：\n「" + base + "」\n"
            + ("这一幕的台词：" + (scene_zh or scene_en or "") + "\n" if (scene_zh or scene_en) else "")
            + "\n用户的修改要求（关键词或一句话）：" + kw + "\n\n"
            "理解用户要求的含义，把它们自然融合进提示词，重新组织成一个完整、连贯的视频生成提示词："
            "保持角色外形与服装完全一致；" + talk_rule + "；"
            "只按用户要求调整动作/镜头/氛围等；其余内容保持原样；"
            "画面中不要出现文字字幕。中文输出，只输出提示词本身，不要解释，不要引号。"
        )
    for provider in ("agnes", "bigmodel"):
        text = llm_chat([{"role": "user", "content": prompt_t}], provider=provider)
        out = (text or "").strip().strip('"').strip()
        if out and len(out) > 10:
            # 说话规则作为硬性后缀追加，防止 LLM 整理时丢掉该约束
            if dialogue_line:
                out += "。该幕角色正在说话：「%s」——口型与这句台词对应，说完后闭合" % dialogue_line
            else:
                out += "。该幕没有对话：角色不说话，不要出现讲话般反复张合的口型；表情自然呈现"
            return out
    talk_suffix = ("。全程角色不说话：嘴巴保持微笑闭合，没有说话的口型" if no_talk
                   else "。主角张嘴大声带读单词，说话口型清晰")
    if frames and len(frames) == 2:
        return ("镜头平滑跟随运动，画面从「" + (frames[0] or "起始状态")[:120] + "」自然连续地过渡到「"
                + (frames[1] or "结束状态")[:120] + "」，动作流畅生动，保持角色外形与服装完全一致，"
                "明亮愉快的绘本风格，画面中不要出现文字" + talk_suffix + "。额外要求：" + kw)
    return base + "。额外要求：" + kw + talk_suffix


def video_batch_worker(pid):
    """后台线程：每张图单独生成一段 7 秒视频（单图动态化，不跨图衔接），逐段提交。

    前端先通过 /videos/batch 写入占位记录（status=queued, task=None, scene_idxs=[i]），
    本线程逐个把占位记录替换为真实任务，避免一次性请求触发送速限制。

    注意：create_video_task 可能因 429/503 重试数分钟，必须在 _MUTEX 外执行，
    否则会阻塞服务器上所有其它 POST/DELETE 请求。
    """
    _VIDEO_WORKERS[pid] = True
    try:
        while True:
            with _MUTEX:
                proj = get_project(pid)
                if not proj:
                    return
                rec = next((v for v in proj.get("videos") or []
                            if not v.get("task") and v.get("status") in ("queued", "submitting")), None)
                if not rec:
                    return  # 全部提交完毕
                nonce = rec.setdefault("_nonce", uuid.uuid4().hex)
                scenes = proj.get("scenes") or []
                urls = rec.get("img_urls") or []
                if not urls:
                    # 旧记录兜底：按 scene 的选用状态取帧（双选 keyframe / 单选 reference）
                    for j in rec.get("scene_idxs") or []:
                        if 0 <= j < len(scenes):
                            s = scenes[j]
                            picks = s.get("picked") or {}
                            want_start = picks.get("start", True)
                            want_end = picks.get("end", True)
                            if want_start and s.get("img_url"):
                                urls.append(s["img_url"])
                            if want_end and s.get("end_img_url"):
                                urls.append(s["end_img_url"])
                rec["status"] = "submitting"  # 占用标记，防止重复提交
                proj["updated_at"] = now()
                save_project(proj)
            # —— 锁外网络请求（可能耗时数分钟）——
            if urls:
                task_id, err = create_video_task(rec.get("prompt") or VIDEO_PROMPT_TPL, urls,
                                                 rec.get("seconds") or frames_to_seconds(rec.get("num_frames")))
            else:
                task_id, err = None, "该幕没有可用图片"
            with _MUTEX:
                proj = get_project(pid)
                if not proj:
                    return
                rec = next((v for v in proj.get("videos") or []
                            if v.get("_nonce") == nonce), None)
                if rec:
                    if task_id:
                        rec["task"] = task_id
                        rec["status"] = "pending"
                    else:
                        rec["status"] = "error"
                        rec["error"] = err
                    rec.pop("_nonce", None)
                    proj["updated_at"] = now()
                    save_project(proj)
            time.sleep(VIDEO_BATCH_PACE)
    except Exception as e:
        print(f"[video batch] worker error: {e}")
    finally:
        _VIDEO_WORKERS.pop(pid, None)

# ---- HTTP Server ----
class Handler(BaseHTTPRequestHandler):
    server_version = "EnglishStoryStudio/1.0"
    protocol_version = "HTTP/1.1"
    TOKEN = ""

    def log_message(self, fmt, *args):
        pass  # quiet

    def _send(self, code, body=None, ctype="application/json; charset=utf-8", extra=None):
        if body is None:
            body = b""
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if not any(k.lower() == "cache-control" for k in (extra or {})):
            self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _ok(self, obj=None):
        self._json(200, {"ok": True, **(obj or {})})

    def _err(self, code, msg, **kw):
        self._json(code, dict({"ok": False, "error": msg}, **kw))

    def _authed(self):
        if not self.TOKEN:
            return True
        tok = self.headers.get("X-Auth-Token", "")
        q = parse_qs(urlparse(self.path).query)
        if not tok and "token" in q:
            tok = q["token"][0]
        return tok == self.TOKEN

    def _route(self):
        p = urlparse(self.path)
        parts = [unquote(x) for x in p.path.split("/") if x]
        query = {k: v[0] for k, v in parse_qs(p.query).items()}
        return parts, query

    def _body_json(self):
        """解析请求体 JSON（每个请求只读一次，重复调用返回缓存）。

        带了请求体但解析失败时抛错（由调用方返回 500/400），
        避免静默变成 {} 导致「无缺失/无操作」的误导性成功响应。
        """
        if hasattr(self, "_body_parsed"):
            return self._body_parsed
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length <= 0:
            self._body_parsed = {}
            return self._body_parsed
        raw = self.rfile.read(length)
        try:
            self._body_parsed = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ValueError("请求体不是合法的 JSON")
        return self._body_parsed

    def do_GET(self):
        parts, query = self._route()
        if not parts:
            return self._send_static("index.html")
        if parts[0] == "static" and len(parts) >= 2:
            return self._send_static("/".join(parts[1:]))
        if not self._authed():
            return self._err(401, "需要访问口令")
        try:
            if parts[0] == "api":
                self._api_get(parts[1:], query)
            elif parts[0] == "img":
                self._api_img(query)
            elif parts[0] == "audio":
                self._api_audio(query)
            else:
                self._err(404, "not found")
        except Exception as e:
            import traceback
            traceback.print_exc()
            self._err(500, str(e))

    def do_POST(self):
        parts, query = self._route()
        if not parts or parts[0] != "api" or not self._authed():
            return self._err(401, "需要访问口令")
        try:
            self._api_post(parts[1:])
        except Exception as e:
            import traceback
            traceback.print_exc()
            self._err(500, str(e))

    def do_DELETE(self):
        parts, query = self._route()
        if not parts or parts[0] != "api" or not self._authed():
            return self._err(401, "需要访问口令")
        try:
            self._api_delete(parts[1:], query)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self._err(500, str(e))

    # ---- Static ----
    def _send_static(self, rel):
        p = safe_join(STATIC_DIR, rel)
        if not p or not os.path.isfile(p):
            return self._err(404, "not found")
        ctype = mimetypes.guess_type(p)[0] or "application/octet-stream"
        with open(p, "rb") as f:
            data = f.read()
        self._send(200, data, ctype + "; charset=utf-8" if ctype.startswith("text/") else ctype,
                   {"Cache-Control": "no-cache"})

    # ---- API GET ----
    def _api_get(self, parts, query):
        if not parts:
            return self._err(404, "not found")
        head = parts[0]
        # 轻量端点不持锁
        if head == "health":
            return self._ok({"time": now(), "authed": bool(self.TOKEN)})
        if head == "projects":
            if len(parts) == 2:
                # 项目详情：锁内读快照 → 锁外轮询视频任务（网络 IO，可能慢）→ 锁内重读返回。
                # 轮询必须在锁外，否则 Agnes API 响应慢时全局 _MUTEX 被占死，整个网站卡住。
                pid = parts[1]
                with _MUTEX:
                    proj = get_project(pid)
                    if not proj:
                        return self._err(404, "项目不存在")
                refresh_videos(pid, proj)
                # 锁外只做 LLM 查询拿结果；写入统一放到锁内（对最新快照操作，遵守锁纪律）
                try:
                    word_info = enrich_word_info(proj.get("words") or [])
                except Exception as e:
                    word_info = {}
                    print(f"[word_info] 补全失败: {e}")
                with _MUTEX:
                    proj = get_project(pid)
                    try:
                        apply_word_info(proj, word_info)  # 锁内写回词性/音标（有结果才落盘）
                    except Exception as e:
                        print(f"[word_info] 写回失败: {e}")
                    if migrate_character_ref(proj):
                        save_project(proj)  # 旧版单张参考图 → character_refs 持久化
                    for s in proj.get("scenes") or []:
                        s["photos"] = scene_photos(s)  # 照片列表注入响应（旧数据惰性补）
                    proj["character_list"] = character_list(proj)  # 角色清单注入（参考图卡片用）
                    return self._json(200, {"ok": True, "project": proj})
            if len(parts) == 4 and parts[2] == "videos":
                # 单任务轮询：同样锁外执行，锁内写回
                pid, task = parts[1], parts[3]
                with _MUTEX:
                    proj = get_project(pid)
                    if not proj:
                        return self._err(404, "项目不存在")
                    rec = next((v for v in proj.get("videos") or [] if v.get("task") == task), None)
                if not rec:
                    return self._err(404, "视频任务不存在")
                result = poll_video(task)
                with _MUTEX:
                    proj = get_project(pid)
                    for v in proj.get("videos") or []:
                        if v.get("task") == task:
                            if result.get("status") == "error" and not result.get("url"):
                                # 轮询基建瞬时故障：连续 5 次才判失败
                                v["poll_errors"] = (v.get("poll_errors") or 0) + 1
                                v["status"] = "pending" if v["poll_errors"] < 5 else "error"
                            else:
                                v["poll_errors"] = 0
                                v["status"] = result["status"]
                                v["progress"] = result["progress"]
                                if result.get("url"):
                                    v["url"] = result["url"]
                                if result.get("status") in ("completed", "succeeded", "done", "success") and not v.get("completed_at"):
                                    v["completed_at"] = now()
                                if result.get("error"):
                                    v["error"] = result["error"]
                            v["last_poll"] = now()
                            proj["updated_at"] = now()
                            save_project(proj)
                            break
                return self._json(200, {"ok": True, "video": result})
        # 其余 GET 分支保持原锁内逻辑
        with _MUTEX:
            return self._api_get_locked(parts, query)

    def _api_get_locked(self, parts, query):
        if not parts:
            return self._err(404, "not found")
        head = parts[0]

        if head == "projects" and len(parts) == 1:
            return self._json(200, {"ok": True, "projects": list_projects()})

        if head == "wordbank":
            sync_wordbank_from_projects()
            bank = load_wordbank()
            today = time.strftime("%Y-%m-%d")
            items = []
            for rec in bank.values():
                due = bool(rec.get("next_review")) and rec["next_review"] <= today
                items.append({
                    "en": rec.get("en", ""), "zh": rec.get("zh", ""),
                    "phonetic": rec.get("phonetic", ""),
                    "pos": rec.get("pos", ""), "ipa": rec.get("ipa", ""), "bl": rec.get("bl", 0),
                    "first_seen": rec.get("first_seen", ""),
                    "seen_count": rec.get("seen_count", 0),
                    "last_seen": rec.get("last_seen", ""),
                    "next_review": rec.get("next_review", ""),
                    "due": due,
                    "history": [{"date": h.get("date", ""), "project": h.get("project", ""),
                                 "project_id": h.get("project_id", "")} for h in rec.get("history", [])],
                })
            items.sort(key=lambda r: (not r["due"], r["next_review"] or "9999-99-99"))
            return self._json(200, {"ok": True, "words": items, "total": len(items), "due": sum(1 for r in items if r["due"])})

        return self._err(404, "not found")

    # ---- API POST ----
    def _save_scene_image(self, proj, scene, n, prompt_en, photo_idx=None, append=False, op="generate"):
        """生成并保存第 n 幕的一张照片。

        append=True → 追加为新照片（不动已有的）；photo_idx 指定 → 覆盖该张（缺省覆盖第 0 张，
        即默认的首张，同时同步 img_url/file 兼容字段）。
        op 记录本次操作类型（generate/regen/modify/add），照片上显示"已重新生成/已修改"痕迹。
        成功返回 None，失败返回错误字符串。
        """
        photos = scene.setdefault("photos", scene_photos(scene))
        reuse_prompt = False
        if append:
            base = prompt_en.strip() or (scene.get("prompt_en") or "").strip()
            if not prompt_en.strip():
                prompt_en = SCENE_END_PROMPT_TPL.format(prompt=base) if base else \
                    "A cute cartoon scene from this story, bright cheerful storybook style"
        else:
            if photo_idx is None:
                photo_idx = 0
            if photo_idx < 0 or photo_idx >= max(len(photos), 1):
                return f"照片序号 {photo_idx + 1} 无效"
            if not prompt_en.strip():
                prompt_en = (photos[photo_idx].get("prompt_en") if photos else "") or scene.get("prompt_en") or ""
                # 纯「重新生成」（调用方没给新提示词）：沿用上次提示词原样出图，不重组不改写
                reuse_prompt = bool(prompt_en.strip())
        if not prompt_en.strip():
            # 完全没有可用提示词（如切分产生的新幕）：用台词构建全新画面提示词
            prompt_en = fallback_prompt_from_text(scene.get("text_en") or "")
        prompt_en = sanitize_scene_prompt(prompt_en)  # 清理存量提示词中的 children 措辞
        character = ensure_character(proj)  # 主角定妆描述：保证各幕服饰一致
        full_prompt = prompt_en.strip()
        # 画面主体判定：主角 / 其他小动物 / 环境。不是每幕都带主角，按台词解析并缓存
        # 画面主体判定：主角 / 其他小动物 / 环境。台词是切分出来的片段，
        # 判定必须带上整篇故事的分幕台词作为上下文（单看一句会割裂误判）
        ctx = "\n".join("第%d幕：%s" % (x.get("n"), (x.get("text") or "").strip())
                        for x in proj.get("scenes") or [] if (x.get("text") or "").strip())
        subject = judge_scene_subject(scene, character or "", context=ctx, prompt_hint=full_prompt)
        scene["scene_subject"] = subject
        kind = subject.get("kind")
        if kind in ("protagonist", "both") and character and OUTFIT_WORDS.search(full_prompt or ""):
            # 服饰一致性修正：提示词里的服饰/颜色描述与定妆冲突时，生成前先改正
            # （重新生成也生效；每张照片只修正一次，修正结果随提示词保存）
            prev_rec = photos[photo_idx] if (not append and photo_idx is not None and photo_idx < len(photos)) else {}
            if not (isinstance(prev_rec, dict) and prev_rec.get("outfit_fixed")):
                fixed = normalize_outfit_prompt(full_prompt, character)
                if fixed and fixed != full_prompt:
                    full_prompt = fixed
                    prompt_en = full_prompt          # 修正后的提示词随照片保存，下次沿用
            if photos and photo_idx is not None and photo_idx < len(photos):
                photos[photo_idx]["outfit_fixed"] = True
        if kind in ("protagonist", "both"):
            if character:
                full_prompt += ". " + character
            color_lock = proj.get("color_lock") or ensure_color_lock(proj)
            if color_lock:
                full_prompt += " IMPORTANT color lock (the character outfit must follow exactly): " + color_lock + "."
        elif reuse_prompt:
            pass  # 重新生成：沿用上次描述，不做任何重组/改写（主体判定只用于选参考图和校验）
        else:
            # 原提示词可能描述的是主角，或混入中文 → 重写让主角不出现（成功则回写，供下次复用）
            # 主角物种词从项目主角定妆描述提取（prompt_mentions_protagonist），不再硬编码松鼠
            if prompt_mentions_protagonist(full_prompt, character):
                new_prompt = rephrase_scene_prompt(full_prompt, kind, subject.get("other_en") or "", character or "")
                if not new_prompt:
                    # LLM 改写失败兜底：用台词英文拼出干净的画面提示词（主角必然不出现）
                    base_en = (scene.get("text_en") or "").strip()
                    if kind == "other" and subject.get("other_en"):
                        new_prompt = ("A cute cartoon storybook illustration of {0}, the only animal in this scene, "
                                      "{1}, dynamic action, bright cheerful colors").format(subject["other_en"], base_en)
                    else:
                        new_prompt = ("A cute cartoon storybook environment scene: {0}, no animals, "
                                      "dynamic, bright cheerful colors").format(base_en or "a story moment")
                if new_prompt:
                    full_prompt = sanitize_scene_prompt(new_prompt)
                    prompt_en = full_prompt  # 同步入参，后续照片记录与兼容字段都用修正后的提示词
                    scene["prompt_en"] = full_prompt  # 回写修正后的提示词
            if kind == "other" and subject.get("other_en"):
                # 改写失败时的兜底负向指令
                full_prompt += f". Only {subject['other_en']} appears in this scene; no other animals, no main protagonist"
            elif full_prompt and not prompt_mentions_protagonist(full_prompt, character):
                pass  # 干净的环境提示词直接用
        full_prompt += IMAGE_STYLE
        # —— 生成 + 本地 VLM 校验（主体/单尾/肢体/畸形），不通过自动带修正重试（最多 3 次总尝试）——
        expect = {"kind": kind, "desc": character or "", "other": subject.get("other_en") or ""}
        ref = None
        migrate_character_ref(proj)  # 旧版单张参考图字段兜底迁移（内存态）
        refs = proj.get("character_refs") or {}
        if kind == "protagonist":
            cref = refs.get("protagonist") or {}
            if cref.get("img_url"):
                ref = cref["img_url"]  # 主角幕：引用主角参考图保持形象一致
        elif kind == "both":
            # 双角色同框：主角 + 其他角色参考图一起引用（API reference 支持多图）
            ref_list = []
            cref = refs.get("protagonist") or {}
            if cref.get("img_url"):
                ref_list.append(cref["img_url"])
            oen2 = (subject.get("other_en") or "").strip()
            if oen2:
                oref = refs.get(character_key("other", oen2)) or {}
                if oref.get("img_url"):
                    ref_list.append(oref["img_url"])
            if ref_list:
                ref = ref_list
        elif kind == "other":
            oen = (subject.get("other_en") or "").strip()
            if oen:
                cref = refs.get(character_key("other", oen)) or {}
                if cref.get("img_url"):
                    ref = cref["img_url"]  # 其他角色的幕：引用该角色参考图保持形象一致
        qc_ok, qc_issues = None, []
        url, fname, dest = None, None, None
        deadline = time.time() + GEN_TIME_BUDGET
        for attempt in range(3):
            if time.time() > deadline:
                return "生图服务持续响应超时，请稍后重试"
            if attempt > 0 and qc_issues:
                full_prompt = full_prompt + " Fix these defects: " + ", ".join(qc_issues[:3])
            url, err = generate_image(full_prompt, reference=ref)
            if err:
                return f"生图失败: {err}"
            img_dir = project_images_dir(proj["id"])
            ext = ".png"
            m = re.search(r"\.(png|jpg|jpeg|webp)$", url.split("?")[0], re.I)
            if m:
                ext = m.group(1).lower()
                if ext == "jpeg":
                    ext = "jpg"
            fname = f"s{n:02d}_{int(time.time())}_{attempt}.{ext}"
            dest = os.path.join(img_dir, fname) if img_dir else None
            if dest and not download_image(url, dest):
                try:
                    os.remove(dest)
                except OSError:
                    pass
                return "图片下载失败，请重试"
            if dest:
                make_thumbnail(dest, os.path.splitext(dest)[0] + "_t.jpg")  # 预生成缩略图（尽力而为）
            qc = qc_photo(dest, expect) if dest else None
            if qc is None:
                qc_ok, qc_issues = None, []  # VLM 不可用：不阻塞生成，标记未校验
                break
            qc_ok, qc_issues = bool(qc.get("ok")), [str(x) for x in (qc.get("issues") or [])][:3]
            if qc_ok or attempt == 2:
                break
        photo = {"file": fname, "img_url": url, "prompt_en": prompt_en,
                 "updated_at": now(), "qc_ok": qc_ok, "qc_issues": qc_issues,
                 "last_op": op, "last_op_at": now()}
        if append:
            photos.append(photo)
            if len(photos) == 1:
                # 首张照片（此前一幕没有图）同步兼容字段，视频/旧逻辑仍可用
                scene["img_url"] = url
                scene["file"] = fname
                scene["prompt_en"] = prompt_en
                scene["updated_at"] = now()
        else:
            if photo_idx >= len(photos):
                photos.append(photo)  # 照片列表为空时退化为追加
            else:
                photos[photo_idx] = photo
            if photo_idx == 0:
                scene["img_url"] = url
                scene["file"] = fname
                scene["prompt_en"] = prompt_en
                scene["updated_at"] = now()
        proj["updated_at"] = now()
        return None

    def _save_word_image(self, proj, idx, prompt=None):
        """生成并保存第 idx 个核心单词的图片（纯色背景、主体突出）。就地更新 proj['word_cards'][idx]。
        prompt 缺省时用基础模板；传自定义 prompt（如按用户描述改写后的）则用它生成。"""
        words = proj.get("words") or []
        if idx < 0 or idx >= len(words):
            return f"单词序号 {idx + 1} 无效"
        word = words[idx]
        cards = proj.setdefault("word_cards", [])
        while len(cards) < len(words):
            w = words[len(cards)]
            cards.append({"en": w.get("en", ""), "zh": w.get("zh", ""), "phonetic": w.get("phonetic", ""),
                          "pos": w.get("pos", ""), "ipa": w.get("ipa", ""), "bl": w.get("bl", 0),
                          "img_url": None, "file": None, "updated_at": None})
        prompt = sanitize_scene_prompt(prompt or word_image_prompt(word))
        # 按单词主体类型选约束：人物词（fireman/teacher…主体是人）不禁人；禽类两条腿
        stype = word_subject_type(word.get("en"), word.get("zh"))
        if stype == "person":
            prompt += IMAGE_PERSON_FIX
            url, err = generate_image(prompt, ratio="1:1", anatomy_fix=False)
        elif stype == "bird":
            prompt += IMAGE_BIRD_FIX
            url, err = generate_image(prompt, ratio="1:1", anatomy_fix=False)
        else:
            url, err = generate_image(prompt, ratio="1:1")
        if err:
            return f"单词图生成失败: {err}"
        img_dir = project_images_dir(proj["id"])
        # ① 先下载 AI 插画（临时文件），② 与单词信息合成为一整张卡片图，③ 删除临时插画
        raw_name = f"w{idx+1}_{int(time.time())}_raw.png"
        card_name = f"w{idx+1}_{int(time.time())}.jpg"
        old_file = cards[idx].get("file")
        if img_dir:
            raw_dest = os.path.join(img_dir, raw_name)
            card_dest = os.path.join(img_dir, card_name)
            if not download_image(url, raw_dest):
                try:
                    os.remove(raw_dest)
                except OSError:
                    pass
                return "图片下载失败，请重试"
            ok = compose_word_card(raw_dest, card_dest,
                                   en=word.get("en", ""), zh=word.get("zh", ""),
                                   pos=word.get("pos", "") or cards[idx].get("pos", ""),
                                   ipa=word.get("ipa", "") or cards[idx].get("ipa", ""),
                                   bl=word.get("bl", 0) or cards[idx].get("bl", 0))
            try:
                os.remove(raw_dest)  # 临时插画用完即删（卡片记录里的 img_url 仍指向远端原图）
            except OSError:
                pass
            if not ok:
                return "卡片合成失败，请重试"
            make_thumbnail(card_dest, os.path.splitext(card_dest)[0] + "_t.jpg")  # 预生成缩略图（尽力而为）
            fname = card_name
        else:
            fname = None
        card = cards[idx]
        card["en"] = word.get("en", "")
        card["zh"] = word.get("zh", "")
        card["phonetic"] = word.get("phonetic", "")
        card["pos"] = word.get("pos", "") or card.get("pos", "")
        card["ipa"] = word.get("ipa", "") or card.get("ipa", "")
        card["bl"] = word.get("bl", 0) or card.get("bl", 0)
        card["prompt_en"] = prompt
        card["img_url"] = url
        card["file"] = fname
        card["updated_at"] = now()
        # 旧的卡片文件清理（尽力而为）
        if old_file and old_file != fname:
            try:
                for fp in (os.path.join(img_dir, old_file),
                           os.path.join(img_dir, os.path.splitext(old_file)[0] + "_t.jpg")):
                    if os.path.exists(fp):
                        os.remove(fp)
            except OSError:
                pass
        proj["updated_at"] = now()
        return None

    def _merge_save(self, pid, mutate):
        """生成类路由的合并提交：在 _MUTEX 内取最新项目，执行 mutate(fresh) 后保存。

        生成已改为不持全局锁（项目级锁），若结束时整包覆盖保存，
        会把生成期间并发产生的数据（如视频任务记录）冲掉。只回写本次变更的子树。
        """
        with _MUTEX:
            fresh = get_project(pid)
            if not fresh:
                return
            mutate(fresh)
            fresh["updated_at"] = now()
            save_project(fresh)

    def _api_post(self, parts):
        # 生图/生视频等长操作改用项目级锁（不持全局锁）：
        # 同一项目的生成请求串行，页面浏览与其他请求不再被堵死（白屏根因）。
        if len(parts) >= 3 and parts[0] == "projects" and parts[2] in _LONG_POST_KEYS:
            with _gen_lock(parts[1]):
                return self._api_post_locked(parts)
        with _MUTEX:
            return self._api_post_locked(parts)

    def _api_post_locked(self, parts):
        if not parts:
            return self._err(404, "not found")
        head = parts[0]

        if head == "projects" and len(parts) == 1:
            body = self._body_json()
            theme = (body or {}).get("theme", "").strip()
            if not theme:
                return self._err(400, "请输入主题")
            # 选词：儿童启蒙0-1000词表 + 艾宾浩斯遗忘曲线（到期复习优先，频率低）
            core_words = pick_core_words(3)
            # 第一步：生成中文小故事（主角为小动物，强制使用选定单词）
            try:
                story = generate_story(theme, core_words=core_words)
            except Exception as e:
                return self._err(500, f"故事生成失败: {e}")
            pid = time.strftime("%Y%m%d%H%M%S") + "_" + uuid.uuid4().hex[:6]
            words = story.get("words", core_words)
            proj = {
                "id": pid,
                "theme": theme,
                "title": story.get("title", f"{theme}的小故事"),
                "words": words,
                "word_cards": [{"en": w.get("en", ""), "zh": w.get("zh", ""), "phonetic": w.get("phonetic", ""),
                                "pos": w.get("pos", ""), "ipa": w.get("ipa", ""), "bl": w.get("bl", 0),
                                "img_url": None, "file": None, "updated_at": None} for w in words],
                "story": story.get("story", ""),
                "character": story.get("character", ""),
                "story_en": "",
                "scenes": [],
                "videos": [],
                "created_at": now(),
                "updated_at": now(),
            }
            for i, s in enumerate(story.get("scenes", [])):
                proj["scenes"].append({
                    "n": i + 1,
                    "text": s.get("text", ""),
                    "text_en": "",
                    "prompt_en": s.get("prompt_en", ""),
                    "img_url": None,
                    "file": None,
                    "updated_at": now(),
                })
            # 第二步：根据中文故事生成约1分半的简单英语版（失败不阻塞主流程）
            try:
                story_en = generate_story_en(story)
                if story_en:
                    scene_map = story_en.get("scenes") or {}
                    for s in proj["scenes"]:
                        s["text_en"] = scene_map.get(s["n"], "")
                    # 总台词 = 分幕台词拼接（保证完全一致，不采纳 LLM 另写的版本）
                    proj["story_en"] = "\n\n".join(
                        (s.get("text_en") or "").strip() for s in proj["scenes"] if (s.get("text_en") or "").strip())
            except Exception as e:
                print(f"[story_en] error: {e}")
            # 第三步：最后一幕固定为主角带读重点词汇（不依赖LLM）
            try:
                apply_fixed_drill_scene(proj)
            except Exception as e:
                print(f"[fixed_drill_scene] error: {e}")
            save_project(proj)
            # 第四步：3个核心单词入库（记录日期+项目名，按艾宾浩斯曲线安排复习）
            try:
                record_project_words(proj)
            except Exception as e:
                print(f"[record_words] error: {e}")
            return self._json(200, {"ok": True, "project": proj})

        if head == "projects" and len(parts) >= 3 and parts[2] == "eng":
            pid = parts[1]
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")
            story = {
                "story": proj.get("story", ""),
                "scenes": [{"text": s.get("text", "")} for s in proj.get("scenes", [])],
            }
            data = generate_story_en(story)
            if not data:
                return self._err(500, "英语版生成失败，请重试")
            proj["story_en"] = data["story_en"]
            scene_map = data.get("scenes") or {}
            for s in proj.get("scenes", []):
                s["text_en"] = scene_map.get(s["n"], s.get("text_en", ""))
            # 保持最后一幕为固定带读幕（英文台词也用模板，不被LLM改写）
            apply_fixed_drill_scene(proj)
            proj["updated_at"] = now()
            save_project(proj)
            return self._json(200, {"ok": True, "project": proj})

        if head == "projects" and len(parts) == 4 and parts[2] == "scenes" and parts[3] == "modify":
            pid = parts[1]
            body = self._body_json() or {}
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")
            n = body.get("n", 0)
            instruction = (body.get("instruction") or "").strip()
            photo_idx = body.get("photo_idx")
            try:
                if photo_idx is not None:
                    photo_idx = int(photo_idx)
            except (TypeError, ValueError):
                return self._err(400, "photo_idx 无效")
            scene_idx = n - 1
            if scene_idx < 0 or scene_idx >= len(proj["scenes"]):
                return self._err(400, f"场景序号 {n} 无效")
            if not instruction:
                return self._err(400, "请描述修改要求")
            scene = proj["scenes"][scene_idx]
            photos = scene_photos(scene)
            if photo_idx is None:
                photo_idx = 0
            if photo_idx < 0 or photo_idx >= len(photos):
                return self._err(400, f"照片序号 {photo_idx + 1} 无效")
            old_prompt = photos[photo_idx].get("prompt_en") or scene.get("prompt_en", "")
            new_prompt = rewrite_prompt(old_prompt, instruction)
            if not new_prompt:
                return self._err(500, "提示词改写失败，请重试")
            # 修改可能改变画面主体（如"开车的是松鼠"），作废主体缓存，按新台词+全文重新判定
            scene.pop("scene_subject", None)
            scene.pop("with_character", None)
            err = self._save_scene_image(proj, scene, n, new_prompt, photo_idx=photo_idx, op="modify")
            if err:
                return self._err(500, err)

            def _m(fresh):
                for s2 in fresh.get("scenes") or []:
                    if s2.get("n") == n:
                        for k in ("photos", "scene_subject", "img_url", "file", "prompt_en", "updated_at"):
                            if k in scene:
                                s2[k] = scene[k]
                        break
            self._merge_save(pid, _m)
            return self._json(200, {"ok": True, "scene": scene, "revised_prompt": new_prompt})

        if head == "projects" and len(parts) == 3 and parts[2] == "scenes":
            pid = parts[1]
            body = self._body_json() or {}
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")

            n = body.get("n", 0)
            scene_idx = n - 1

            if scene_idx < 0 or scene_idx >= len(proj["scenes"]):
                return self._err(400, f"场景序号 {n} 无效")

            scene = proj["scenes"][scene_idx]
            append = bool(body.get("add"))
            photo_idx = body.get("photo_idx")
            try:
                if photo_idx is not None:
                    photo_idx = int(photo_idx)
            except (TypeError, ValueError):
                return self._err(400, "photo_idx 无效")
            prompt_en = (body.get("prompt_en") or "").strip()

            op_kind = "add" if append else ("regen" if (photo_idx is not None and not prompt_en.strip()) else "generate")
            err = self._save_scene_image(proj, scene, n, prompt_en, photo_idx=photo_idx, append=append, op=op_kind)
            if err:
                return self._err(500, err)

            def _m(fresh):
                for s2 in fresh.get("scenes") or []:
                    if s2.get("n") == n:
                        for k in ("photos", "scene_subject", "img_url", "file", "prompt_en", "updated_at"):
                            if k in scene:
                                s2[k] = scene[k]
                        break
            self._merge_save(pid, _m)
            return self._json(200, {"ok": True, "scene": scene})

        if head == "projects" and len(parts) == 3 and parts[2] == "character-ref":
            # 角色形象参考图（每角色一张）：生成 / 重新生成 / 按描述修改。
            # body.key 指定角色（默认主角），保存到 proj["character_refs"][key]；
            # 之后对应角色的场景图（主角幕 / 该动物幕）自动以它为 reference 图生图，
            # 保证跨幕形象一致（_save_scene_image 里按角色取引用）。
            pid = parts[1]
            body = self._body_json() or {}
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")
            action = ((body.get("action") or "generate").strip() or "generate")
            if action not in ("generate", "regen", "modify"):
                return self._err(400, "action 无效")
            key = (body.get("key") or "protagonist").strip() or "protagonist"
            if key != "protagonist":
                key = character_key("other", key)
            info_en = (body.get("en") or "").strip()
            migrate_character_ref(proj)
            refs = proj.setdefault("character_refs", {})
            color_lock = ensure_color_lock(proj) if key == "protagonist" else ""
            if key == "protagonist":
                character = ensure_character(proj)
                if not character:
                    return self._err(500, "无法确定主角描述，请重试")
                # 定妆描述先扩写成详细版（缺颜色的一并补上）——详细描述是引用一致性的基础
                character, col_changed = ensure_character_detail(proj)
                if col_changed:
                    proj["character"] = character
                    proj.pop("color_lock", None)  # 描述变了，颜色锁按新描述重新提取
                sheet_base = CHARACTER_SHEET_TPL.format(character=character)
                color_lock = ensure_color_lock(proj)
                if color_lock:
                    sheet_base += " IMPORTANT color lock (must follow exactly, do not change these colors): " + color_lock + "."
                expect = {"kind": "protagonist", "desc": character, "other": "", "sheet": True}
            else:
                sheet_base = other_sheet_prompt(info_en or key)
                expect = {"kind": "other", "desc": "", "other": info_en or key, "sheet": True}
            cref = refs.get(key) or {}
            if action == "modify":
                instruction = (body.get("instruction") or "").strip()
                if not instruction:
                    return self._err(400, "请描述修改要求")
                prompt_en = rewrite_prompt(cref.get("prompt_en") or sheet_base, instruction)
                if not prompt_en:
                    return self._err(500, "提示词改写失败，请重试")
                if color_lock:
                    prompt_en += " IMPORTANT color lock (must follow exactly): " + color_lock + "."
            elif action == "regen":
                # 重新生成 = 按当前定妆描述 + 颜色锁重建（不复用过期存档，否则颜色修正永远进不去）
                prompt_en = sheet_base
            else:
                prompt_en = (body.get("prompt_en") or "").strip() or sheet_base
            # —— 与场景照片同一套：生成 → 下载 → 缩略图 → 本地 VLM 校验（失败自动带修正重试 ≤3 次）——
            qc_ok, qc_issues = None, []
            url, fname, dest = None, None, None
            work_prompt = prompt_en  # 重试修正只改工作副本，存档保持干净
            deadline = time.time() + GEN_TIME_BUDGET
            for attempt in range(3):
                if time.time() > deadline:
                    return self._err(500, "生图服务持续响应超时，请稍后重试")
                if attempt > 0 and qc_issues:
                    work_prompt = prompt_en + " Fix these defects: " + ", ".join(qc_issues[:3])
                url, err = generate_image(work_prompt, ratio="1:1")
                if err:
                    return self._err(500, f"生图失败: {err}")
                img_dir = project_images_dir(proj["id"])
                ext = ".png"
                m = re.search(r"\.(png|jpg|jpeg|webp)$", url.split("?")[0], re.I)
                if m:
                    ext = m.group(1).lower()
                    if ext == "jpeg":
                        ext = "jpg"
                safe = re.sub(r"[^a-z0-9]+", "_", key.lower()).strip("_") or "char"
                fname = f"character_ref_{safe}_{int(time.time())}_{attempt}.{ext}"
                dest = os.path.join(img_dir, fname) if img_dir else None
                if dest and not download_image(url, dest):
                    try:
                        os.remove(dest)
                    except OSError:
                        pass
                    return self._err(500, "图片下载失败，请重试")
                if dest:
                    make_thumbnail(dest, os.path.splitext(dest)[0] + "_t.jpg")
                qc = qc_photo(dest, expect) if dest else None
                if qc is None:
                    qc_ok, qc_issues = None, []
                    break
                qc_ok, qc_issues = bool(qc.get("ok")), [str(x) for x in (qc.get("issues") or [])][:3]
                if qc_ok or attempt == 2:
                    break
            # 覆盖旧文件（尽力而为）
            old = cref.get("file")
            if old and old != fname:
                try:
                    for fp in (os.path.join(project_images_dir(proj["id"]), old),
                               os.path.join(project_images_dir(proj["id"]), os.path.splitext(old)[0] + "_t.jpg")):
                        if os.path.exists(fp):
                            os.remove(fp)
                except OSError:
                    pass
            refs[key] = {"file": fname, "img_url": url, "prompt_en": prompt_en,
                         "en": info_en or key,
                         "updated_at": now(), "qc_ok": qc_ok, "qc_issues": qc_issues}

            def _m(fresh):
                fr = fresh.setdefault("character_refs", {})
                fr[key] = refs[key]
                if proj.get("character"):
                    fresh["character"] = proj["character"]
                if proj.get("color_lock"):
                    fresh["color_lock"] = proj["color_lock"]
            self._merge_save(pid, _m)
            return self._json(200, {"ok": True, "character_ref": refs[key], "character_refs": refs})

        if head == "projects" and len(parts) == 3 and parts[2] == "collect":
            # 一键收集：把视频/图片/单词卡/英文台词整理拷贝到用户指定目录（用于剪辑），路径记入项目
            import shutil
            pid = parts[1]
            body = self._body_json() or {}
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")
            target = str(body.get("path") or "").strip().strip('"')
            if not target:
                return self._err(400, "请填写收集目标目录")
            target = os.path.abspath(target)
            if not os.path.isabs(target):
                return self._err(400, "请填写绝对路径（如 D:\\VideoCollect\\小松鼠消防员）")
            if os.path.isfile(target):
                return self._err(400, "目标路径是一个文件，请填写文件夹路径")
            try:
                os.makedirs(target, exist_ok=True)
            except Exception as e:
                return self._err(500, f"无法创建目录 {target}: {e}")
            img_dir = project_images_dir(pid)
            vdir = os.path.join(target, "视频")
            idir = os.path.join(target, "图片")
            wdir = os.path.join(target, "单词卡")
            for p in (vdir, idir, wdir):
                os.makedirs(p, exist_ok=True)
            stats = {"videos": 0, "images": 0, "cards": 0, "lines": 0, "errors": []}

            def _safe_name(s):
                s = re.sub(r'[\\/:*?"<>|\r\n]+', "_", str(s or "")).strip()
                return s[:50] or "unnamed"

            # ① 场景图片（每幕全部照片）
            for s in proj.get("scenes") or []:
                for i, ph in enumerate(s.get("photos") or []):
                    f = ph.get("file")
                    if not f:
                        continue
                    src = os.path.join(img_dir, f)
                    if os.path.isfile(src):
                        ext = os.path.splitext(f)[1] or ".png"
                        dst = os.path.join(idir, "第%02d幕_图%d%s" % (s.get("n", 0), i + 1, ext))
                        try:
                            shutil.copy2(src, dst)
                            stats["images"] += 1
                        except Exception as e:
                            stats["errors"].append(f"图片 第{s.get('n')}幕: {e}")

            # ② 单词卡
            for i, c in enumerate(proj.get("word_cards") or []):
                f = c.get("file")
                if not f:
                    continue
                src = os.path.join(img_dir, f)
                if os.path.isfile(src):
                    dst = os.path.join(wdir, "%02d_%s.jpg" % (i + 1, _safe_name(c.get("en") or f"word{i + 1}")))
                    try:
                        shutil.copy2(src, dst)
                        stats["cards"] += 1
                    except Exception as e:
                        stats["errors"].append(f"单词卡 {c.get('en')}: {e}")

            # ③ 视频（远端 URL 下载到本地；同幕多版本 _v2/_v3 顺延）
            seen = {}
            for v in proj.get("videos") or []:
                url = v.get("url")
                if not url or v.get("status") not in ("completed", "success", "done"):
                    continue
                try:
                    n = int(v.get("center") or ((v.get("scene_idxs") or [0])[0] + 1))
                except (TypeError, ValueError):
                    n = 0
                seen[n] = seen.get(n, 0) + 1
                suffix = "" if seen[n] == 1 else f"_v{seen[n]}"
                dst = os.path.join(vdir, "第%02d幕%s.mp4" % (n, suffix))
                try:
                    with urlopen(url, timeout=300) as r, open(dst, "wb") as fo:
                        while True:
                            chunk = r.read(1 << 20)
                            if not chunk:
                                break
                            fo.write(chunk)
                    stats["videos"] += 1
                except Exception as e:
                    stats["errors"].append(f"视频 第{n}幕: {e}")
                    try:
                        if os.path.exists(dst):
                            os.remove(dst)
                    except OSError:
                        pass

            # ④ 英文台词（附中文对照，方便剪字幕）
            lines = []
            for s in proj.get("scenes") or []:
                lines.append("【第%02d幕】" % s.get("n", 0))
                en = (s.get("text_en") or "").strip()
                zh = (s.get("text") or "").strip()
                if en:
                    lines.append(en)
                if zh:
                    lines.append(zh)
                lines.append("")
            with open(os.path.join(target, "英文台词.txt"), "w", encoding="utf-8-sig") as f:
                f.write("\n".join(lines))
            stats["lines"] = len([s for s in proj.get("scenes") or [] if (s.get("text_en") or "").strip()])

            # ⑤ 英文汇总（纯英文、按幕分段连读，方便配音/贴字幕）
            en_only = "\n\n".join((s.get("text_en") or "").strip()
                                  for s in proj.get("scenes") or [] if (s.get("text_en") or "").strip())
            with open(os.path.join(target, "英文汇总.txt"), "w", encoding="utf-8-sig") as f:
                f.write(en_only + "\n")

            # ⑤ 拼接配音 + 双语字幕（如有）
            vo = proj.get("voiceover") or {}
            if vo.get("file"):
                src = os.path.join(project_audio_dir(pid), vo["file"])
                if os.path.isfile(src):
                    ext = os.path.splitext(vo["file"])[1] or ".mp3"
                    try:
                        shutil.copy2(src, os.path.join(target, "配音" + ext))
                        stats["voice"] = 1
                    except Exception as e:
                        stats["errors"].append(f"配音: {e}")
            sub = (proj.get("subtitles") or {}).get("file")
            if sub:
                src = os.path.join(project_audio_dir(pid), sub)
                if os.path.isfile(src):
                    try:
                        shutil.copy2(src, os.path.join(target, "双语字幕.srt"))
                        stats["subs"] = 1
                    except Exception as e:
                        stats["errors"].append(f"字幕: {e}")

            proj["collect_path"] = target
            proj["collect_at"] = now()
            proj["updated_at"] = now()
            save_project(proj)
            return self._json(200, {"ok": True, "path": target, **stats})

        if head == "projects" and len(parts) == 3 and parts[2] == "story-pdf":
            # 生成故事 PDF（A4：标题 + 英文段落重点词高亮 + 重点词卡 + 重点插图），本地排版秒级完成
            pid = parts[1]
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")
            if not [s for s in proj.get("scenes") or [] if (s.get("text_en") or "").strip()]:
                return self._err(400, "还没有英语故事内容，请先生成英语版")
            fname = generate_story_pdf(proj)
            if not fname:
                return self._err(500, "PDF 生成失败，请重试")
            proj["story_pdf"] = {"file": fname, "updated_at": now()}
            proj["updated_at"] = now()
            save_project(proj)
            return self._json(200, {"ok": True, "file": fname})

        if head == "projects" and len(parts) == 3 and parts[2] == "voiceover":
            # 上传配音：支持二进制直传（推荐，走隧道不易超时）与 JSON base64 兼容
            import base64
            from urllib.parse import parse_qs, unquote
            pid = parts[1]
            qs = parse_qs(urlparse(self.path).query)
            name = unquote((qs.get("name") or ["voiceover.mp3"])[0])
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")
            ctype = (self.headers.get("Content-Type") or "").lower()
            if ctype.startswith("application/json"):
                body = self._body_json() or {}
                try:
                    raw = base64.b64decode(str(body.get("data") or ""))
                except Exception:
                    return self._err(400, "音频数据解码失败")
            else:
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0) or 0))
            if len(raw) < 1000:
                return self._err(400, "音频文件为空或没有收到数据")
            if len(raw) > 120 * 1024 * 1024:
                return self._err(400, "音频超过 120MB，请压缩后上传")
            m = re.search(r"\.(mp3|wav|m4a|aac|ogg|flac)$", name.lower())
            ext = ("." + m.group(1)) if m else ".mp3"
            adir = project_audio_dir(pid)
            fname = "voiceover_part_%d%s" % (int(time.time() * 1000), ext)
            with open(os.path.join(adir, fname), "wb") as f:
                f.write(raw)
            duration = _ffprobe_duration(os.path.join(adir, fname))
            parts_list = proj.setdefault("voiceover_files", [])
            parts_list.append({"file": fname, "name": name, "duration": round(duration, 2), "size": len(raw)})

            # 追加后自动拼接全部段落 → 合成一条完整配音
            old_m = (proj.get("voiceover") or {}).get("file")
            merged = "voiceover_merged_%d.mp3" % int(time.time() * 1000)
            mpath = os.path.join(adir, merged)
            ok_c, err_c = _concat_audio([os.path.join(adir, it["file"]) for it in parts_list], mpath)
            if not ok_c:
                parts_list.pop()  # 拼接失败不记录这一段
                save_project(proj)
                return self._err(500, "音频拼接失败：" + (err_c[:200] or "未知原因"))
            mdur = _ffprobe_duration(mpath)
            if old_m and old_m != merged and old_m.startswith("voiceover_merged"):
                try:
                    op = os.path.join(adir, old_m)
                    if os.path.isfile(op):
                        os.remove(op)
                except OSError:
                    pass
            proj["voiceover"] = {"file": merged, "name": "拼接配音（%d 段）" % len(parts_list),
                                 "duration": round(mdur, 2), "merged": True, "updated_at": now()}
            proj["updated_at"] = now()
            save_project(proj)
            return self._json(200, {"ok": True, "file": merged, "duration": round(mdur, 2),
                                    "parts": len(parts_list)})

        if head == "projects" and len(parts) == 4 and parts[2] == "voiceover" and parts[3] == "clear":
            # 清空全部配音分段（重新上传用）
            pid = parts[1]
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")
            adir = project_audio_dir(pid)
            removed = 0
            for it in proj.pop("voiceover_files", []) or []:
                f = it.get("file") if isinstance(it, dict) else None
                if f:
                    fp = os.path.join(adir, f)
                    if os.path.isfile(fp):
                        os.remove(fp)
                        removed += 1
            vo = proj.pop("voiceover", None)
            if vo and vo.get("file", "").startswith("voiceover_merged"):
                fp = os.path.join(adir, vo["file"])
                if os.path.isfile(fp):
                    os.remove(fp)
            save_project(proj)
            return self._json(200, {"ok": True, "removed": removed})

        if head == "projects" and len(parts) == 3 and parts[2] == "subtitles":
            # 依据配音时长 + 各幕台词占比，生成双语 SRT 字幕（英文+中文对照）
            pid = parts[1]
            body = self._body_json() or {}
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")
            vo = proj.get("voiceover") or {}
            if not vo.get("file"):
                return self._err(400, "请先上传配音音频")
            # 时长以服务端记录/ffprobe 探测为准（不信任客户端数值，保证与合成音频一致）
            total = float(vo.get("duration") or 0)
            if not total:
                total = _ffprobe_duration(os.path.join(project_audio_dir(pid), vo["file"]))
            if total <= 3:
                return self._err(400, "无法确定配音时长，请重新上传音频")
            entries, prev = [], None
            for s in proj.get("scenes") or []:
                en = (s.get("text_en") or "").strip()
                zh = (s.get("text") or "").strip()
                if not en and not zh:
                    continue
                if en and en == prev:
                    continue  # 相邻重复台词去重
                prev = en or zh
                entries.append((en, zh))
            if not entries:
                return self._err(400, "没有可用的台词，请先生成英语故事")

            # 按句子结束标点（.!?。！？）整句拆分：一条字幕一个完整句子，不做句中再切
            def _clean(x):
                # 只剥句首的引号（开引号），句尾的闭合引号保留（如 'Fire truck, let's go!'）
                return x.strip().lstrip("\"'“”‘’«»")

            def _zh_len(s):
                # 「字」按中文计：中文按汉字数；英文按折算汉字数（2 个英文字母 ≈ 1 个字）
                cn = sum(1 for ch in s if "\u4e00" <= ch <= "\u9fff")
                if cn:
                    return cn
                return (len(re.findall(r"[A-Za-z0-9]", s)) + 1) // 2

            def _split_short(text):
                if not text:
                    return []
                text = text.strip()
                # 第一层：按句子结束标点切出完整句子（句尾引号保留）
                parts = re.findall(
                    r"[^.!?\u3002\uff01\uff1f]+[.!?\u3002\uff01\uff1f]+[\"'\u201c\u201d\u2018\u2019\u00ab\u00bb]*",
                    text)
                tail = text[len("".join(parts)):].strip()
                if tail:
                    parts.append(tail)
                out = []
                for p in parts:
                    s = _clean(p)
                    if not s:
                        continue
                    # 第二层：超过 10 个字（按中文折算）的完整句子，再按逗号/冒号/分号拆分；短句整句保留
                    if _zh_len(s) > 10:
                        frags = re.findall(
                            r"[^,\uFF0C:\uFF1A;\uFF1B]+[,\uFF0C:\uFF1A;\uFF1B]+"
                            r"[\"'\u201c\u201d\u2018\u2019\u00ab\u00bb]*",
                            s)
                        ft = s[len("".join(frags)):].strip()
                        if ft:
                            frags.append(ft)
                        picked = [_clean(f) for f in frags if _clean(f)]
                        if picked:
                            out.extend(picked)
                            continue
                    out.append(s)
                return out

            def _pair_chunks(ens, zhs):
                # 英文短句逐条成行；中文短句按位置比例挂载，每句中文只挂一次，
                # 避免同一段台词在连续多条字幕里重复出现
                if len(ens) == len(zhs):
                    return list(zip(ens, zhs))
                n, m = len(ens), len(zhs)
                if m == 0:
                    return [(e, "") for e in ens]
                n_1 = max(1, n - 1)
                used = set()
                pairs = []
                for i, e in enumerate(ens):
                    j = round(min(i, n - 1) * (m - 1) / n_1)
                    if j not in used:
                        used.add(j)
                        pairs.append((e, zhs[j]))
                    else:
                        pairs.append((e, ""))
                return pairs

            chunks = []
            # —— 按英文短句出字幕：先切英文短句，再逐条翻译成中文（一一对应，不重复）——
            en_groups = []
            for en, zh in entries:
                ens = _split_short(en)
                if ens:
                    en_groups.append(ens)
            flat = [c for ens in en_groups for c in ens]
            zh_trans = translate_chunks_to_zh(flat) if flat else None
            if zh_trans and len(zh_trans) == len(flat):
                chunks = list(zip(flat, zh_trans))
            else:
                # 翻译失败回退：按位置比例挂载原文中文（每句只挂一次）
                for en, zh in entries:
                    ens = _split_short(en)
                    zhs = _split_short(zh) if zh else []
                    chunks.extend(_pair_chunks(ens, zhs))
            if not chunks:
                return self._err(400, "没有可用的台词，请先生成英语故事")
            weights = [max(6, len(en or zh)) for en, zh in chunks]
            total_w = float(sum(weights))

            def ts(sec):
                ms = int(round(sec * 1000))
                h, ms2 = divmod(ms, 3600000)
                mnt, ms2 = divmod(ms2, 60000)
                sec2, ms3 = divmod(ms2, 1000)
                return "%02d:%02d:%02d,%03d" % (h, mnt, sec2, ms3)

            cur, srt, idx = 0.0, [], 1
            for (en, zh), wt in zip(chunks, weights):
                dur = total * wt / total_w
                # 英文行在上、中文行在下；两行相同（如带读幕）时只显示一行
                body = en if zh == en else "%s\n%s" % (en, zh)
                srt.append("%d\n%s --> %s\n%s\n" % (idx, ts(cur), ts(min(cur + dur, total)), body))
                idx += 1
                cur += dur
            content = "\ufeff" + "\n".join(srt)
            fname = "subtitles_%d.srt" % int(time.time())
            with open(os.path.join(project_audio_dir(pid), fname), "w", encoding="utf-8") as f:
                f.write(content)
            old_s = (proj.get("subtitles") or {}).get("file")
            if old_s and old_s != fname:
                try:
                    osp = os.path.join(project_audio_dir(pid), old_s)
                    if os.path.isfile(osp):
                        os.remove(osp)
                except OSError:
                    pass
            proj["subtitles"] = {"file": fname, "lines": len(chunks), "duration": round(total, 2),
                                 "updated_at": now()}
            save_project(proj)
            return self._json(200, {"ok": True, "file": fname, "lines": len(chunks)})

        if head == "projects" and len(parts) == 4 and parts[2] == "scenes" and parts[3] == "remove-photo":
            # 删除某幕的一张照片（记录 + 本地文件）；已生成的视频不受影响
            pid = parts[1]
            body = self._body_json() or {}
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")
            n = int(body.get("n", 0) or 0)
            try:
                photo_idx = int(body.get("photo_idx") or 0)
            except (TypeError, ValueError):
                return self._err(400, "photo_idx 无效")
            scene_idx = n - 1
            scenes = proj.get("scenes") or []
            if scene_idx < 0 or scene_idx >= len(scenes):
                return self._err(400, f"场景序号 {n} 无效")
            scene = scenes[scene_idx]
            photos = scene_photos(scene)
            if photo_idx < 0 or photo_idx >= len(photos):
                return self._err(400, f"照片序号 {photo_idx + 1} 无效")
            removed = photos.pop(photo_idx)
            scene["photos"] = photos
            # 删除本地文件（尽力而为）
            f = removed.get("file")
            if f:
                try:
                    fp = os.path.join(project_images_dir(proj["id"]), f)
                    if os.path.exists(fp):
                        os.remove(fp)
                except OSError:
                    pass
            # 同步兼容字段：删除后第一张（或没有图）更新 img_url/file
            if scene.get("img_url") == removed.get("img_url"):
                first = photos[0] if photos else {}
                scene["img_url"] = first.get("img_url")
                scene["file"] = first.get("file")
                scene["prompt_en"] = first.get("prompt_en")
                scene["updated_at"] = first.get("updated_at")
                if not photos:
                    for k in ("img_url", "file", "prompt_en", "end_img_url", "end_file",
                              "end_prompt_en", "end_updated_at", "updated_at"):
                        scene.pop(k, None)
            proj["updated_at"] = now()
            save_project(proj)
            return self._ok({"ok": True, "scene": scene})

        if head == "projects" and len(parts) == 4 and parts[2] == "scenes" and parts[3] == "move-photo":
            # 调整某幕照片的顺序（相邻交换）；第 1 张 = 默认照片/起始帧
            pid = parts[1]
            body = self._body_json() or {}
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")
            n = int(body.get("n", 0) or 0)
            try:
                photo_idx = int(body.get("photo_idx") or 0)
                direction = int(body.get("direction") or 0)
            except (TypeError, ValueError):
                return self._err(400, "参数无效")
            scene_idx = n - 1
            scenes = proj.get("scenes") or []
            if scene_idx < 0 or scene_idx >= len(scenes):
                return self._err(400, f"场景序号 {n} 无效")
            scene = scenes[scene_idx]
            photos = scene_photos(scene)
            if photo_idx < 0 or photo_idx >= len(photos):
                return self._err(400, f"照片序号 {photo_idx + 1} 无效")
            if body.get("to") is not None:
                # 拖拽排序：直接把 from 位置的照片移动到 to 位置
                try:
                    to = int(body.get("to"))
                except (TypeError, ValueError):
                    return self._err(400, "参数无效")
                if not (0 <= to < len(photos)):
                    return self._err(400, f"目标位置 {to + 1} 无效")
                ph = photos.pop(photo_idx)
                photos.insert(to, ph)
            else:
                j = photo_idx + direction
                if j < 0 or j >= len(photos):
                    return self._err(400, "已经到顺序边界")
                photos[photo_idx], photos[j] = photos[j], photos[photo_idx]
            scene["photos"] = photos
            # 同步兼容字段：第一张 = 默认照片
            first = photos[0]
            scene["img_url"] = first.get("img_url")
            scene["file"] = first.get("file")
            scene["prompt_en"] = first.get("prompt_en")
            scene["updated_at"] = first.get("updated_at")
            proj["updated_at"] = now()
            save_project(proj)
            return self._ok({"ok": True, "scene": scene})

        if head == "projects" and len(parts) == 4 and parts[2] == "scenes" and parts[3] == "split":
            # 切分一幕台词：原幕保留前半段，后半段成为新的一幕（插入在其后，后续幕顺延）
            pid = parts[1]
            body = self._body_json() or {}
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")
            n = int(body.get("n", 0) or 0)
            first = (body.get("first") or "").strip()
            second = (body.get("second") or "").strip()
            scene_idx = n - 1
            scenes = proj.get("scenes") or []
            if scene_idx < 0 or scene_idx >= len(scenes):
                return self._err(400, f"场景序号 {n} 无效")
            if not first or not second:
                return self._err(400, "切分后的前后两段台词都要填写")
            scene = scenes[scene_idx]
            if first == scene.get("text") or second == scene.get("text"):
                return self._err(400, "切分后两段不能与原文相同，请把台词分成两段")
            # LLM 为两段各自的画面重新设计提示词（不沿用原画面）；失败则用台词构建全新提示词
            comp = split_scene_completion(scene.get("text", ""), scene.get("text_en", ""), first, second,
                                          ensure_character(proj) or "")
            old_text_en = scene.get("text_en", "")
            first_en = (comp or {}).get("first_en") or old_text_en
            first_prompt = (comp or {}).get("first_prompt_en") or fallback_prompt_from_text(first_en)
            second_en = (comp or {}).get("second_en") or old_text_en
            second_prompt = (comp or {}).get("second_prompt_en") or fallback_prompt_from_text(second_en)
            # 原幕：保留前半段（图片不变，提示词更新为前半段的画面）
            scene["text"] = first
            scene["text_en"] = first_en
            scene["prompt_en"] = first_prompt
            scene.pop("scene_subject", None)  # 台词变了，缓存判定作废，下次生成重新判定
            scene.pop("with_character", None)
            # 新的一幕（图片由用户之后生成）
            new_scene = {
                "n": n + 1,
                "text": second,
                "text_en": second_en,
                "prompt_en": second_prompt,
                "no_protagonist": bool((comp or {}).get("second_no")),
                "img_url": None, "file": None, "updated_at": None,
                "photos": [],
            }
            # 后续幕号 +1，后续视频记录 center / scene_idxs 同步顺延
            for s in scenes[scene_idx + 1:]:
                s["n"] += 1
            for v in proj.get("videos") or []:
                if v.get("center") and v["center"] > n:
                    v["center"] += 1
                v["scene_idxs"] = [j + 1 if j > scene_idx else j for j in (v.get("scene_idxs") or [])]
            scenes.insert(scene_idx + 1, new_scene)
            proj["scenes"] = scenes
            proj["updated_at"] = now()
            save_project(proj)
            return self._ok({"ok": True, "scene": scene, "new_scene": new_scene})

        if head == "projects" and len(parts) == 4 and parts[2] == "scenes" and parts[3] == "pick":
            # 切换某幕某张图的「选用」状态：两张都选 → 视频用首尾帧；只选一张 → 单图生成
            pid = parts[1]
            body = self._body_json() or {}
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")
            n = body.get("n", 0)
            frame = (body.get("frame") or "start") if body.get("frame") in ("start", "end") else "start"
            picked = bool(body.get("picked"))
            scene_idx = n - 1
            if scene_idx < 0 or scene_idx >= len(proj.get("scenes") or []):
                return self._err(400, f"场景序号 {n} 无效")
            scene = proj["scenes"][scene_idx]
            if frame == "end" and not scene.get("end_img_url"):
                return self._err(400, "该幕还没有结束图，请先生成")
            if frame == "start" and not scene.get("img_url"):
                return self._err(400, "该幕还没有开始图，请先生成")
            scene.setdefault("picked", {})[frame] = picked
            # 两张都取消时拒绝（视频至少需要一个帧）
            if not scene["picked"].get("start", True) and not scene["picked"].get("end", True):
                return self._err(400, "至少选一张图，视频才能生成")
            proj["updated_at"] = now()
            save_project(proj)
            return self._ok({"ok": True, "scene": scene})

        if head == "projects" and len(parts) == 4 and parts[2] == "images" and parts[3] == "confirm":
            # 确认图片（流程闸门）：校验每幕双图齐全并记录确认时间。
            # 视频用哪些帧由每张图的「选用」状态决定（scenes/pick 接口切换）。
            pid = parts[1]
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")
            scenes = proj.get("scenes") or []
            not_ready = [s.get("n") for s in scenes if not scene_photos(s)]
            if not_ready:
                return self._err(400, "以下幕还没有照片，无法确认: " + ", ".join(str(n) for n in not_ready))
            proj["images_confirmed_at"] = now()
            proj["updated_at"] = now()
            save_project(proj)
            return self._ok({"ok": True, "confirmed_at": proj["images_confirmed_at"]})

        if head == "projects" and len(parts) == 4 and parts[2] == "videos" and parts[3] == "batch":
            pid = parts[1]
            body = self._body_json() or {}
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")
            active = [v for v in proj.get("videos") or [] if v.get("status") in ACTIVE_STATUS]
            if active or pid in _VIDEO_WORKERS:
                return self._err(400, "已有视频任务在生成中，请稍候")
            scenes = proj.get("scenes") or []
            missing = []
            for i, s in enumerate(scenes):
                if not scene_photos(s):
                    continue  # 该幕还没有照片，先补图再生成视频
                c = i + 1
                recs = [v for v in proj.get("videos") or [] if v.get("center") == c]
                # 需要生成：该幕没有任何已完成视频（多版本一律保留，已有完成的幕不再补）
                if not any(v.get("status") in ("completed", "succeeded", "done", "success") for v in recs):
                    missing.append(i)
            if not missing:
                return self._ok({"queued": 0, "message": "所有场景的视频都已生成"})
            try:
                seconds_val = max(4, min(12, int(body.get("seconds") or 7)))
            except (TypeError, ValueError):
                seconds_val = 7
            prompts = body.get("prompts") or {}
            pics = body.get("pics") or {}  # {scene_idx: [photo idxs]}，缺省用第 1 张
            secs_map = body.get("secs") or {}  # {scene_idx 或 幕号: 秒数}，每幕可单独指定时长
            for i in missing:
                c = i + 1
                # 每幕可单独选时长（未单独设置的用默认值）
                try:
                    sv = int(secs_map.get(str(i)) or secs_map.get(str(c)) or seconds_val)
                except (TypeError, ValueError):
                    sv = seconds_val
                sv = max(4, min(12, sv))
                frames = seconds_to_frames(sv)
            for i in missing:
                c = i + 1
                # 每幕只保留一个视频：该幕旧记录一并清掉，新生成直接替换
                proj["videos"] = [v for v in proj.get("videos") or []
                                  if v.get("center") != c]
                idxs = parse_photo_idxs(pics.get(str(i)) or pics.get(str(c)))
                if idxs is None:
                    # 缺省按照片顺序取首尾帧：1 张=单图动态化，2 张以上=第 1 张+最后 1 张
                    ps = scene_photos(scenes[i])
                    idxs = [0, len(ps) - 1] if len(ps) >= 2 else [0]
                scenes[i]["video_picks"] = idxs  # 记录选用顺序，弹窗下次预选
                img_urls = pick_photo_urls(scenes[i], idxs)
                if not img_urls:
                    img_urls = pick_photo_urls(scenes[i], [0])
                # 首尾帧模式：两张图各自画面描述交给 AI 生成"自然过渡"提示词（无关键词也能描述过渡）
                batch_kw = (prompts.get(str(i)) or prompts.get(str(c)) or "").strip()
                phs2 = scene_photos(scenes[i])
                frames_desc = None
                if len(idxs) == 2:
                    da = (phs2[idxs[0]].get("prompt_en") or "") if idxs[0] < len(phs2) else ""
                    db = (phs2[idxs[1]].get("prompt_en") or "") if idxs[1] < len(phs2) else ""
                    if da and db:
                        frames_desc = (da, db)
                # 每幕统一走融合：单图=台词+对话口型；双图=首尾帧过渡；用户关键词优先融入
                rec_prompt = video_fuse_prompt(batch_kw,
                                               scenes[i].get("text_en"), scenes[i].get("text"),
                                               base=VIDEO_PROMPT_TPL, frames=frames_desc,
                                               dialogue_line=extract_dialogue(scenes[i].get("text")))
                proj.setdefault("videos", []).append({
                    "task": None,
                    "created_at": now(),
                    "scene_idxs": [i],
                    "center": c,
                    "img_urls": img_urls,
                    "prompt": rec_prompt,
                    "seconds": sv,
                    "num_frames": frames,
                    "frame_rate": VIDEO_BATCH_FPS,
                    "status": "queued",
                    "progress": 0,
                    "url": None,
                    "error": None,
                    "confirmed": False,
                    "last_poll": now(),
                })
            proj["updated_at"] = now()
            save_project(proj)
            _start_worker(pid)
            return self._ok({"queued": len(missing)})

        if head == "projects" and len(parts) == 4 and parts[2] == "videos" and parts[3] == "regen":
            # 单幕重新生成：不删除旧版本，追加一条新视频记录供挑选
            pid = parts[1]
            body = self._body_json() or {}
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")
            n = body.get("n", 0)
            i = n - 1
            scenes = proj.get("scenes") or []
            if i < 0 or i >= len(scenes):
                return self._err(400, f"场景序号 {n} 无效")
            if not scenes[i].get("img_url"):
                return self._err(400, "该幕还没有图片，请先生成图片")
            videos = proj.setdefault("videos", [])  # 注意：不能用 or []，空列表时 append 会丢
            if any(v.get("center") == n and v.get("status") in ACTIVE_STATUS for v in videos):
                return self._err(400, "该幕已有视频在生成中，请稍候")
            try:
                seconds_val = max(4, min(12, int(body.get("seconds") or 7)))
            except (TypeError, ValueError):
                seconds_val = 7
            frames = seconds_to_frames(seconds_val)
            idxs = parse_photo_idxs(body.get("photo_idxs"))
            if idxs is None:
                ps = scene_photos(scenes[i])
                idxs = [0, len(ps) - 1] if len(ps) >= 2 else [0]
            scenes[i]["video_picks"] = idxs  # 记录选用顺序，弹窗下次预选
            img_urls = pick_photo_urls(scenes[i], idxs)
            if not img_urls:
                img_urls = pick_photo_urls(scenes[i], [0])
            # 首尾帧模式：把两张图各自的画面描述交给 AI 生成"自然过渡"的提示词
            frames = None
            if len(idxs) == 2:
                phs = scene_photos(scenes[i])
                da = (phs[idxs[0]].get("prompt_en") or "") if idxs[0] < len(phs) else ""
                db = (phs[idxs[1]].get("prompt_en") or "") if idxs[1] < len(phs) else ""
                if da and db:
                    frames = (da, db)
            fused = video_fuse_prompt((body.get("prompt") or "").strip(),
                                      scenes[i].get("text_en"), scenes[i].get("text"),
                                      base=VIDEO_PROMPT_TPL, frames=frames,
                                      dialogue_line=extract_dialogue(scenes[i].get("text")))
            # 替换模式：清掉该幕全部旧版本（每幕只保留一个视频，重新生成直接替换）
            videos[:] = [v for v in videos if v.get("center") != n]
            videos.append({
                "task": None,
                "created_at": now(),
                "scene_idxs": [i],
                "center": n,
                "img_urls": img_urls,
                "prompt": fused,
                "seconds": seconds_val,
                "num_frames": frames,
                "frame_rate": VIDEO_BATCH_FPS,
                "status": "queued",
                "progress": 0,
                "url": None,
                "error": None,
                "last_poll": now(),
            })
            proj["updated_at"] = now()
            save_project(proj)
            _start_worker(pid)
            return self._ok({"queued": 1})

        if head == "projects" and len(parts) == 4 and parts[2] == "videos" and parts[3] == "replace":
            # 覆盖某一版本：按 task 定位旧记录，换成新任务（同样的记录位，不新增版本）
            pid = parts[1]
            body = self._body_json() or {}
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")
            task = (body or {}).get("task")
            if not task:
                return self._err(400, "缺少要覆盖的视频任务 ID")
            rec = next((v for v in proj.get("videos") or [] if v.get("task") == task), None)
            if not rec:
                return self._err(404, "找不到该视频记录")
            if rec.get("status") in ACTIVE_STATUS:
                return self._err(400, "该视频还在生成中，完成后才能覆盖")
            try:
                seconds_val = max(4, min(12, int(body.get("seconds") or 7)))
            except (TypeError, ValueError):
                seconds_val = 7
            frames = seconds_to_frames(seconds_val)
            rec["task"] = None
            rec["status"] = "queued"
            rec["progress"] = 0
            rec["url"] = None
            rec["error"] = None
            rec.pop("confirmed", None)
            s = proj["scenes"][rec.get("center", 1) - 1] if proj.get("scenes") else None
            idxs = parse_photo_idxs(body.get("photo_idxs"))
            phs = scene_photos(s) if s is not None else []
            if s is not None:
                if idxs is None:
                    idxs = [0, len(phs) - 1] if len(phs) >= 2 else [0]
                s["video_picks"] = idxs  # 记录选用顺序，弹窗下次预选
            frames_desc = None
            if s is not None and len(idxs or []) == 2:
                da = (phs[idxs[0]].get("prompt_en") or "") if idxs[0] < len(phs) else ""
                db = (phs[idxs[1]].get("prompt_en") or "") if idxs[1] < len(phs) else ""
                if da and db:
                    frames_desc = (da, db)
            rec["prompt"] = video_fuse_prompt((body.get("prompt") or "").strip(),
                                              (s or {}).get("text_en") if s else "",
                                              (s or {}).get("text") if s else "",
                                              base=rec.get("prompt") or VIDEO_PROMPT_TPL,
                                              frames=frames_desc,
                                              dialogue_line=extract_dialogue((s or {}).get("text")))
            rec["seconds"] = seconds_val
            rec["num_frames"] = frames
            if s is not None:
                img_urls = pick_photo_urls(s, idxs)
                if img_urls:
                    rec["img_urls"] = img_urls
            rec["frame_rate"] = VIDEO_BATCH_FPS
            rec["last_poll"] = now()
            proj["updated_at"] = now()
            save_project(proj)
            _start_worker(pid)
            return self._ok({"queued": 1})

        if head == "projects" and len(parts) == 4 and parts[2] == "videos" and parts[3] == "remove":
            # 删除某一视频版本（生成中/等待中的可以删，后台任务会自动跳过）
            pid = parts[1]
            body = self._body_json() or {}
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")
            task = (body or {}).get("task")
            if not task:
                return self._err(400, "缺少视频任务 ID")
            videos = proj.get("videos") or []
            rec = next((v for v in videos if v.get("task") == task), None)
            if not rec:
                # 记录已不存在（重复点击/多标签页/后台已替换）→ 删除目标已达成，幂等返回成功
                return self._ok({"ok": True, "already_gone": True})
            proj["videos"] = [v for v in videos if v.get("task") != task]
            proj["updated_at"] = now()
            save_project(proj)
            return self._ok({"ok": True})

        if head == "projects" and len(parts) == 4 and parts[2] == "videos" and parts[3] == "reset":
            # 重置视频：清空所有视频记录，回到「图片确认 → 生成视频」阶段
            pid = parts[1]
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")
            proj["videos"] = []
            proj["updated_at"] = now()
            save_project(proj)
            return self._ok({"reset": True})

        if head == "projects" and len(parts) >= 3 and parts[2] == "video":
            pid = parts[1]
            body = self._body_json()
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")

            scene_idxs = body.get("scene_idxs", [])
            num_frames = body.get("num_frames", 121)
            frame_rate = body.get("frame_rate", 24)
            if not scene_idxs:
                return self._err(400, "请选择场景")

            # Collect image URLs
            image_urls = []
            for idx in scene_idxs:
                if 0 <= idx < len(proj["scenes"]):
                    s = proj["scenes"][idx]
                    if s.get("img_url"):
                        image_urls.append(s["img_url"])

            if not image_urls:
                return self._err(400, "所选场景还没有生成图片")

            # 改为入队由后台线程提交（全局 32s 限速，避免 429 全挂）
            video_rec = {
                "task": None,
                "created_at": now(),
                "scene_idxs": scene_idxs,
                "center": body.get("center"),
                "img_urls": body.get("img_urls") or [],
                "num_frames": num_frames,
                "frame_rate": frame_rate,
                "status": "queued",
                "progress": 0,
                "url": None,
                "error": None,
                "last_poll": now(),
            }
            proj.setdefault("videos", []).append(video_rec)
            proj["updated_at"] = now()
            save_project(proj)
            _start_worker(pid)

            return self._json(200, {"ok": True, "queued": 1})

        if head == "projects" and len(parts) == 3 and parts[2] == "word-images":
            pid = parts[1]
            body = self._body_json() or {}
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")
            words = proj.get("words") or []
            if not words:
                return self._err(400, "项目还没有核心单词")
            idx = body.get("idx")
            instruction = (body.get("instruction") or "").strip()
            if idx is None:
                if instruction:
                    return self._err(400, "修改生成请指定单词序号 idx")
                cards = proj.get("word_cards") or []
                todo = [i for i in range(len(words)) if i >= len(cards) or not cards[i].get("img_url")]
            else:
                try:
                    idx = int(idx)
                except (TypeError, ValueError):
                    return self._err(400, "idx 无效")
                if idx < 0 or idx >= len(words):
                    return self._err(400, f"单词序号 {idx + 1} 无效")
                todo = [idx]
            if not todo:
                return self._ok({"generated": 0, "message": "单词图片都已生成"})
            for i in todo:
                if instruction:
                    cards = proj.get("word_cards") or []
                    old = ""
                    if i < len(cards) and isinstance(cards[i], dict):
                        old = cards[i].get("prompt_en") or ""
                    new_prompt = rewrite_prompt(old or word_image_prompt(words[i]), instruction)
                    if not new_prompt:
                        return self._err(500, "提示词改写失败，请重试")
                    err = self._save_word_image(proj, i, new_prompt)
                else:
                    err = self._save_word_image(proj, i)
                if err:
                    return self._err(500, err)
            def _m(fresh):
                fresh["word_cards"] = proj.get("word_cards") or fresh.get("word_cards")
            self._merge_save(pid, _m)
            return self._json(200, {"ok": True, "generated": len(todo), "word_cards": proj.get("word_cards", [])})

        return self._err(404, "not found")

    # ---- API DELETE ----
    def _api_delete(self, parts, query):
        with _MUTEX:
            return self._api_delete_locked(parts, query)

    def _api_delete_locked(self, parts, query):
        if not parts:
            return self._err(404, "not found")
        if parts[0] == "projects" and len(parts) >= 2:
            pid = parts[1]
            proj = get_project(pid)
            if not proj:
                return self._err(404, "项目不存在")

            if len(parts) == 3 and parts[2] == "character-ref":
                # 删除某角色的形象参考图（记录 + 本地文件）；已生成的场景图/视频不受影响，
                # 之后该角色的画面生成将回到纯提示词模式（无 reference 引用）
                body = self._body_json() or {}
                key = (body.get("key") or "protagonist").strip() or "protagonist"
                if key != "protagonist":
                    key = character_key("other", key)
                refs = proj.get("character_refs")
                if not isinstance(refs, dict):
                    refs = {}
                    proj["character_refs"] = refs
                cref = refs.pop(key, None) or {}
                f = cref.get("file")
                if f:
                    try:
                        for fp in (os.path.join(project_images_dir(proj["id"]), f),
                                   os.path.join(project_images_dir(proj["id"]), os.path.splitext(f)[0] + "_t.jpg")):
                            if os.path.exists(fp):
                                os.remove(fp)
                    except OSError:
                        pass
                proj["updated_at"] = now()
                save_project(proj)
                return self._ok({"deleted": key})

            # Delete project file
            p = project_path(pid)
            if p:
                os.remove(p)
            # Delete images folder
            img_dir = safe_join(IMAGES_DIR, pid)
            if img_dir and os.path.isdir(img_dir):
                import shutil
                shutil.rmtree(img_dir)
            return self._ok({"deleted": pid})
        return self._err(404, "not found")

    # ---- 音频/字幕 serving ----
    def _api_audio(self, query):
        if not self._authed():
            return self._err(401, "需要访问口令")
        pid = query.get("project", "")
        file = query.get("file", "")
        if not pid or not file:
            return self._err(400, "project and file required")
        adir = project_audio_dir(pid)
        p = safe_join(adir, file)
        if not p or not os.path.isfile(p):
            return self._err(404, "not found")
        ext = file.lower().rsplit(".", 1)[-1]
        ctype = {"mp3": "audio/mpeg", "wav": "audio/wav", "m4a": "audio/mp4", "aac": "audio/aac",
                 "ogg": "audio/ogg", "flac": "audio/flac", "srt": "text/plain; charset=utf-8",
                 }.get(ext, "application/octet-stream")
        data = open(p, "rb").read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        if query.get("download") == "1":
            safe_name = file.replace('"', "")
            self.send_header("Content-Disposition", 'attachment; filename="%s"' % safe_name)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    # ---- IMG serving ----
    def _api_img(self, query):
        pid = query.get("project", "")
        file = query.get("file", "")
        if not pid or not file:
            return self._err(400, "project and file required")
        img_dir = safe_join(IMAGES_DIR, pid)
        if not img_dir:
            return self._err(404, "not found")
        p = safe_join(img_dir, file)
        if not p or not os.path.isfile(p):
            return self._err(404, "not found")
        if query.get("thumb") == "1":
            # 缩略图：文件名 stem_t.jpg；没生成过就惰性生成（失败回退原图）
            tp = os.path.splitext(p)[0] + "_t.jpg"
            if not os.path.isfile(tp):
                make_thumbnail(p, tp)
            if os.path.isfile(tp):
                p = tp
        ctype = mimetypes.guess_type(p)[0] or "image/png"
        with open(p, "rb") as f:
            data = f.read()
        self._send(200, data, ctype, {"Cache-Control": "no-cache"})


def main():
    parser = argparse.ArgumentParser(description="英语故事动画工坊")
    parser.add_argument("--port", type=int, default=8081, help="端口 (默认 8081)")
    parser.add_argument("--token", default="", help="访问口令（可选）")
    args = parser.parse_args()
    # 启动时补录历史项目的核心单词到单词库（幂等）
    try:
        sync_wordbank_from_projects()
        print(f"📚 单词库已同步")
    except Exception as e:
        print(f"[wordbank] 同步失败: {e}")
    # [诊断] 每 3 分钟自动转储所有线程堆栈（定位 worker 卡点）
    try:
        import faulthandler
        f_st = open(os.path.join(DATA_DIR, "stacks.log"), "w")
        faulthandler.dump_traceback_later(180, repeat=True, file=f_st)
    except Exception:
        pass
    # 恢复中断的批量视频任务（重启前未提交完的 queued 记录）
    try:
        for fn in os.listdir(DATA_DIR):
            if not fn.endswith(".json") or fn in ("wordlist.json", "wordbank.json"):
                continue
            d = read_json(os.path.join(DATA_DIR, fn))
            if not d or d.get("id") != fn[:-5]:
                continue
            videos = d.get("videos") or []
            # 崩溃时可能残留 submitting 占位，恢复为 queued
            if any(v.get("status") == "submitting" for v in videos):
                changed = False
                for v in videos:
                    if v.get("status") == "submitting":
                        v["status"] = "queued"
                        changed = True
                if changed:
                    save_project(d)
            if any(v.get("status") == "queued" and not v.get("task") for v in videos):
                _start_worker(d["id"])
                print(f"  ↻ 恢复视频任务: {d.get('title', d['id'])}")
    except Exception as e:
        print(f"[video resume] 恢复失败: {e}")

    # 后台轮询线程：页面关闭时也持续推进视频任务状态
    threading.Thread(target=_video_poll_loop, daemon=True).start()

    Handler.TOKEN = args.token
    addr = ("0.0.0.0", args.port)
    server = ThreadingHTTPServer(addr, Handler)
    print(f"🎬 英语故事动画工坊 → http://localhost:{args.port}")
    if args.token:
        print(f"🔐 访问口令: {args.token}")
    print("按 Ctrl+C 停止")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
        server.server_close()

if __name__ == "__main__":
    main()