"""Rank supported opportunities before reserving a conversation in SQLite."""
from uuid import uuid4
import hashlib
import json

from .database import blocked, fetch, log_event
from .facts import digest_item, metric, relevant_offer
from .quality import valid_action
from .resolver import instant, resolve, text, items, obj
from .schemas import Action, Actions

DAY = 86400


def history(ctx):
    recipient = ctx.customer or ctx.merchant
    return [obj(e) for e in items(recipient.get("conversation_history"))]


def score(ctx):
    """Return signed contributions so decisions can be inspected independently."""
    parts = {"urgency": 10 * ctx.trigger.get("urgency", 1)}
    remaining = (instant(ctx.trigger["expires_at"]) - ctx.now).total_seconds()
    if remaining <= DAY:
        parts["deadline"] = 8
    if ctx.kind in ("supply_alert", "regulation_change"):
        parts["compliance"] = 12
    if ctx.kind == "active_planning_intent":
        parts["requested"] = 12
    if ctx.kind in ("perf_dip", "perf_spike", "seasonal_perf_dip") and (change := metric(ctx)):
        parts["change"] = min(9, round(abs(change[1]) * 20))
        if ctx.data.get("placeholder") and abs(change[1]) < .10:
            parts["minor"] = -15
    if relevant_offer(ctx):
        parts["offer"] = 3
    item = digest_item(ctx)
    if item:
        parts["category"] = 4
        if item.get("patient_segment") == "high_risk_adults" and "high_risk_adult_cohort" in items(ctx.merchant.get("signals")):
            parts["cohort"] = 7
    if ctx.customer and text(ctx.customer.get("state")).startswith("lapsed"):
        parts["relationship"] = 3
    recent = history(ctx)[-3:]
    missed = sum(e.get("engagement") in ("ignored", "merchant_no_reply") for e in recent)
    if missed:
        parts["fatigue"] = -5 * missed
    if recent and recent[-1].get("engagement") in ("intent_action", "merchant_replied", "intent_question"):
        parts["engaged"] = 3
    if ctx.data.get("placeholder"):
        parts["sparse"] = -6
    return parts


def fingerprint(ctx, draft):
    topic = draft.template_name.rsplit("_", 2)[0]
    value = draft.template_params[1]
    if topic.startswith("vera_fallback"):
        value = draft.template_params[1:]
    elif topic == "vera_digest":
        value = text(digest_item(ctx).get("title")).casefold()
    elif ctx.kind in ("perf_dip", "perf_spike", "seasonal_perf_dip"):
        value = metric(ctx)
    elif ctx.kind == "recall_due":
        value = (ctx.data.get("service_due"), ctx.data.get("due_date"))
    elif ctx.kind in ("customer_lapsed_soft", "customer_lapsed_hard"):
        value = (ctx.kind, obj(ctx.customer.get("relationship")).get("last_visit"))
    return topic, hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def suppressed(db, ctx, draft, topic, fact):
    mid, cid = ctx.merchant["merchant_id"], (ctx.customer or {}).get("customer_id")
    token = text(ctx.trigger["suppression_key"])
    now = ctx.now.timestamp()
    if blocked(db, mid, cid, ctx.now):
        return True
    for event in history(ctx):
        ts = instant(event.get("ts"))
        if ts and now-ts.timestamp() > 7*DAY:
            continue
        body = text(event.get("body")).casefold()
        headline = text(digest_item(ctx).get("title")).casefold()
        if (event.get("suppression_key") == token or draft.template_params[1].casefold() in body
                or (headline and headline in body)):
            return True
    previous = db.execute("""SELECT d.*,c.state,c.blocked_until FROM deliveries d
        JOIN conversations c ON c.id=d.conversation WHERE c.merchant=? AND c.customer IS ?
        AND (d.topic=? OR d.token=? OR d.fact=?) ORDER BY d.sent DESC""", (mid, cid, topic, token, fact)).fetchall()
    for row in previous:
        if row["topic"] == topic and topic in ("vera_offer", "vera_demand") and now-row["sent"] < 2*DAY and row["state"] != "wait":
            return True
        if row["state"] == "wait" and row["blocked_until"] <= now and row["token"] == token:
            # Allow one fresh conversation after a pause, never a recurring reminder.
            return sum(p["token"] == token for p in previous) > 1
        if row["token"] == token:
            return True
        if row["fact"] == fact and (topic in ("merchant_recall", "vera_digest") or now-row["sent"] < 7*DAY):
            return True
        if row["topic"] == topic and row["state"] == "declined" and now-row["sent"] < 7*DAY:
            return True
    return db.execute("SELECT 1 FROM suppressions WHERE merchant=? AND customer=? AND token=?",
                      (mid, cid or "", token)).fetchone() is not None


def candidates(db, tick, composer):
    for key in sorted(set(tick.available_triggers)):
        trigger = fetch(db, "trigger", key)
        if not trigger:
            continue
        urgency = trigger.get("urgency", 1)
        if type(urgency) is not int or not 1 <= urgency <= 5:
            continue
        ctx = resolve(db, trigger, tick.now)
        if not ctx:
            continue
        draft = composer.compose(ctx)
        if not draft:
            continue
        mid = ctx.merchant["merchant_id"]
        cid = (ctx.customer or {}).get("customer_id")
        action = Action(**draft.model_dump(), conversation_id="conv_" + uuid4().hex,
                        merchant_id=mid, customer_id=cid, send_as="merchant_on_behalf" if cid else "vera",
                        trigger_id=key, suppression_key=text(trigger["suppression_key"]))
        if not valid_action(ctx, action):
            continue
        topic, fact = fingerprint(ctx, draft)
        if suppressed(db, ctx, draft, topic, fact):
            continue
        points = sum(score(ctx).values())
        if draft.template_name.startswith("vera_fallback_"):
            # Keep supported primary opportunities ahead of any merchant check-in.
            # A small change can justify a question, never a claim of a spike.
            if any(e.get("engagement") in ("ignored", "merchant_no_reply") for e in history(ctx)[-1:]):
                continue
            points = 0.5
        if points > 0:
            yield points, action, topic, fact


def select_actions(db, tick, composer):
    actions, recipients = [], set()
    ranked = sorted(candidates(db, tick, composer), key=lambda entry: -entry[0])
    for _, action, topic, fact in ranked:
        mid, cid, conv = action.merchant_id, action.customer_id, action.conversation_id
        if (mid, cid) in recipients:
            continue
        recipients.add((mid, cid))
        now = tick.now.timestamp()
        db.execute("INSERT OR IGNORE INTO suppressions VALUES (?,?,?)", (mid, cid or "", action.suppression_key))
        db.execute("INSERT INTO conversations VALUES (?,?,?,?,?,?,?)",
                   (conv, mid, cid, action.trigger_id, "open", now, now + DAY))
        db.execute("INSERT INTO deliveries VALUES (?,?,?,?,?)", (conv, action.suppression_key, fact, topic, now))
        log_event(db, conv, 1, action.send_as, tick.now, action)
        actions.append(action)
        if len(actions) == 20:
            break
    return Actions(actions=actions)
