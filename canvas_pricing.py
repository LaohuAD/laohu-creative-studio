"""报价数据处理。金额只来自供应商或有来源的价目，不执行生成或媒体操作。"""
import asyncio
from decimal import Decimal, InvalidOperation
import ipaddress
import math
import re
import time
from urllib.parse import urlsplit

import httpx

PRICE_PAGE = "https://api.lao-hu.com/pricing"
_price_cards = {}
_prices_expire_at = 0
_prices_loaded_at = 0
_prices_lock = asyncio.Lock()
_prices_checked_at = None
_prices_stale = False


# Only the provider's public billing fields leave this module. Observed parameters
# can include other users' titles, URLs and task IDs, even in the public feed.
_PRICE_KEYS = {"resolution", "quality", "reference", "duration", "audio", "input_video_count", "speed", "max_mode"}
_DIMENSIONS = {"p": "input", "c": "output", "cr": "cache_read", "cc": "cache_write", "cc1h": "cache_write_1h"}


def _tier_rates(expression):
    """Recognize published linear tiers without executing provider expressions."""
    if not isinstance(expression, str) or len(expression) > 4096:
        return []
    branches = expression.split("?")
    if len(branches) > 2:
        return []
    tiers = branches[-1].split(":")
    if len(tiers) != len(branches):
        return []
    threshold = None
    if len(tiers) == 2:
        condition = branches[0].strip()
        length = re.fullmatch(r"len\s*(<=?)\s*(\d+)", condition)
        if length:
            threshold = int(length[2]) - (length[1] == "<")
        elif 'hour("Asia/Shanghai")' not in condition:
            return []
    rows = []
    for index, tier in enumerate(tiers):
        match = re.fullmatch(r'tier\("(standard|long_context|peak|offpeak)",\s*([^()]+)\)', tier.strip())
        if not match:
            return []
        name, terms = match.groups()
        expected = ("standard", "long_context") if threshold is not None or len(tiers) == 1 else ("peak", "offpeak")
        if name != expected[index]:
            return []
        rates = {}
        for term in terms.split("+"):
            pair = re.fullmatch(r"(p|c|cr|cc|cc1h)\s*\*\s*(\d+(?:\.\d+)?)", term.strip())
            if not pair or pair[1] in rates or money(pair[2]) is None:
                return []
            rates[pair[1]] = float(pair[2])
        if not {"p", "c"} <= rates.keys():
            return []
        limits = {}
        if threshold is not None:
            limits = {"tier_basis": "input", **({"start": threshold + 1} if index else {"end": threshold})}
        # Time-based prices are shown as a range. Do not predict the settlement time.
        rows.extend(dict(dimension=_DIMENSIONS[key], price=value, tier=name, **limits)
                    for key, value in rates.items())
    return rows


def _token_rates(row):
    rates = row.get("rh_llm_prices") or {}
    if isinstance(rates, dict) and rates.get("currency") == "CNY" and rates.get("rows"):
        return [{**{k: item[k] for k in ("dimension", "tier_basis", "start", "end") if k in item},
                 "price": float(item["price"])}
                for item in rates["rows"] if isinstance(item, dict) and money(item.get("price")) is not None
                and all(type(item[k]) is int and item[k] >= 0 for k in ("start", "end") if k in item)]
    if row.get("quota_type") != 0 or row.get("tags") != "llm":
        return []
    if row.get("billing_mode") == "tiered_expr":
        return _tier_rates(row.get("billing_expr"))
    if row.get("billing_mode") or row.get("billing_expr"):
        return []
    # Laohu's CNY display uses 500,000 quota units per yuan. The completion
    # and cache ratios are relative to the input price, not absolute prices.
    ratio = money(row.get("model_ratio"))
    if not ratio:
        return []
    return [dict(dimension=key, price=float(2 * ratio * factor))
            for key, factor in (("input", Decimal(1)), ("output", money(row.get("completion_ratio"))),
                                ("cache_read", money(row.get("cache_ratio"))),
                                ("cache_write", money(row.get("create_cache_ratio")))) if factor is not None]


