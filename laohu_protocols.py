"""laohu 新协议的参数组合校验与 MiniMax V2 请求编码。"""
from copy import deepcopy
import json
from urllib.parse import urlsplit
import re


SEEDANCE_25_MODELS = {
    f"seedance-2.5-{region}{edition}-{mode}"
    for region in ("", "global-")
    for edition in ("standard", "flash")
    for mode in ("t2v", "i2v", "multi")
}
MINIMAX_WORKFLOW_MODELS = {
    "minimax-h3-comfyui-" + variant + suffix
    for variant in ("max-10020", "max-10021", "charswap", "digital-human")
    for suffix in ("", "-token")
} | {"minimax-h3-comfyui-wuxi", "minimax-h3-comfyui-wenxi"}
MUSIC_AVATAR_V4 = "rh-ai-2119720152632049665"
HEYGEN_AVATAR_MODELS = {"heygen-avatar-6", "heygen-avatar-6-turbo"}
MAGI_VIDEO_MODELS = {"magi-2", "magi-2-global"}
VIVIX_VIDEO_MODELS = {"vivix-w1.2-global" + suffix for suffix in ("", "-fast", "-ultrafast", "-auto")}
PIXVERSE_MAX_MODELS = {f"pixverse-v6-max-{region}{mode}" for region in ("", "global-") for mode in ("t2v", "i2v")}
H3_REFERENCE_WORKFLOWS = {f"minimax-h3-comfyui-{variant}" for variant in ("wuxia-1440p", "ref-768p", "turbo-1mp")}
COMFY_VIDEO_UPSCALERS = {"comfyui-flashvsr-plus-2k", "comfyui-relayvsr-x2"}
AUTO_MODE_VIDEO_MODELS = MAGI_VIDEO_MODELS | VIVIX_VIDEO_MODELS
HAPPYWAN_MODELS = {
    f"happywan-{region}{edition}-{mode}"
    for region in ("", "global-")
    for edition in ("standard", "prime")
    for mode in ("t2v", "i2v", "r2v")
}
SEEDANCE_26_MODELS = {
    f"seedance-2.6-{edition}-{mode}"
    for edition in ("standard", "global-standard", "flash")
    for mode in ("t2v", "i2v", "multi")
} | {"seedance-2.6-lowprice", "seedance-2.6-flash-lowprice"}
KLING_45_MODELS = {"kling-v4.5-preview-t2v", "kling-v4.5-preview-i2v"}
FRAME_VIDEO_MODELS = HAPPYWAN_MODELS | SEEDANCE_26_MODELS | KLING_45_MODELS
KLING_DRAFT = "kling-v4.5-preview-draft-to-video"
SUBTITLE_ERASE = "volc-subtitle-erase"
REFERENCE_GENERATORS = SEEDANCE_26_MODELS | KLING_45_MODELS | {"pixverse-v7", "magi-2-per-task", "laohu-video-muse2"}
TRANSCRIPTION_MODELS = {"whisper-1", "stepfun/stepaudio-3-asr-max", "voxtral-mini-transcribe-3.1", "voxtral-small-transcribe-3.1"}
DECEMBER_VIDEO_GENERATORS = REFERENCE_GENERATORS | AUTO_MODE_VIDEO_MODELS | PIXVERSE_MAX_MODELS | H3_REFERENCE_WORKFLOWS | HAPPYWAN_MODELS
DECEMBER_VIDEO_MODELS = DECEMBER_VIDEO_GENERATORS | COMFY_VIDEO_UPSCALERS | {KLING_DRAFT, SUBTITLE_ERASE}
NATIVE_REFERENCE_VIDEO_MODELS = DECEMBER_VIDEO_GENERATORS | MINIMAX_WORKFLOW_MODELS | {"minimax-h3-comfyui-max"}
NANO_BANANA_3_MODELS = {"laohu-image-nb-3", "laohu-image-nb-3-lowprice"}
NANO_BANANA_3_LAYERS = {"laohu-image-nb-3-layer-decomposition", "laohu-image-nb-3-layer-decomposition-lowprice"}
DECEMBER_IMAGE_MODELS = NANO_BANANA_3_MODELS | NANO_BANANA_3_LAYERS | {
    "comfyui-wonder-3.5", "comfyui-moss-portrait", "laohu-image-muse2", "laohu-ideogram-4.6",
    "Anima-base-t2i", "Anima-v1-t2i", "moss-image", "moss-image-jc", "recraft-v2", "qwen-image-global-2.1",
    "flux-3.1-image", "ideogram-v4.6", "ideogram-v4.6-edit",
    "comfyui-ben3-background-removal", "comfyui-rmbg3-background-removal",
    "comfyui-kandinsky-imagesr-2",
}


def nano_layer_urls(raw):
    """The singular image_url repeats the background. Use the ordered list only."""
    for _ in range(6):
        if not isinstance(raw, dict):
            break
        urls = raw.get("image_urls")
        layers = raw.get("layers")
        if not urls and isinstance(layers, list) and all(
            isinstance(item, dict) and type(item.get("zindex")) is int for item in layers
        ):
            ordered = sorted(layers, key=lambda layer: layer["zindex"])
            if [item["zindex"] for item in ordered] == list(range(len(ordered))):
                urls = [item.get("url") for item in ordered]
        if isinstance(urls, list) and 3 <= len(urls) <= 6 and all(
            isinstance(url, str) and url.startswith(("https://", "http://")) for url in urls
        ):
            return urls
        raw = raw.get("content") or raw.get("data") or raw.get("result")
    return []


def layer_descriptions(value):
    rows = value.strip().splitlines() if isinstance(value, str) else value
    if not isinstance(rows, list) or not 3 <= len(rows) <= 6 or any(
        not isinstance(line, str) or not 1 <= len(line.strip()) <= 500 for line in rows
    ):
        raise ValueError("请按从下到上的顺序填写 3–6 条图层描述，第一条为背景，每条 1–500 字")
    return [line.strip() for line in rows]


def validate_december_image(model, parameters, counts):
    if model in NANO_BANANA_3_LAYERS:
        if counts.get("image") != 1:
            raise ValueError("Nano Banana 3 图层拆分需要且只能连接一张原图")
        fields = parameters.get("metadata", parameters)
        if fields.get("layers"):
            rows = layer_descriptions(fields["layers"])
            if fields.get("num_layers") not in (None, "") and int(fields["num_layers"]) != len(rows):
                raise ValueError("图层数与描述条数不一致，请包含背景层")

    if model in {"ideogram-v4.6", "ideogram-v4.6-edit"}:
        if parameters.get("quality") == "very_low" and parameters.get("resolution") == "4k":
            raise ValueError("Ideogram 的 very_low 质量仅支持 1k 或 2k")
    if model == "ideogram-v4.6-edit" and parameters.get("mask_url"):
        mask = urlsplit(str(parameters["mask_url"]))
        if mask.scheme not in {"http", "https"} or not mask.hostname:
            raise ValueError("Ideogram 蒙版需要可访问的图片 URL")
        if counts.get("image", 0) > 4:
            raise ValueError("Ideogram 使用蒙版时可传一张待编辑原图和最多三张参考图")


