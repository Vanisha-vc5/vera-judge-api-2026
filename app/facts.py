import re
from .resolver import instant, items, obj, text


def digest_item(ctx):
    p = ctx.data
    key = p.get("top_item_id") or p.get("digest_item_id") or p.get("alert_id")
    if not key:
        if ctx.kind == "category_seasonal" and (season := clean(p.get("season"))):
            return next((d for d in items(ctx.category.get("digest"))
                         if obj(d).get("kind") == "seasonal"
                         and season.split()[0].casefold() in text(d.get("title")).casefold()), {})
        return obj(p.get("top_item"))
    return next((d for d in items(ctx.category.get("digest")) if obj(d).get("id") == key), {})


def active_offers(ctx):
    for raw in items(ctx.merchant.get("offers")):
        offer = obj(raw)
        if "offer_id" in ctx.data and (not text(ctx.data["offer_id"]) or offer.get("id") != ctx.data["offer_id"]):
            continue
        title = text(offer.get("title"))
        if not title or offer.get("status") != "active" or offer.get("ended"):
            continue
        start = offer.get("starts_at") or offer.get("started")
        end = offer.get("expires_at") or offer.get("ends_at") or offer.get("valid_until")
        if start and (not instant(start) or instant(start) > ctx.now):
            continue
        if end and (not instant(end) or instant(end) <= ctx.now):
            continue
        if re.search(r"\d+\s*%\s*off", title, re.I):
            continue
        yield title


def relevant_offer(ctx):
    if ctx.customer or ctx.kind in ("ipl_match_today", "seasonal_perf_dip", "supply_alert"):
        return ""
    topic = text(ctx.data.get("intent_topic")).lower()
    offers = list(active_offers(ctx))
    if "thali" in topic:
        return next((s for s in offers if "thali" in s.lower()), "")
    if ctx.kind in ("perf_dip", "perf_spike", "festival_upcoming", "offer_campaign"):
        return next((s for s in offers if "₹" in s), "")
    return ""


def metric(ctx):
    p = ctx.data
    changes = obj(obj(ctx.merchant.get("performance")).get("delta_7d"))
    label = text(p.get("metric"))
    choices = []
    for name in ("views", "calls", "directions", "leads", "ctr"):
        if label and name != label:
            continue
        current = name + "_pct" in changes and p.get("window", "7d") in ("7d", "7 days")
        value = changes.get(name + "_pct") if current else p.get("delta_pct") if label else None
        window = "7 days" if current else text(p.get("window"))
        if type(value) not in (int, float) or not window or not -1 <= value <= 1000:
            continue
        if (value > 0 if ctx.kind == "perf_spike" else value < 0):
            choices.append((abs(value), name, value, window))
    return max(choices)[1:] if choices else None


def percent(value):
    return f"{value * 100:.2f}".rstrip("0").rstrip(".") + "%"


def hindi(ctx):
    identity = obj((ctx.customer or ctx.merchant).get("identity"))
    pref = text(identity.get("language_pref")).lower()
    languages = items(identity.get("languages"))
    if not pref and languages:
        pref = text(languages[0]).lower()
    return pref.startswith(("hi", "hinglish")) and obj(ctx.category.get("voice")).get("code_mix") != "english_only"


def clean(value):
    return text(value).replace("_", " ").strip()


def when(value):
    dt = instant(value)
    return dt.strftime("%d %b %Y") if dt else ""