def _price_row(item, source=None):
    if not isinstance(item, dict) or money(item.get("price_cny")) is None:
        return None
    params = item.get("params") or {}
    if not isinstance(params, dict) or (source or item.get("source")) not in ("history", "estimate", "tariff", "quote"):
        return None
    result = {"params": {}, "source": source or item.get("source"), "price_cny": float(item["price_cny"])}
    for key in ("low_cny", "high_cny"):
        if money(item.get(key)) is not None:
            result[key] = float(item[key])
    for key, value in params.items():
        key = {"metadata.resolution": "resolution", "metadata.quality": "quality", "seconds": "duration"}.get(key, key)
        if key in _PRICE_KEYS and re.fullmatch(r"[\w.-]{1,24}", str(value), re.ASCII):
            result["params"][key] = value
        else:
            result["incomplete"] = True
    return result


def laohu_public_catalog(payload):
    """Map the public price feed by exact ID, keeping tariff and sample units separate."""
    if not isinstance(payload, dict) or payload.get("success") is False or not isinstance(payload.get("data"), list):
        raise ValueError("Missing price catalog")
    cards = {}
    for row in payload["data"]:
        if not isinstance(row, dict) or not isinstance(row.get("model_name"), str):
            continue
        model = row["model_name"]
        basis = row.get("billing_basis")
        if (not model or not isinstance(basis, dict) or not isinstance(basis.get("drivers"), list)
                or not all(isinstance(key, str) for key in basis["drivers"])):
            continue
        card = cards[model] = {"billing_basis": {k: basis[k] for k in ("unit", "drivers", "settlement") if k in basis}}
        rates = _token_rates(row)
        if rates:
            card["rh_llm_prices"] = {"currency": "CNY", "rows": rates}
            continue
        if (model in {"whisper-1", "mai-transcribe-2.5"} and row.get("quota_type") == 0
                and "1 minute = 1000 tokens" in str(row.get("description")) and money(row.get("model_ratio"))
                and not row.get("billing_mode")):
            card["minute_cny"] = float(money(row["model_ratio"]) / 500)
            continue
        table = row.get("price_table") or {}
        if not isinstance(table, dict):
            continue
        per = table.get("per")
        rows = [entry for item in table.get("rows") or [] if (entry := _price_row(item))]
        if (row.get("billing_mode") == "tenant_fixed_cny" and row.get("quota_type") == 1
                and basis.get("unit") == "generation" and not basis["drivers"] and money(row.get("model_price"))):
            per, rows = "request", [{"source": "tariff", "params": {}, "price_cny": float(row["model_price"])}]
        observed = (payload.get("observed_prices") or {}).get(model) or {}
        # A per-second range can conceal different fixed totals for 5, 10 and 15 s.
        if (observed.get("source") == "fixed" and observed.get("unit") == "request"
                and per == "second" and any(item.get("high_cny") for item in rows)):
            fixed = [_price_row(item, "tariff") for item in observed.get("entries") or []]
            if fixed and all(item and not item.get("incomplete") and "duration" in item["params"] for item in fixed):
                per, rows = "request", fixed
        if not rows and model.startswith(("suno-", "midjourney-")):
            estimates = (payload.get("price_estimates") or {}).get(model) or {}
            samples = estimates.get("entries") if estimates.get("status") == "ready" else None
            per = "request"
            rows = [entry for item in samples or observed.get("entries") or []
                    if (entry := _price_row(item, "history")) and entry["price_cny"] > 0]
        if rows and per in {"request", "second"}:
            card["price_table"] = {"per": per, "rows": rows}
            if table.get("unpriced"):
                card["price_table"]["partial"] = True
    if not cards:
        raise ValueError("Empty price catalog")
    return cards


def laohu_price_status():
    return {"status": "unavailable" if not _price_cards else "stale" if _prices_stale else "ready",
            "checked_at": _prices_checked_at}