def documented_image_body(model, prompt, references, parameters, aspect_ratio="", resolution="", *, before_upload=False, quality=""):
    from model_capabilities import ai_money_profile_from_model_id
    from studio_model_evaluation import validate_parameter_value

    profile = ai_money_profile_from_model_id(model, "image_generation")
    inputs, specs, mapping = profile["inputs"], profile["parameters"], profile["request_mapping"]
    ref = inputs.get("reference", {})
    minimum, maximum = ref.get("min", 0), ref.get("max", 0)
    if not minimum <= len(references) <= maximum:
        raise ValueError(f"{model} 的图片输入数量须为 {minimum}–{maximum}")
    if model == "flux-3.1-image" or model in NANO_BANANA_3_MODELS or model in NANO_BANANA_3_LAYERS:
        for url in references:
            local = before_upload and (url.startswith(("data:", "file://")) or "://" not in url)
            if not local and not url.startswith("https://"):
                raise ValueError(f"{model} 参考图需为公开 HTTPS 地址")
    text = str(prompt or "")
    prompt_spec = inputs.get("prompt", {})
    if not prompt_spec and text.strip():
        raise ValueError(f"{model} 不接受提示词")
    if prompt_spec.get("min") and not text.strip():
        raise ValueError(f"{model} 需要提示词")
    if prompt_spec.get("max_chars") and len(text) > prompt_spec["max_chars"]:
        raise ValueError(f"{model} 提示词最多 {prompt_spec['max_chars']} 个字符")

    # The normal path already maps keys. Older callers supply separate fields.
    fields = {mapping[key]: key for key in specs}
    flat = {}
    for key, value in (parameters or {}).items():
        if key == "metadata" and isinstance(value, dict):
            flat.update({f"metadata.{name}": item for name, item in value.items()})
        else:
            flat[key] = value
    if parameters is None:
        for key, value in (("aspect_ratio", aspect_ratio), ("resolution", resolution), ("quality", quality if quality != "auto" else "")):
            if value:
                flat[mapping.get(key, key)] = value
    body = {"model": model}
    if text.strip():
        body["prompt"] = text
    if references:
        body["images"] = references
    semantic = {}
    for path, item in flat.items():
        if model in NANO_BANANA_3_LAYERS and path == "metadata.layers":
            item = layer_descriptions(item)
            body.setdefault("metadata", {})["layers"] = semantic["layers"] = item
            continue
        if model in NANO_BANANA_3_LAYERS and path == "metadata.resolution":
            item = str(item).upper()
        if model in NANO_BANANA_3_MODELS and path == "resolution":
            item = str(item).upper()
        key = fields.get(path)
        if key is None or validate_parameter_value(specs[key], item):
            raise ValueError(f"{model} 不支持该字段或取值：{path}")
        semantic[key] = item
        if path.startswith("metadata."):
            body.setdefault("metadata", {})[path.removeprefix("metadata.")] = item
        else:
            body[path] = item
    validate_december_image(model, semantic, {"image": len(references)})
    return body

SEED_AUDIO_VARIANTS = {
    prefix + "-seed-audio-1.5" + suffix: mode
    for prefix in ("doubao", "dola")
    for suffix, mode in (("", "generation"), ("-video-voice-over", "voice_over"),
                         ("-video-dubbing", "dubbing"), ("-separation", "separation"))
}


def validate_seed_audio(model, parameters, counts, prompt=None):
    mode = SEED_AUDIO_VARIANTS[model]
    meta = parameters.get("metadata", parameters)
    images, videos, audios = (counts.get(kind, 0) for kind in ("image", "video", "audio"))
    if mode == "generation" and (videos or images > 1 or audios > 6 or (images and audios)):
        raise ValueError("Seed Audio 音频生成可使用一张参考图，或最多六条音色参考录音。")
    if mode == "voice_over" and (videos != 1 or images or audios > 6):
        raise ValueError("视频配音需要一个源视频，可另接最多六条音色参考录音。")
    if mode == "dubbing" and (videos != 1 or audios or images or str(prompt or "").strip()):
        raise ValueError("视频翻配只接受一个源视频，不接受提示词、图片或音色参考。")
    if mode == "separation" and (audios != 1 or images or videos):
        raise ValueError("音频分轨需要且只接受一条混合录音。")
    if mode != "dubbing" and prompt is not None and not str(prompt).strip():
        raise ValueError("请填写要生成的内容、完整配音台词或要分离的音轨。")
    if mode == "generation" and prompt is not None and len(prompt) > 5000:
        raise ValueError("Seed Audio 音频生成提示词最多 5000 个字符。")
    if meta.get("format") == "ogg_opus" and str(meta.get("sample_rate", 44100)) != "48000":
        raise ValueError("ogg_opus 格式需要 48000 Hz 采样率。")
    subtitle = meta.get("custom_subtitle_url")
    if subtitle and (urlsplit(subtitle).scheme not in ("http", "https") or not urlsplit(subtitle).netloc):
        raise ValueError("请填写可公开访问的 SRT 字幕网址。")


def seed_audio_body(model, prompt, images, videos, audios, parameters):
    mode = SEED_AUDIO_VARIANTS[model]
    validate_seed_audio(model, parameters, {"image": len(images), "video": len(videos), "audio": len(audios)}, prompt)
    meta = dict(parameters.get("metadata") or {})
    for url in [*images, *videos, *audios]:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("Seed Audio 素材需要可公开访问的 HTTP(S) 网址。")
    body = {"model": model, "metadata": meta}
    if mode == "dubbing":
        if not meta.get("target_language"):
            raise ValueError("视频翻配需要选择目标语言。")
    else:
        body["prompt"] = prompt
    if "sample_rate" in meta:
        meta["sample_rate"] = str(meta["sample_rate"])
    if images:
        body["images"] = images
    if videos:
        meta["video_url"] = videos[0]
    if audios:
        meta["audio_urls"] = audios
    return body


