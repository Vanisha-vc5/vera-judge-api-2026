"""Shared output checks. Dynamic facts are limited to registered renderers."""
import re
from .facts import active_offers, digest_item, metric, percent
from .resolver import eligible, items, obj, text


NUMBER = re.compile(r"\d+(?:\.\d+)?")


def numbers(value):
    return set(NUMBER.findall(str(value).replace(",", "")))


def supported_numbers(ctx, body):
    """Permit literal evidence plus the exact display conversions the rules perform."""
    identity = obj(ctx.merchant.get("identity"))
    sources = [identity.get("name"), ctx.data]
    if ctx.customer:
        sources += [obj(ctx.customer.get("identity")).get("name"),
                    obj(ctx.customer.get("preferences")).get("preferred_slots")]
    else:
        sources += [identity.get("owner_first_name"), digest_item(ctx), list(active_offers(ctx)),
                    ctx.merchant.get("subscription"), ctx.merchant.get("performance"),
                    ctx.merchant.get("customer_aggregate"), identity.get("locality")]
        if ctx.kind in ("perf_dip", "perf_spike", "seasonal_perf_dip") and (change := metric(ctx)):
            sources += [change[2], f"{abs(change[1])*100:.2f}".rstrip("0").rstrip(".")]
            ctr = obj(ctx.merchant.get("performance")).get("ctr")
            if type(ctr) in (float,int) and 0 <= ctr <= 1:
                sources.append(percent(ctr))
        if ctx.kind == "category_trend_movement":
            for raw in items(ctx.category.get("trend_signals")):
                trend = obj(raw)
                delta = trend.get("delta_yoy")
                if (trend.get("query") == ctx.data.get("query")
                        and type(delta) in (int, float) and 0 < delta <= 100):
                    sources.append(f"{delta:.0%}")
    return numbers(body) <= set().union(*(numbers(v) for v in sources))


def safe_copy(ctx, body, cta):
    if not body.strip() or len(body) > 750 or re.search(r"https?://|www\.|[\x00-\x08]", body, re.I):
        return False
    if body.count("?") != (0 if cta == "none" else 1):
        return False
    if not ctx:
        return True
    if not supported_numbers(ctx, body):
        return False
    voice = obj(ctx.category.get("voice"))
    forbidden = ["guaranteed", "miracle", "100% safe", "permanent results", "instant transformation"]
    for key in ("vocab_taboo", "taboos"):
        forbidden.extend(text(v).split(" (")[0] for v in items(voice.get(key)))
    if any(word and word.casefold() in body.casefold() for word in forbidden):
        return False
    if ctx.customer:
        relation = obj(ctx.customer.get("relationship"))
        private = items(relation.get("chronic_conditions")) + items(ctx.data.get("molecule_list"))
        if any(text(w) and text(w).casefold() in body.casefold() for w in private):
            return False
    if "₹" in body:
        allowed = list(active_offers(ctx)) if not ctx.customer else []
        for title in allowed:
            body = body.replace(title, "")
        if "₹" in body:
            return False
    return True


def valid_action(ctx, action):
    from .composer import valid_draft
    from .schemas import Draft
    return (eligible(ctx) and action.send_as == ("merchant_on_behalf" if ctx.customer else "vera")
            and action.merchant_id == ctx.merchant["merchant_id"]
            and action.customer_id == (ctx.customer or {}).get("customer_id")
            and action.trigger_id == ctx.trigger["id"]
            and action.suppression_key == text(ctx.trigger["suppression_key"])
            and valid_draft(ctx, Draft.model_validate(action.model_dump())))