async def laohu_price_cards(*, refresh=False):
    """Public rates, shared across requests. No prompts, account keys or media."""
    global _price_cards, _prices_expire_at, _prices_loaded_at, _prices_checked_at, _prices_stale
    requested_at = time.monotonic()
    async with _prices_lock:
        # Coalesce simultaneous refreshes, including requests from embedded canvases.
        if time.monotonic() < _prices_expire_at and (not refresh or _prices_loaded_at >= requested_at):
            return _price_cards
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(15, connect=12), follow_redirects=False) as client:
                for delay in (0, 2, 5):
                    if delay:
                        await asyncio.sleep(delay)
                    try:
                        response = await client.get("https://api.lao-hu.com/api/pricing")
                        response.raise_for_status()
                        break
                    except httpx.TransportError:
                        if delay == 5:
                            raise
                _price_cards = laohu_public_catalog(response.json())
            _prices_stale = False
            _prices_checked_at = int(time.time())
            _prices_loaded_at = time.monotonic()
            _prices_expire_at = _prices_loaded_at + 300
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            _prices_stale = True
            if time.monotonic() - _prices_loaded_at > 1200:
                _price_cards = {}
            _prices_expire_at = time.monotonic() + 15
        return _price_cards


def unavailable(code='unavailable', reason='本次费用只能在完成后结算'):
    return {'estimate_available': False, 'reason_code': code, 'reason': reason}