def seed_audio_output_items(raw, model):
    """Read result fields only. Keep the provider's stem order and attach its labels."""
    data = raw.get("data", raw)
    if not isinstance(data, dict):
        return []
    nested = data.get("data") or {}
    content = (nested.get("content") if isinstance(nested, dict) else None) or data.get("content") or {}
    if not isinstance(content, dict):
        content = {}
    stems = {item["audio_url"]: item for item in content.get("stems") or []
             if isinstance(item, dict) and isinstance(item.get("audio_url"), str)}
    candidates = list(content.get("audio_urls") or []) if isinstance(content.get("audio_urls"), list) else []
    candidates.extend(stems)
    candidates.append(content.get("audio_url"))
    if SEED_AUDIO_VARIANTS.get(model) != "dubbing":
        candidates.append(data.get("result_url"))
    items = []
    seen = set()
    for url in candidates:
        if not isinstance(url, str) or not url.startswith(("http://", "https://")) or url in seen:
            continue
        seen.add(url)
        stem = stems.get(url, {})
        items.append({"url": url, "kind": "audio", **{key: stem[key] for key in ("role", "label") if stem.get(key)}})
    return items


def validate_parameters(model, parameters, counts=None, roles=None, metadata=None, prompt=None):
    p = parameters or {}
    counts, roles, metadata = counts or {}, roles or {}, metadata or {}
    if model == MUSIC_AVATAR_V4:
        if not 1 <= counts.get("image", 0) <= 2 or counts.get("audio") != 1 or counts.get("video"):
            raise ValueError("老胡音乐数字人 V4 需要一张人像和一段歌曲音频，第二张图片可用作场景。")
        music_avatar_values(p)
        return
    if model in DECEMBER_VIDEO_MODELS:
        validate_december_video(model, p, counts, prompt)
    if model in DECEMBER_IMAGE_MODELS:
        validate_december_image(model, p, counts)
    if model in SEED_AUDIO_VARIANTS:
        validate_seed_audio(model, p, counts, prompt)
    if model == "doubao-seed-audio-1.0":
        images, audio = counts.get("image", 0), counts.get("audio", 0)
        if images > 1 or audio > 3 or counts.get("video"):
            raise ValueError("Seed Audio 1.0 支持一张参考图或最多三条参考音频，不接受视频。")
        if sum(map(bool, (images, audio, str(p.get("metadata", p).get("speaker") or "").strip()))) > 1:
            raise ValueError("参考图、参考音频与预设音色互斥，请选择一种。")
        if prompt is not None and (not str(prompt).strip() or not 5 <= len(str(prompt)) <= 2048):
            raise ValueError("Seed Audio 1.0 提示词需要 5–2048 个字符。")
    validate_november_parameters(model, p, counts, roles, metadata, prompt)
    if model.startswith("mureka-v9.5-") and counts:
        validate_mureka_95(model, p, counts)
    if model == "mai-transcribe-2.5" and (p.get("diarize") or p.get("timestamp_granularity")) and p.get("response_format") != "verbose_json":
        raise ValueError("时间戳和说话人标注需要 verbose_json 返回格式")
    if model in {"typesafe/jev-1.13", "laohu/gm-decision-latest"}:
        decision_questions(p.get("questions"))
    if model == "qwen/qwen3-tts-1.7b" and counts:
        has_reference = bool(counts.get("audio") or roles.get("reference_audio"))
        if (has_reference and p.get("voice")) or (p.get("reference_text") and not has_reference):
            raise ValueError("预置音色与参考录音互斥；录音原文仅用于参考录音")
    if model.startswith('laohu-image-g-v2.5-') and not model.endswith('lowprice'):
        fmt = p.get('output_format', 'png')
        if 'output_compression' in p and fmt == 'png':
            raise ValueError('PNG 不支持压缩率；请选择 JPEG 或 WebP')
        if p.get('background') == 'transparent' and fmt == 'jpeg':
            raise ValueError('透明背景只支持 PNG 或 WebP')
    if model == 'MiniMax-H3':
        drive = p.get('audio_role') == 'drive_audio'
        audio_count = counts.get('audio', roles.get('reference_audio', 0))
        if drive and not audio_count:
            raise ValueError('驱动音频模式需要连接音频素材')
        if audio_count > (4 if drive else 3):
            raise ValueError('最多 3 条参考音频；驱动模式可额外接收 1 条驱动音频')
        if int(p.get('duration', 5)) > 15 and not drive:
            raise ValueError('超过 15 秒的 MiniMax-H3 视频必须提供驱动音频')
        if p.get('aspect_ratio') in {'adaptive', 'auto'} and not (roles.get('first_frame') or roles.get('last_frame')):
            raise ValueError('自适应比例仅支持首帧或尾帧模式')
        if p.get('audio_mode') in {'lock_source', 'remix_source', 'reference_only'} and not drive:
            raise ValueError('当前音轨模式需要驱动音频')
        if p.get('audio_mode') == 'lock_source' and p.get('denoise_strength', 0) != 0:
            raise ValueError('保留原音轨模式的降噪强度必须为 0')
        if p.get('audio_mode') == 'reference_only' and p.get('add_drive_as_reference') is False:
            raise ValueError('仅参考模式不能关闭驱动音频参考')
        offset = p.get('start_time_seconds', 0)
        for item in metadata.get('source_video', []):
            if offset and item.get('duration_seconds', 0) - offset < 2:
                raise ValueError('参考视频起点之后必须至少保留 2 秒')
    if model == 'suno-upload-extend' and 'continue_at' in p:
        for item in metadata.get('reference_audio', []):
            duration = item.get('duration_seconds')
            if duration is not None and p['continue_at'] >= duration:
                raise ValueError('续写起点必须小于源音频时长')


def decision_questions(value):
    try:
        questions = json.loads(value or "")
    except (ValueError, TypeError) as exc:
        raise ValueError("结构化问题须填写 JSON 对象") from exc
    if not isinstance(questions, dict) or not questions or not all(isinstance(item, dict) for item in questions.values()):
        raise ValueError("结构化问题须包含至少一个具名问题对象")
    return questions


def validate_mureka_95(model, params, counts):
    has_prompt = bool(counts.get("text") or counts.get("prompt"))
    audio, video, image = (counts.get(kind, 0) for kind in ("audio", "video", "image"))
    if model == "mureka-v9.5-song":
        lyrics = bool(str(params.get("lyrics") or "").strip())
        if not (has_prompt or lyrics):
            raise ValueError("歌曲需要创作说明或歌词")
        if (params.get("gender") and not lyrics) or (params.get("styles") and lyrics):
            raise ValueError("人声性别适用于已有歌词的歌曲，曲风预设适用于由描述写词的歌曲")
        if params.get("reference_mode") and not audio:
            raise ValueError("参考模式需要连接一段参考音频")
        if params.get("reference_mode") == "melody" and (has_prompt or not lyrics or params.get("styles")):
            raise ValueError("参考旋律演唱时请填写歌词并清空创作说明和曲风")
    elif model == "mureka-v9.5-instrumental":
        if has_prompt == bool(audio):
            raise ValueError("纯音乐需要一段创作说明或一段参考纯音乐，二选一")
    elif model == "mureka-v9.5-soundtrack":
        if image + video != 1 or audio:
            raise ValueError("画面配乐需要一张图片或一段视频")
        start, end = params.get("audio_start"), params.get("audio_end")
        if start is not None or end is not None:
            if not video or start is None or end is None or end - start < 3000:
                raise ValueError("视频片段配乐需要同时设置起止毫秒数，片段至少 3 秒")


