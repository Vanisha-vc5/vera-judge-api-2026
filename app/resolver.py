from dataclasses import dataclass
from datetime import datetime, date, UTC

from .database import fetch


def obj(value):
    return value if isinstance(value, dict) else {}


def text(value):
    return value.strip() if isinstance(value, str) else ""


def instant(value):
    try:
        if len(text(value)) == 10:
            return datetime.combine(date.fromisoformat(value), datetime.min.time(), UTC)
        dt = datetime.fromisoformat(text(value))
        return dt if dt.tzinfo else None
    except ValueError:
        return None


@dataclass
class Contexts:
    category: dict
    merchant: dict
    trigger: dict
    customer: dict | None


    now: datetime | None = None
    review_kind: str = ''

    @property
    def kind(self):
        return text(self.trigger.get("kind"))

    @property
    def data(self):
        return obj(self.trigger.get("payload"))

    @property
    def slug(self):
        return self.category.get("slug")


def items(value):
    return value if isinstance(value, list) else []


PURPOSE = {
    "recall_due": "recall_reminders", "appointment_tomorrow": "appointment_reminders",
    "chronic_refill_due": "refill_reminders", "customer_lapsed_hard": "winback_offers",
    "customer_lapsed_soft": "winback_offers", "wedding_package_followup": "bridal_package_followup",
    "bridal_followup": "bridal_package_followup", "trial_followup": "kids_program_updates",
}


def consented(customer, kind, now):
    consent = obj(customer.get("consent"))
    prefs = obj(customer.get("preferences"))
    opted = instant(consent.get("opted_in_at"))
    expires = instant(consent.get("expires_at"))
    required = PURPOSE.get(kind)
    channel = prefs.get("channel", "whatsapp")
    allowed = ["whatsapp"]
    if kind == "chronic_refill_due":
        allowed.append("whatsapp_via_son")
    if kind == "trial_followup":
        allowed = ["whatsapp_via_parent"]
    status = consent.get("status", "active")
    return bool(required and required in items(consent.get("scope"))
                and opted and opted <= now and status in ("active", "granted", "opted_in")
                and (consent.get("expires_at") is None or (expires and expires > now))
                and not any(consent.get(k) for k in ("revoked_at", "opted_out_at", "revoked", "opted_out"))
                and consent.get("active", True) is True and consent.get("opted_in", True) is True
                and channel in allowed and prefs.get("reminder_opt_in", True) is True
                and customer.get("state") not in ("churned", "blocked", "opted_out", "inactive")
                and not customer.get("opted_out"))


def history_blocks(ctx):
    recipient = ctx.customer or ctx.merchant
    history = [obj(e) for e in items(recipient.get("conversation_history"))]
    for event in history:
        if event.get("engagement") in ("unsubscribed", "opted_out", "stop"):
            return True
        if event.get("from") in ("merchant", "customer") and text(event.get("body")).casefold().strip(".!") in ("stop", "unsubscribe", "stop messaging me"):
            return True
    return (ctx.kind not in ("supply_alert", "regulation_change", "appointment_tomorrow")
            and len(history) >= 3 and all(e.get("engagement") in ("ignored", "merchant_no_reply")
                                         for e in history[-3:]))


def associated(ctx):
    mid = text(ctx.merchant.get("merchant_id"))
    cid = text(ctx.customer.get("customer_id")) if ctx.customer is not None else None
    t, data = ctx.trigger, ctx.data
    expiry = instant(t.get("expires_at"))
    if not (type(t.get("urgency", 1)) is int and 1 <= t.get("urgency", 1) <= 5
            and ctx.now and expiry and expiry > ctx.now and text(t.get("suppression_key"))
            and mid and text(ctx.slug) and ctx.slug == ctx.merchant.get("category_slug")
            and data.get("category", ctx.slug) == ctx.slug and ctx.kind):
        return False
    if (t.get("merchant_id", data.get("merchant_id")) != mid or data.get("merchant_id", mid) != mid
            or t.get("customer_id", data.get("customer_id")) != cid or data.get("customer_id", cid) != cid):
        return False
    if history_blocks(ctx):
        return False
    if ctx.customer is None:
        return t.get("scope") == "merchant" and ctx.kind not in PURPOSE
    return bool(cid and t.get("scope") == "customer" and ctx.customer.get("merchant_id") == mid)


def eligible(ctx):
    return associated(ctx) and (ctx.customer is None or consented(ctx.customer, ctx.kind, ctx.now))


def route(ctx):
    """Choose a recipient before ranking. Never pass customer fields to merchant copy."""
    if not associated(ctx):
        return None
    c = ctx.customer
    if c is None or consented(c, ctx.kind, ctx.now):
        return ctx
    purpose = PURPOSE.get(ctx.kind)
    consent = obj(c.get("consent"))
    if not purpose or purpose in items(consent.get("scope")):
        return None
    # Missing purpose permits a general merchant review only. Respect explicit withdrawals.
    if (c.get("opted_out") or c.get("state") in ("blocked", "opted_out")
            or any(consent.get(k) for k in ("revoked_at", "revoked", "opted_out_at", "opted_out"))
            or consent.get("active", True) is not True or consent.get("opted_in", True) is not True
            or consent.get("status", "active") not in ("active", "granted", "opted_in")):
        return None
    if consent.get("opted_in_at") is not None:
        opted = instant(consent["opted_in_at"])
        if not opted or opted > ctx.now:
            return None
    if consent.get("expires_at") is not None:
        expiry = instant(consent["expires_at"])
        if not expiry or expiry <= ctx.now:
            return None
    # A detailed clinical reminder with no permission record must stay private.
    if not consent and ctx.kind in ("recall_due", "chronic_refill_due") and (
            ctx.data.get("service_due") or ctx.data.get("molecule_list")):
        return None
    trigger = {key: ctx.trigger[key] for key in ("id", "suppression_key", "expires_at") if key in ctx.trigger}
    trigger.update(scope="merchant", merchant_id=ctx.merchant["merchant_id"],
                   kind="outreach_review", urgency=1, payload={})
    review = Contexts(ctx.category, ctx.merchant, trigger, None, ctx.now, review_kind=ctx.kind)
    return review if eligible(review) else None


def resolve(db, trigger, now):
    data = obj(trigger.get("payload"))
    merchant = fetch(db, "merchant", trigger.get("merchant_id", data.get("merchant_id")))
    if not merchant:
        return
    category = fetch(db, "category", merchant.get("category_slug"))
    if not category:
        return
    cid = trigger.get("customer_id", data.get("customer_id"))
    ctx = Contexts(category, merchant, trigger, fetch(db, "customer", cid), now)
    return route(ctx)