def money(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
        return number if number.is_finite() and 0 <= number <= Decimal("1e15") else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def normalize_quote(raw, count=1):
    if not isinstance(raw, dict) or raw.get('estimate_available') is not True:
        return unavailable()
    amount = money(raw.get('amount'))
    currency = str(raw.get('currency') or '').strip()
    currency = {'¥': 'CNY', '￥': 'CNY', 'RMB': 'CNY', '$': 'USD'}.get(currency, currency)
    if amount is None or currency not in {'CNY', 'USD', 'EUR', 'RH Coin'}:
        return unavailable('invalid_quote', '平台未返回有效金额与计费单位')
    result = {'estimate_available': True, 'amount': float(amount * count), 'currency': currency,
              'approximate': raw.get('approximate') is not False,
              'confidence': str(raw.get('confidence') or 'low'),
              'basis': str(raw.get('basis') or 'history'), 'count': count}
    interval = raw.get('range')
    if isinstance(interval, dict):
        low, high = money(interval.get('low')), money(interval.get('high'))
        if low is not None and high is not None and low <= amount <= high:
            result['range'] = {'low': float(low * count), 'high': float(high * count)}
    return result


def remote_reference(value):
    """只接受已有公网 HTTP(S) 地址；绝不为查询而上传或伪造 URL。"""
    if not isinstance(value, str):
        return False
    try:
        url = urlsplit(value)
        host = url.hostname or ''
        if url.scheme not in {'http', 'https'} or not host or url.username or url.password:
            return False
        if host.lower() == 'localhost' or host.lower().endswith(('.localhost', '.local', '.internal')):
            return False
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return '.' in host
    except ValueError:
        return False


def text_reference_quote(card, prompt, system_prompt, parameters, count):
    rates = card.get("rh_llm_prices") or {}
    if rates.get("currency") != "CNY":
        return unavailable("no_public_rate", "中转站未提供可核对的文本输入与输出单价")
    text = prompt + system_prompt
    ascii_count = sum(char.isascii() for char in text)
    input_tokens = math.ceil(ascii_count / 4) + len(text) - ascii_count + 8
    output_budget = next((parameters[key] for key in
                          ("max_output_tokens", "max_completion_tokens", "max_tokens")
                          if isinstance(parameters.get(key), int) and parameters[key] > 0), 512)
    selected = {"input": [], "output": []}
    for row in rates.get("rows", []):
        rate = money(row.get("price"))
        dimension = row.get("dimension")
        if dimension not in selected or rate is None:
            continue
        if row.get("tier_basis") not in (None, "input"):
            return unavailable("usage", "当前文本阶梯依赖运行后才能确定的用量")
        if row.get("start", 0) <= input_tokens <= (row.get("end") or math.inf):
            selected[dimension].append(rate)
    if not all(selected.values()):
        return unavailable("no_public_rate", "中转站未提供此输入档位的完整单价")
    low = min(selected["input"]) * input_tokens / 1_000_000
    high = (max(selected["input"]) * input_tokens + max(selected["output"]) * output_budget) / 1_000_000
    quote = normalize_quote(dict(estimate_available=True, amount=high, currency="CNY",
                                 range={"low": low, "high": high}, basis="text_budget"), count)
    return {**quote, "input_tokens_estimated": input_tokens, "output_token_budget": output_budget,
            "time_tiered": any(row.get("tier") == "peak" for row in rates.get("rows", [])),
            "source_url": PRICE_PAGE}


def tariff_reference_quote(card, parameters, drivers, count):
    """Use explicit tariff rows only when every pricing dimension is accounted for."""
    basis = card.get("billing_basis") or {}
    table = card.get("price_table") or {}
    if basis.get("settlement") or table.get("per") not in {"second", "request"}:
        return None
    required = set(basis.get("drivers") or [])
    if table["per"] == "second":
        required.discard("duration")
    if not required <= set(drivers):
        return None
    def same(a, b):
        return str(a).strip().lower() == str(b).strip().lower()
    candidates = []
    for row in table.get("rows") or []:
        params = row.get("params") or {}
        amount = money(row.get("price_cny"))
        if (row.get("source") == "tariff" and amount is not None and not row.get("incomplete")
                and all(money(row.get(key, amount)) == amount for key in ("low_cny", "high_cny"))
                and required <= set(params)
                and all(key in parameters and same(parameters[key], value) for key, value in params.items())):
            candidates.append(amount)
    if len(set(candidates)) != 1:
        return None
    duration = money(parameters.get("duration")) if table["per"] == "second" else Decimal(1)
    if not duration:
        return None
    value = normalize_quote(dict(estimate_available=True, amount=candidates[0] * duration,
                                 currency="CNY", basis="catalog"), count)
    return {**value, "source_url": PRICE_PAGE}


def video_reference_quote(card, parameters, count):
    """Use the public per-second history for matching text-only video settings."""
    table = card.get("price_table") or {}
    basis = card.get("billing_basis") or {}
    if table.get("per") != "second" or set(basis.get("drivers") or []) != {"duration", "resolution"}:
        return None
    duration = money(parameters.get("duration"))
    resolution = str(parameters.get("resolution") or "").lower()
    rows = [row for row in table.get("rows", [])
            if not row.get("incomplete") and row.get("source") in {"history", "estimate", "quote"}
            and set(row.get("params") or {}) == {"resolution"}
            and str(row["params"]["resolution"]).lower() == resolution]
    if not duration or duration == 0 or len(rows) != 1:
        return None
    amount = money(rows[0].get("price_cny"))
    if amount is None or amount == 0:
        return None
    low = money(rows[0].get("low_cny"))
    high = money(rows[0].get("high_cny"))
    return {**normalize_quote({
        "estimate_available": True, "amount": amount * duration, "currency": "CNY",
        "basis": "catalog_history", "confidence": "low",
        "range": {"low": (amount if low is None else low) * duration,
                  "high": (amount if high is None else high) * duration},
    }, count), "source_url": PRICE_PAGE}


def image_reference_quote(card, parameters, reference, count):
    """Use the published history for the same image mode and price-defining settings."""
    table = card.get("price_table") or {}
    basis = card.get("billing_basis") or {}
    if table.get("per") != "request" or basis.get("unit") != "image":
        return None
    values = {**parameters, "reference": "image" if reference else "none"}
    drivers = {"reference" if key == "reference_input" else key
               for key in basis.get("drivers") or []} | {"reference"}
    matches = []
    for row in table.get("rows") or []:
        params = row.get("params") or {}
        if (row.get("source") == "history" and not row.get("incomplete") and drivers <= params.keys()
                and all(str(values.get(key, "")).lower() == str(value).lower()
                        for key, value in params.items())):
            matches.append(row)
    if not matches:
        return None
    specificity = max(len(row["params"]) for row in matches)
    matched = [row for row in matches if len(row["params"]) == specificity]
    if len(matched) != 1:
        return None
    row = matched[0]
    typical = money(row.get("price_cny"))
    if not typical:
        return None
    low = money(row.get("low_cny"))
    high = money(row.get("high_cny"))
    return {**normalize_quote(dict(estimate_available=True, amount=typical, currency="CNY",
                                   basis="catalog_history", confidence="low",
                                   range={"low": typical if low is None else low,
                                          "high": typical if high is None else high}), count),
            "source_url": PRICE_PAGE}


def static_quote(catalog, provider_id, model_id, parameters, prompt='', count=1):
    """静态索引只作为参考；不把动态、公式、账号配额当成固定金额。"""
    entries = catalog.get('entries') or {}
    record = entries.get(f'{provider_id}:{model_id}') or entries.get(f'{provider_id}::{model_id}') or {}
    if not record and (catalog.get('provider_defaults', {}).get(provider_id) or {}).get('status') == 'account':
        return unavailable('usage', '按账号套餐、积分或额度结算，暂无本次人民币报价')
    amount = money(record.get('amount'))
    if record.get('status') not in {'confirmed', 'free'} or not record.get('source_url') or amount is None:
        return unavailable('unsupported', '此平台尚无可用的本次费用预估')
    unit = record.get('unit')
    quantity = Decimal(1)
    if unit in {'video_second', 'audio_second', 'video_5_seconds'}:
        duration = money(parameters.get('duration', parameters.get('seconds')))
        if not duration:
            return unavailable('missing_duration', '需要确定时长才能估价')
        quantity = duration / (5 if unit == 'video_5_seconds' else 1)
    elif unit == 'thousand_characters':
        # 原索引未声明进位规则，不能把字符比例推算冒充可靠价格。
        return unavailable('usage', '按实际字符用量结算；可在价格对比查看单价')
    elif unit == 'image':
        quantity = money(parameters.get('count', 1)) or Decimal(1)
    elif unit not in {'run', 'music_run'}:
        return unavailable('usage', '按实际用量结算；可在价格对比查看单价')
    result = normalize_quote({'estimate_available': True, 'amount': amount * quantity,
                'currency': record.get('currency') or catalog.get('currency') or 'CNY',
                'approximate': True, 'confidence': 'low', 'basis': 'catalog'}, count)
    result.update(source_url=record['source_url'], checked_at=record.get('checked_at') or catalog.get('updated_at'))
    return result


def settled_usage(raw):
    """只提取供应商已返回的结算 usage；不把 cost、预扣或 Token 数当作实扣。"""
    if not isinstance(raw, dict):
        return None
    for item in (raw, raw.get('data'), raw.get('task')):
        usage = item.get('usage') if isinstance(item, dict) else None
        if not isinstance(usage, dict):
            continue
        value = normalize_quote(dict(usage, estimate_available=True, approximate=False, basis='settled'))
        if value['estimate_available']:
            return {key: value[key] for key in ('amount', 'currency')}
    return None


def has_unready_media(value):
    """Protect media fields embedded in model-specific metadata."""
    if isinstance(value, dict):
        for key, item in value.items():
            name = key.lower()
            if name.endswith(("_url", "_urls")) or name in {"url", "audiofilepath", "images"}:
                items = item if isinstance(item, list) else [item]
                if any(part and isinstance(part, str) and not remote_reference(part) for part in items):
                    return True
            if has_unready_media(item):
                return True
    elif isinstance(value, list):
        return any(has_unready_media(item) for item in value)
    return False


def combine_quotes(steps):
    known = [item for item in steps if item.get("estimate_available")]
    unknown = len(steps) - len(known)
    if not known:
        if len(steps) == 1:
            return {key: value for key, value in steps[0].items() if key != "node_id"}
        return unavailable("dependent_inputs" if steps else "missing_input",
                           "当前流程没有可汇总的费用")
    if len({item["currency"] for item in known}) != 1:
        return unavailable("mixed_currency", "流程费用包含不同计费单位，不能相加")
    if len(known) == 1 and not unknown:
        return {key: value for key, value in known[0].items() if key != "node_id"}
    amount = sum(item["amount"] for item in known)
    currency = known[0]["currency"]
    if unknown:
        return {**unavailable("partial", "部分步骤尚无法估价"),
                "known_amount": amount, "currency": currency, "unknown_count": unknown}
    return normalize_quote({
        "estimate_available": True, "amount": amount, "currency": currency,
        "approximate": any(item.get("approximate") for item in known),
        "basis": "aggregate",
        "range": {bound: sum((item.get("range") or {}).get(bound, item["amount"]) for item in known)
                  for bound in ("low", "high")},
    })


def execution_settlement(request, result):
    """Extract only explicit money on the current supplier response."""
    if request.get("provider_id") != "ai-money" or not isinstance(result, dict):
        return None
    for candidate in (result, result.get("raw"), {"usage": result.get("raw_usage")},
                      {"usage": result.get("settled_usage")}):
        charge = settled_usage(candidate)
        if charge is not None:
            return charge
    return None