def minimax_h3_body(prompt, images, videos, audios, parameters):
    p = deepcopy(parameters or {})
    audio_role = p.pop('audio_role', 'reference_audio')
    offset = p.pop('start_time_seconds', None)
    roles = {key:sum(1 for item in images if item.get('role') == key) for key in ['first_frame', 'last_frame']}
    semantic = {**p, 'aspect_ratio':p.get('ratio'), 'audio_role':audio_role, 'audio_mode':p.get('audio_control', {}).get('mode'), **p.get('audio_control', {})}
    validate_parameters('MiniMax-H3', semantic, {'audio':len(audios)}, roles)
    content = [{'type':'text', 'text':prompt}]
    for item in images:
        role = item.get('role')
        content.append({'type':'image_url', 'image_url':{'url':item['url']}, 'role':role if role in {'first_frame','last_frame'} else 'reference_image'})
    for url in videos:
        content.append({'type':'video_url', 'video_url':{'url':url}, 'role':'reference_video', **({'start_time_seconds':offset} if offset is not None else {})})
    for index, url in enumerate(audios):
        content.append({'type':'audio_url', 'audio_url':{'url':url}, 'role':'drive_audio' if index == 0 and audio_role == 'drive_audio' else 'reference_audio'})
    return {'model':'MiniMax-H3', 'content':content, **p}


def validate_december_video(model, parameters, counts, prompt):
    images, videos, audios = (counts.get(kind, 0) for kind in ("image", "video", "audio"))
    if model == KLING_DRAFT:
        if not str(_parameter(parameters, "draft_task_id") or "").strip() or images or videos or audios or (prompt or "").strip():
            raise ValueError("Kling 样片转正片只接受本账号的 4.5 Preview 480p 样片任务 ID")
        return
    if model == SUBTITLE_ERASE:
        if videos != 1 or images or audios or (prompt or "").strip():
            raise ValueError("字幕擦除只接受一段视频")
        if _parameter(parameters, "mode") != "high_precision" and any(
            _parameter(parameters, key) not in (None, "", "auto") for key in ("erase_type", "encode_mode")
        ):
            raise ValueError("只有高精度模式可设置擦除范围和编码偏好")
        return
    if model in REFERENCE_GENERATORS:
        from model_capabilities import ai_money_profile_from_model_id
        inputs = ai_money_profile_from_model_id(model, "video_generation")["inputs"]
        for kind in ("image", "video", "audio"):
            specs = [spec for spec in inputs.values() if spec["media_type"] == kind]
            if not sum(s["min"] for s in specs) <= counts.get(kind, 0) <= sum(s["max"] for s in specs):
                raise ValueError(f"{model} 的 {kind} 输入数量不符合模型要求")
        if model in KLING_45_MODELS and prompt:
            ascii_count = sum(ch.isascii() for ch in prompt)
            if ascii_count * 22000 + (len(prompt) - ascii_count) * 52000 > 52000 * 22000:
                raise ValueError("Kling 4.5 提示词超过中英文混合长度上限")
        task = _parameter(parameters, "omni_reference_task_type")
        if task in ("extend", "edit"):
            if not videos or _parameter(parameters, "ratio", "aspect_ratio") != "adaptive":
                raise ValueError("视频编辑或续写需要源视频和自适应比例")
            if task == "edit" and str(_parameter(parameters, "duration", "seconds")) != "-1":
                raise ValueError("视频编辑需选择自动时长")
        mode = _parameter(parameters, "generation_type")
        single_frame = images == 1 and not videos and not audios
        if mode == "frame" and not single_frame:
            raise ValueError("首帧模式只接受一张图片")
        if mode == "text" and (images or videos or audios):
            raise ValueError("文生视频模式不接受参考素材")
        if mode == "reference" and not (images or videos):
            raise ValueError("参考模式需要图片或视频")
        if model == "pixverse-v7":
            if audios and not (images or videos):
                raise ValueError("PixVerse 参考音频需搭配图片或视频")
            if prompt and len(prompt) > 5000:
                raise ValueError("PixVerse V7 提示词最多 5000 个字符")
            if single_frame and mode in (None, "", "frame", "auto"):
                return
    if model in COMFY_VIDEO_UPSCALERS:
        if videos != 1 or images or audios or (prompt or "").strip():
            raise ValueError("视频超分只接受一条源视频")
        return
    if prompt is not None and not prompt.strip():
        raise ValueError("视频生成需要提示词")
    if model in HAPPYWAN_MODELS:
        if prompt and len(prompt) > 20000:
            raise ValueError("HappyWan 提示词最多 20000 个字符")
        if model.endswith("-t2v") and (images or videos or audios):
            raise ValueError("HappyWan 文生视频只接受提示词")
        if model.endswith("-i2v") and (not 1 <= images <= 2 or videos or audios):
            raise ValueError("HappyWan 图生视频需要一张首帧，可再加一张尾帧")
        if model.endswith("-r2v") and (not (images or videos or audios) or images > 50 or max(videos, audios) > 10):
            raise ValueError("HappyWan 参考生成至少需要一种素材，最多 50 张图片、10 段视频和 10 段音频")
        task = _parameter(parameters, "reference_task_type", default="reference")
        duration = _parameter(parameters, "duration", "seconds", default=5)
        if task in ("edit", "extend"):
            if not videos:
                raise ValueError("HappyWan 编辑或延长需要源视频")
            if _parameter(parameters, "aspect_ratio", "ratio", default="adaptive") != "adaptive":
                raise ValueError("HappyWan 编辑或延长需要自适应比例")
            if task == "edit" and duration not in (-1, "-1"):
                raise ValueError("HappyWan 编辑时，时长请选择跟随源视频（-1）")
        if "-prime-" not in model and (task == "extend" or (duration in (-1, "-1") and task != "edit")):
            raise ValueError("HappyWan Standard 只在编辑时支持自动时长，延长视频请选择 Prime")
    if model in AUTO_MODE_VIDEO_MODELS:
        magi = model in MAGI_VIDEO_MODELS
        if images > (10 if magi else 8) or max(videos, audios) > (5 if magi else 4):
            raise ValueError("参考素材数量超出模型上限")
        mode = _parameter(parameters, "generation_type")
        if mode == "text" and (images or videos or audios):
            raise ValueError("文生视频模式只接受提示词")
        if mode == "frame" and (not 1 <= images <= 2 or videos or audios):
            raise ValueError("首尾帧模式需要 1–2 张图片，不接受视频或音频")
        if mode == "reference" and not (images or videos or audios):
            raise ValueError("参考生成模式需要图片、视频或音频")
        if magi and prompt and len(prompt) > 15000:
            raise ValueError("MAGI-2 提示词最多 15000 个字符")
    if model in PIXVERSE_MAX_MODELS:
        expected_images = int(model.endswith("-i2v"))
        if images != expected_images or videos or audios:
            raise ValueError("PixVerse 图生视频需要一张首帧，文生视频只接受提示词")
    if model in H3_REFERENCE_WORKFLOWS:
        required = int(model.endswith("wuxia-1440p"))
        maximum = 6 if model.endswith("turbo-1mp") else 9
        if not required <= images <= maximum or videos or audios > 3:
            raise ValueError(f"该 H3 工作流支持 {required}–{maximum} 张图片、最多 3 段音频，不接受参考视频")
        for kind, index in re.findall(r"<(Picture|Audio) (\d+)>", prompt or ""):
            if not 1 <= int(index) <= (images if kind == "Picture" else audios):
                raise ValueError(f"<{kind} {index}> 没有对应的参考素材")


