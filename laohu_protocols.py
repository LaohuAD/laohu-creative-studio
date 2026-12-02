"""laohu 新协议的参数组合校验与 MiniMax V2 请求编码。"""
from copy import deepcopy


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
HEYGEN_AVATAR_MODELS = {"heygen-avatar-6", "heygen-avatar-6-turbo"}


def validate_parameters(model, parameters, counts=None, roles=None, metadata=None, prompt=None):
    p = parameters or {}
    counts, roles, metadata = counts or {}, roles or {}, metadata or {}
    validate_november_parameters(model, p, counts, roles, metadata, prompt)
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


def native_video_body(model, prompt, seconds, images, videos, audios, parameters):
    """Exact November contracts that do not use the legacy common video envelope."""
    p = deepcopy(parameters or {})
    normalized_model = str(model or "").strip().lower()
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

    if model in MINIMAX_WORKFLOW_MODELS or model == "minimax-h3-comfyui-max":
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
        body["seconds"] = str(_parameter(p, "seconds", "duration", default=seconds))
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