def december_video_parameters(model, mapped, legacy, seconds):
    """Check the final wire parameters against the same profile used by the picker."""
    from model_capabilities import ai_money_profile_from_model_id
    from studio_model_evaluation import validate_parameter_value

    profile = ai_money_profile_from_model_id(model, "video_generation")
    specs = profile["parameters"]
    fields = {spec["source_field"]: spec for spec in specs.values()}
    if mapped is None:
        supplied = {profile["request_mapping"].get(key, key): value for key, value in legacy.items()
                    if value is not None and value != ""}
    else:
        supplied = {}
        for path, value in mapped.items():
            if path == "metadata" and isinstance(value, dict):
                supplied.update({f"metadata.{key}": item for key, item in value.items()})
            else:
                supplied[path] = value
    if model in FRAME_VIDEO_MODELS and "metadata.duration" in supplied:
        if supplied["metadata.duration"] != -1 or "seconds" in supplied:
            raise ValueError("自动时长应仅传 metadata.duration=-1")
        supplied["seconds"] = supplied.pop("metadata.duration")
    if "duration" in specs:
        supplied.setdefault("seconds", seconds)
    result = {}
    for path, value in supplied.items():
        spec = fields.get(path)
        # The native API expects seconds as a decimal string.
        if path == "seconds" and isinstance(value, str) and value.isdecimal():
            value = int(value)
        if spec is None or validate_parameter_value(spec, value):
            raise ValueError(f"{model} 不支持该字段或取值：{path}")
        if "omit_if_value" in spec and value == spec["omit_if_value"]:
            continue
        if path.startswith("metadata."):
            result.setdefault("metadata", {})[path.removeprefix("metadata.")] = value
        else:
            result[path] = value
    return result


def music_avatar_values(parameters, inputs=None):
    """预检接收画布参数，上传前复核已编码的应用字段。"""
    from model_capabilities import ai_money_profile_from_model_id
    from studio_model_evaluation import validate_parameter_value

    profile = ai_money_profile_from_model_id(MUSIC_AVATAR_V4, "video_generation")
    mapped = parameters.get("node_values")
    values = {}
    times = {}
    if set(parameters) - ({"node_values"} if mapped is not None else set(profile["parameters"])):
        raise ValueError("音乐数字人 V4 包含不支持的参数。")
    allowed_nodes = {profile["request_mapping"][key].split(".")[1] for key in profile["parameters"]}
    if mapped is not None and (not isinstance(mapped, dict) or set(mapped) - allowed_nodes):
        raise ValueError("音乐数字人 V4 的参数节点无效。")
    for key, spec in profile["parameters"].items():
        _, node, field = profile["request_mapping"][key].split(".")
        options = spec.get("platform_values", {})
        if mapped is not None:
            fields = mapped.get(node, {})
            if not isinstance(fields, dict) or set(fields) - {field}:
                raise ValueError(f"音乐数字人 V4 的字段无效：{key}")
            value = fields.get(field)
            if options and value is not None:
                value = next((k for k, v in options.items() if v == value), None)
                if value is None:
                    raise ValueError(f"音乐数字人 V4 不支持该参数值：{key}")
        else:
            value = parameters.get(key)
        if value in (None, ""):
            value = spec["default"]
        if validate_parameter_value(spec, value):
            raise ValueError(f"音乐数字人 V4 不支持该参数值：{key}")
        if key in ("audio_start", "audio_end"):
            times[key] = float(value)
        values[node] = {field: options.get(str(value), str(value))}
    if times["audio_end"] <= times["audio_start"]:
        raise ValueError("音频结束时间必须晚于开始时间。")
    for key, raw in (inputs or {}).items():
        # 同一参考图端口按连接顺序依次提供人像和可选场景。
        paths = [profile["request_mapping"][key]]
        if key == "reference":
            paths.append(profile["platform"]["scene_field"])
        items = raw if isinstance(raw, list) else [raw]
        if len(items) > len(paths):
            raise ValueError("音乐数字人 V4 最多接收两张图片和一段音频。")
        for path, item in zip(paths, items):
            if str(item or "").strip():
                _, node, field = path.split(".")
                values[node] = {field: item}
    return values


def native_video_body(model, prompt, seconds, images, videos, audios, parameters):
    """Exact November contracts that do not use the legacy common video envelope."""
    p = deepcopy(parameters or {})
    normalized_model = str(model or "").strip().lower()
    if model == MUSIC_AVATAR_V4:
        # 该应用只接收 node_values，不发送通用视频模型的秒数或素材数组。
        values = music_avatar_values(p, {"reference": images, "reference_audio": audios, "prompt": prompt})
        return {"model": model, "node_values": values}
    if model == SUBTITLE_ERASE:
        return {"model": model, "metadata": {**p.get("metadata", {}), "video_url": videos[0]}}
    if model == KLING_DRAFT:
        return {"model": model, "metadata": {"draft_task_id": _parameter(p, "draft_task_id").strip()}}
    if model in COMFY_VIDEO_UPSCALERS:
        metadata = {"video_url": list(videos)}
        if model == "comfyui-relayvsr-x2":
            detail = _parameter(p, "detail")
            if detail is not None:
                metadata["detail"] = detail
        return {"model": model, "metadata": metadata}
    if SEED_AUDIO_VARIANTS.get(normalized_model) == "dubbing":
        return seed_audio_body(model, prompt, images, videos, audios, p)
    video_url_upscalers = {
        "vosr2-video-upscale", "flashvsr_video_upscale", "fashvsr_video_upscale",
        "fashvsr-video-upscale",
    }
    if normalized_model == "laohu-upscaler":
        if str(prompt or "").strip():
            raise ValueError("Laohu 视频超分不接受提示词")
        if len(videos) != 1 or images or audios:
            raise ValueError("Laohu 视频超分需要且只接受一个视频")
        metadata = {}
        resolution = _parameter(p, "resolution", default=None)
        if resolution not in (None, ""):
            metadata["resolution"] = resolution
        metadata["content"] = [{"type": "video_url", "video_url": {"url": videos[0]}}]
        return {"model": model, "metadata": metadata}
    if normalized_model in video_url_upscalers:
        if str(prompt or "").strip():
            raise ValueError("视频超分不接受提示词")
        if len(videos) != 1 or images or audios:
            raise ValueError("视频超分需要且只接受一个视频")
        return {"model": model, "metadata": {"video_url": videos[0]}}
    draft_to_video_models = {
        "seedance-2.5-standard-draft-to-video",
        "seedance-2.5-global-standard-draft-to-video",
    }
    if model in draft_to_video_models:
        metadata = p.get("metadata") if isinstance(p.get("metadata"), dict) else {}
        draft_task_id = str(metadata.get("draft_task_id") or p.get("draft_task_id") or "").strip()
        if not draft_task_id:
            raise ValueError("Seedance 样片成片需要已完成的 draft_task_id")
        if str(prompt or "").strip() or images or videos or audios:
            raise ValueError("Seedance 样片成片只接受 draft_task_id，不得重复传提示词或素材")
        allowed_metadata = {"draft_task_id": draft_task_id}
        for key in ("output_format", "return_last_frame"):
            if key in metadata:
                allowed_metadata[key] = metadata[key]
            elif key in p:
                allowed_metadata[key] = p[key]
        return {"model": model, "metadata": allowed_metadata}

    if model in HEYGEN_AVATAR_MODELS:
        if not (images or videos) or len(images) > 1 or len(videos) > 1 or len(audios) != 1:
            raise ValueError("HeyGen 需要一段语音和人物照片或视频")
        body = {"model": model, "metadata": deepcopy(p.get("metadata") or {})}
        body["metadata"]["audio_urls"] = list(audios)
        if videos:
            body["metadata"]["video_url"] = videos[0]
        if images:
            body["images"] = list(images)
        if prompt:
            body["prompt"] = prompt
        return body

    if model in NATIVE_REFERENCE_VIDEO_MODELS:
        if videos and model == "minimax-h3-comfyui-max":
            raise ValueError("MiniMax H3 ComfyUI Max 不接受参考视频")
        body = {"model": model, "prompt": prompt, "seconds": str(_parameter(p, "seconds", "duration", default=seconds))}
        metadata = p.get("metadata") if isinstance(p.get("metadata"), dict) else {}
        metadata = deepcopy(metadata)
        if images:
            body["images"] = list(images)
        if videos:
            metadata["video_url"] = list(videos)
        if audios:
            metadata["audio_urls"] = list(audios)
        body["metadata"] = metadata
        body = merge_body(body, p, omit={"metadata", "seconds", "duration"})
        if model == "pixverse-v7":
            if not prompt.strip():
                body.pop("prompt")
            if len(images) == 1 and not videos and not audios and metadata.get("generation_type", "frame") == "frame":
                body["metadata"].pop("ratio", None)
        if model in FRAME_VIDEO_MODELS and body["seconds"] == "-1":
            del body["seconds"]
            body["metadata"]["duration"] = -1
        return body

    if model in {"laohu-video-g-omni-1.2-flash-lowprice", "kling-v4-flash"}:
        metadata = p.get("metadata") if isinstance(p.get("metadata"), dict) else {}
        body = {
            "model": model,
            "prompt": prompt,
            "seconds": str(_parameter(p, "seconds", "duration", default=seconds)),
        }
        resolution = _parameter(p, "resolution", default="")
        aspect_ratio = _parameter(p, "aspect_ratio", "ratio", default="")
        if resolution not in (None, ""):
            body["resolution"] = resolution
        if aspect_ratio not in (None, ""):
            body["aspect_ratio"] = aspect_ratio
        if images:
            body["images"] = list(images)
        metadata = deepcopy(metadata)
        metadata.pop("resolution", None)
        metadata.pop("ratio", None)
        metadata.pop("aspect_ratio", None)
        if videos:
            metadata["video_url"] = list(videos)
        body["metadata"] = metadata
        return merge_body(body, p, omit={"metadata", "seconds", "duration", "resolution", "aspect_ratio", "ratio"})

    if model in SEEDANCE_25_MODELS:
        metadata = p.get("metadata") if isinstance(p.get("metadata"), dict) else {}
        metadata = deepcopy(metadata)
        duration_value = _parameter(p, "duration", "seconds", default=seconds)
        try:
            automatic_duration = float(duration_value) == -1
        except (TypeError, ValueError):
            automatic_duration = False
        if automatic_duration:
            metadata["duration"] = -1
            metadata.pop("seconds", None)
        else:
            metadata.pop("duration", None)
        body = {"model": model, "prompt": prompt, "metadata": metadata}
        if automatic_duration:
            pass
        else:
            body["seconds"] = str(duration_value)
        if model.endswith("-multi"):
            content = []
            for url in images:
                content.append({"type": "image_url", "image_url": {"url": url}})
            for url in videos:
                content.append({"type": "video_url", "video_url": {"url": url}})
            for url in audios:
                content.append({"type": "audio_url", "audio_url": {"url": url}})
            if content:
                body["metadata"]["content"] = content
        elif images:
            body["images"] = list(images)
        return merge_body(
            body,
            p,
            omit={"metadata", "seconds", "duration", "aspect_ratio", "ratio", "omni_reference_task_type"},
        )

    if model in {'laohu-video-muse', 'laohu/motion-video', 'laohu/motion-video-pro'}:
        body = {'model': model, 'prompt': prompt, **p}
        body.setdefault('duration', seconds)
        if images:
            body['images'] = list(images)
        return body
    if model == 'Topaz-Upscale-LowPirce':
        if str(prompt or "").strip():
            raise ValueError('Topaz 视频修复不接受提示词')
        if len(videos) != 1 or images or audios:
            raise ValueError('Topaz 修复需要且只接受一个视频')
        p.setdefault('metadata', {})['video_url'] = list(videos)
        return {'model': model, **p}
    if model in {'kling-v4-t2v', 'kling-v4-i2v', 'kling-v4-omni'}:
        body = {'model': model, 'prompt': prompt, 'seconds': str(seconds), **p}
        if images:
            body['image_urls'] = list(images)
        if videos:
            body['video_urls'] = list(videos)
        return body
    if model in {'kling-v3.0-std-motion','kling-v3.0-pro-motion','kling-v3.0-4k-motion','kling-o3-std-edit','kling-o3-pro-edit'}:
        body = {'model': model, **p}
        if prompt:
            body['prompt'] = prompt
        if images:
            body['images'] = list(images)
        body.setdefault('metadata', {})['video_url'] = list(videos)
        return body
    if model.startswith('vidu-q4-preview-'):
        body = {'model': model, 'prompt': prompt, 'seconds': str(seconds), **p}
        if images:
            body['images'] = list(images)
        if audios:
            body.setdefault('metadata', {})['audio_urls'] = list(audios)
        return body
    return None


def _parameter(parameters, *keys, default=None):
    """Read a semantic parameter from either a profile map or API request map."""
    p = parameters if isinstance(parameters, dict) else {}
    metadata = p.get("metadata") if isinstance(p.get("metadata"), dict) else {}
    for key in keys:
        if key in p:
            return p[key]
        if key in metadata:
            return metadata[key]
    return default


def merge_body(base, overlay, omit=()):
    result = deepcopy(base or {})
    for key, value in (overlay or {}).items():
        if key in omit or key in {"model", "prompt"}:
            continue
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge_body(result[key], value)
        else:
            result[key] = value
    return result


def validate_november_parameters(model, p, counts, roles, metadata=None, prompt=None):
    metadata = metadata or {}
    prompt_text = None if prompt is None else str(prompt)
    if prompt_text is None and isinstance(metadata, dict):
        prompt_items = metadata.get("prompt") or metadata.get("text")
        if isinstance(prompt_items, dict):
            prompt_items = [prompt_items]
        if isinstance(prompt_items, list) and prompt_items:
            first = prompt_items[0]
            prompt_text = str(first.get("text") or first.get("value") or "") if isinstance(first, dict) else str(first or "")
    model = str(model or "")
    image_count = int(counts.get("image", 0) or counts.get("reference", 0) or 0)
    video_count = int(counts.get("video", 0) or counts.get("source_video", 0) or 0)
    audio_count = int(counts.get("audio", 0) or counts.get("reference_audio", 0) or 0)
    images = counts.get("image", counts.get("reference", 0)) or 0
    videos = counts.get("video", counts.get("source_video", 0)) or 0
    audios = counts.get("audio", counts.get("reference_audio", 0)) or 0
    resolution = _parameter(p, "resolution", default=None)
    ratio = _parameter(p, "aspect_ratio", "ratio", default=None)
    width = _parameter(p, "width", default=None)
    height = _parameter(p, "height", default=None)
    draft = _parameter(p, "draft", default=False) is True
    duration = _parameter(p, "duration", "seconds", default=None)
    task_type = str(_parameter(p, "omni_reference_task_type", default="") or "").strip().lower()

    normalized_model = str(model or "").strip().lower()
    if normalized_model == "vosr2-image-upscale":
        if prompt_text is not None and prompt_text.strip():
            raise ValueError("VOSR2 图片放大不接受提示词")
        if image_count != 1 or video_count or audio_count:
            raise ValueError("VOSR2 图片放大需要且只接受一张图片")
    if normalized_model in {
        "laohu-upscaler", "vosr2-video-upscale", "flashvsr_video_upscale",
        "fashvsr_video_upscale", "fashvsr-video-upscale", "topaz-upscale-lowpirce",
    }:
        if prompt_text is not None and prompt_text.strip():
            raise ValueError("视频超分不接受提示词")
        if video_count != 1 or image_count or audio_count:
            raise ValueError("视频超分需要且只接受一个视频")

    seedream_55 = {
        "seedream-v5.5-t2i", "seedream-v5.5-i2i", "seedream-v5.5-layer-decomposition",
        "dola-seedream-5.5-t2i", "dola-seedream-5.5-i2i", "dola-seedream-5.5-layer-decomposition",
    }
    seedream_layers = {"seedream-v5.5-layer-decomposition", "dola-seedream-5.5-layer-decomposition"}
    seedream_i2i = {"seedream-v5.5-i2i", "dola-seedream-5.5-i2i"}
    seedream_t2i = {"seedream-v5.5-t2i", "dola-seedream-5.5-t2i"}

    if model in seedream_55:
        if model in seedream_i2i and not 1 <= image_count <= 10:
            raise ValueError("Seedream 5.5 图生图需要 1–10 张参考图片")
        if model in seedream_t2i and image_count:
            raise ValueError("Seedream 5.5 文生图不接受参考图片")
        if model in seedream_layers and image_count != 1:
            raise ValueError("Seedream 5.5 图层拆分需要且只能连接一张图片")
        if prompt_text is not None:
            if model in seedream_layers:
                if len(prompt_text) > 2000:
                    raise ValueError("Seedream 5.5 图层拆分提示词最多 2000 个字符")
            elif not 5 <= len(prompt_text) <= 5000:
                raise ValueError("Seedream 5.5 文生图与图生图提示词需要 5–5000 个字符")
        safety_identifier = _parameter(p, "safety_identifier", default=None)
        if safety_identifier is not None:
            if not isinstance(safety_identifier, str) or len(safety_identifier) > 64:
                raise ValueError("Seedream 5.5 safety_identifier 最多 64 个字符")
        background = _parameter(p, "background", default=None)
        output_format = _parameter(p, "output_format", default=None)
        if model in seedream_layers and (background is not None or width is not None or height is not None):
            raise ValueError("Seedream 5.5 图层拆分不支持 background、width 或 height")
        if model not in seedream_layers and background not in (None, "", "auto", "transparent", "opaque"):
            raise ValueError("Seedream 5.5 background 仅支持 auto、transparent 或 opaque")
        if background == "transparent" and output_format != "png":
            raise ValueError("Seedream 5.5 透明背景必须使用 PNG 输出")
        if (width is None) != (height is None):
            raise ValueError("Seedream 5.5 自定义宽高必须同时提供 width 和 height")
        if width is not None and height is not None:
            try:
                width_num, height_num = int(width), int(height)
            except (TypeError, ValueError) as exc:
                raise ValueError("Seedream 5.5 width 和 height 必须是整数") from exc
            if not (240 <= width_num <= 11520 and 240 <= height_num <= 11520):
                raise ValueError("Seedream 5.5 自定义宽高须各为 240–11520 像素")
            # 官方优先采用 resolution；自定义宽高仅在其缺省时生效。
            if resolution in (None, ""):
                if not 921600 <= width_num * height_num <= 8294400:
                    raise ValueError("Seedream 5.5 自定义宽高总像素须为 921600–8294400")
                if max(width_num / height_num, height_num / width_num) > 16:
                    raise ValueError("Seedream 5.5 自定义宽高比不能超过 16:1")

    if model == "qwen-image-2.1-turbo":
        if image_count > 4:
            raise ValueError("Qwen Image 2.1 Turbo 最多接收 4 张参考图片")
        if prompt_text is not None and len(prompt_text.encode("utf-8")) > 8192:
            raise ValueError("Qwen Image 2.1 Turbo 提示词最多 8192 个 UTF-8 字节")
        if resolution == "720p" and image_count < 1:
            raise ValueError("Qwen Image 2.1 Turbo 720p 仅支持图生图，请连接参考图片")

    if model in HEYGEN_AVATAR_MODELS and (not (image_count or video_count) or audio_count != 1):
        raise ValueError("HeyGen 需要人物照片或视频及一段语音")
    if model in {"minimax-h3-comfyui-wuxi", "minimax-h3-comfyui-wenxi"} and video_count and not image_count:
        raise ValueError("该工作流使用参考视频时还需要一张参考图")
    if model == "minimax-h3-comfyui-max-10021" and audio_count and not image_count:
        raise ValueError("该工作流使用参考音频时还需要一张参考图")
    if model == "minimax-h3-comfyui-max":
        if prompt_text is not None and not prompt_text.strip():
            raise ValueError("MiniMax H3 ComfyUI Max 需要提示词")
        if not 0 <= image_count <= 9 or not 0 <= audio_count <= 3 or video_count:
            raise ValueError("MiniMax H3 ComfyUI Max 支持最多 9 张图片、3 段音频且不接受视频")
        seconds = _parameter(p, "seconds", "duration", default=None)
        if seconds is not None and not 3 <= int(seconds) <= 15:
            raise ValueError("MiniMax H3 ComfyUI Max 时长须为 3–15 秒")

    if model == "laohu-video-g-omni-1.2-flash-lowprice":
        if prompt_text is not None and not prompt_text.strip():
            raise ValueError("Laohu Video G Omni 1.2 Flash 需要提示词")
        if image_count > 10 or video_count > 1 or audio_count:
            raise ValueError("Laohu Video G Omni 1.2 Flash 最多接收 10 张图片和 1 个参考视频")
        if duration is not None and not 3 <= int(duration) <= 15:
            raise ValueError("Laohu Video G Omni 1.2 Flash 时长须为 3–15 秒")

    if model == "kling-v4-flash":
        if image_count > 10 or video_count > 5 or audio_count:
            raise ValueError("Kling 4 Flash 最多接收 10 张图片和 5 个参考视频")
        if duration is not None and not 3 <= int(duration) <= 20:
            raise ValueError("Kling 4 Flash 时长须为 3–20 秒")
        if resolution not in (None, "", "720p"):
            raise ValueError("Kling 4 Flash 仅支持 720p")
        if ratio not in (None, "", "16:9", "9:16", "1:1", "21:9"):
            raise ValueError("Kling 4 Flash 比例仅支持 16:9、9:16、1:1 或 21:9")

    if model in SEEDANCE_25_MODELS:
        if "-flash-" in model:
            if draft or resolution not in (None, "", "480p", "720p"):
                raise ValueError("Seedance 2.5 Flash 支持 480p、720p 正式生成")
            if model.endswith("-multi") and (image_count > 10 or video_count > 5 or audio_count > 5):
                raise ValueError("Seedance 2.5 Flash 最多支持 10 张图、5 段视频和 5 段音频")
        if draft and resolution != "480p":
            raise ValueError("Seedance 2.5 样片模式分辨率必须为 480p")
        if task_type:
            if not model.endswith("-multi"):
                raise ValueError("omni_reference_task_type 仅适用于 Seedance 2.5 多模态模型")
            if task_type not in {"reference", "edit", "extend", "auto"}:
                raise ValueError("omni_reference_task_type 仅支持 reference、edit、extend 或 auto")
            if task_type in {"edit", "extend"}:
                if video_count < 1 or ratio != "adaptive":
                    raise ValueError("Seedance 2.5 视频编辑/延长需要参考视频且比例为 adaptive")
            if task_type == "edit" and duration not in (-1, "-1"):
                raise ValueError("Seedance 2.5 视频编辑 duration 必须为 -1")

    if model in {"seedance-2.5-standard-draft-to-video", "seedance-2.5-global-standard-draft-to-video"}:
        draft_task_id = str(_parameter(p, "draft_task_id", default="") or "").strip()
        if not draft_task_id:
            raise ValueError("Seedance 样片成片需要填写 draft_task_id")
        if prompt_text is not None and prompt_text.strip():
            raise ValueError("Seedance 样片成片不接受提示词")
        if image_count or video_count or audio_count:
            raise ValueError("Seedance 样片成片不接受重复传入图片、视频或音频")

    if model in {'laohu-image-hy-v3.5-preview', 'mai-image-2-6', 'mai-image-2-6-flash'}:
        width, height = p.get('width'), p.get('height')
        if (width is None) != (height is None):
            raise ValueError('宽度和高度必须同时提供')
        if width is not None:
            limit = 8294400 if model.startswith('laohu-image-hy') else 2359296
            if width * height > limit:
                raise ValueError('输出宽高的总像素超过模型限制')
    if model.startswith('krea-v3-') and p.get('size'):
        import re
        match = re.fullmatch(r'(\d+)[xX*×](\d+)', str(p['size']))
        if not match:
            raise ValueError('Krea 尺寸应为宽×高像素')
        width, height = map(int, match.groups())
        if min(width, height) < 256 or max(width, height) > 4096:
            raise ValueError('Krea 尺寸超出每边256–4096限制')
    if model.startswith('kling-v4-') or model == 'kling-elements-advanced':
        if model in {'kling-v4-custom-element', 'kling-elements-advanced'}:
            image = counts.get('image',0); video = counts.get('video',0)
            if p.get('reference_type','image_refer') == 'image_refer':
                if not 2 <= image <= 4 or video:
                    raise ValueError('图片主体需要2–4张图片，不能混用视频')
            elif video != 1 or image:
                raise ValueError('视频主体需要一个视频，不能混用图片')
        if model == 'kling-v4-omni' and counts.get('image',0) + counts.get('video',0) > 15:
            raise ValueError('Kling 4 素材与主体合计不能超过15项')
