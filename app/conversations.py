import json
import re
from typing import Protocol

from .composer import plan_for, render
from .database import fetch, log_event
from .facts import active_offers, digest_item, hindi
from .quality import safe_copy
from .resolver import Contexts, resolve, text, obj
from .schemas import Decision, End, Reply, Send, Wait
from .sessions import session

PATTERNS = [
    ("stop", r"stop|unsubscribe|opt[ -]?out|(?:do not|don['’]?t) (?:message|contact|text|send|call)|band kar(?:o|do)|band kar do|mat bhej\w*|(?:message|call|contact) mat kar\w*|remove me|leave me alone|बंद करो|मत भेजो"),
    ("auto", r"thank(?:s| you) for (?:contacting|reaching|messaging|getting in touch)|auto[ -]?reply|automated (?:message|assistant)|respond shortly"),
    ("away", r"out of (?:the )?office|on leave|away from (?:my|the) (?:desk|office)|currently closed"),
    ("wait", r"not now|later|busy|give me time|tomorrow|next week|wait|baad me(?:in|n)?|abhi nah?i|kal karna|hold on|अभी नहीं|बाद में"),
    ("decline", r"not interested|no thanks|no thank you|nah?i chahiye|^(?:no|nah?i|नहीं)[.!]?$|angry|furious|annoyed|frustrated|disgusted|fed up|annoying|spam(?:ming)?|rubbish|bakwaas|useless|irritating"),
    ("objection", r"mat kar\w*|(?:do not|don['’]?t|never) (?:activate|book|buy|publish|proceed|start|confirm|go ahead)"),
    ("offtopic", r"gst|tax filing|file my taxes"),
    ("unrelated", r"weather|forecast|cricket score|tell me a joke|stock market|politics|capital of|mausam"),
    ("objection", r"too expensive|too much|too costly|doesn['’]?t work|won['’]?t work|not sure|why should|no budget|don['’]?t want|not convinced|already tried|do not activate"),
    ("price", r"how much|cost|price|pricing|charge|fees?|kitn[aei]|rate|daam|कितना"),
    ("action", r"go ahead|activate|proceed|let['’]?s do it|sign me up|book it|start it|join|confirm|publish|buy"),
    ("details", r"details?|more info|tell me more|explain|how does|summary|abstract|send me|show me|what is"),
    ("positive", r"yes|yeah|sure|ok(?:ay)?|please|interested|haa?n|ha ji|bilkul|bhej(?:o| do| dijiye)|theek hai|हाँ|हां|भेजो"),
]


def intent(message):
    for tag, pattern in PATTERNS:
        if re.search(r"\b(?:" + pattern + r")(?!\w)", message.strip(), re.I):
            return tag
    return "unclear"


def followup_cta(body):
    """Classify the actual question, including questions inside a proposed draft."""
    if "?" not in body:
        return "none"
    question = body.split("?", 1)[0].rsplit("—", 1)[-1].rsplit(". ", 1)[-1].strip()
    if re.search(r"(?:^|,\s+)(?:can|could|would|does|do|are|is|will|should|kya)\b", question, re.I):
        return "binary_yes_no"
    return "open_ended"


class Handler(Protocol):
    def respond(self, reply: Reply, history: list[dict], ctx: Contexts | None) -> Decision: ...


class LocalHandler:
    def respond(self, reply, history, ctx):
        msg = reply.message.strip().casefold()
        tag = intent(msg)
        if tag in ("stop", "decline"):
            return End(rationale="Recipient declined further engagement.")
        if tag == "auto":
            return End(rationale="Automated acknowledgement. Avoid an automated exchange.")
        prior = [e.get("message", "").strip().casefold() for e in history if "message" in e]
        if prior[-2:] == [msg, msg]:
            return End(rationale="Repeated inbound text suggests an automated loop.")
        if tag == "away":
            return Wait(wait_seconds=86400, rationale="Recipient is away. Pause for a day.")
        if tag == "wait":
            pause = 604800 if "next week" in msg else 86400 if "tomorrow" in msg else 1800
            return Wait(wait_seconds=pause, rationale="Defer outreach for the requested pause.")
        plan = plan_for(ctx) if ctx else None
        if plan and history and history[0].get("template_name"):
            opening = render(ctx, plan)
            if not opening or history[0]["template_name"].rsplit("_", 2)[0] != opening.template_name.rsplit("_", 2)[0]:
                return End(rationale="The original opportunity changed.")
            if (plan.offer and plan.offer in opening.body
                    and plan.offer not in history[0].get("body", "")
                    and tag in ("positive", "action")):
                return End(rationale="The listed offer changed after the original question.")
        hi = ctx and hindi(ctx)
        if tag == "unrelated":
            return Send(body="I can only help with this business conversation. Shall we return to the earlier message?",
                        cta="binary_yes_no", rationale="Redirect an unrelated question once.")
        if tag == "offtopic":
            return Send(body="I can’t file GST returns. A tax professional can help with that. Shall we return to the listing or campaign?",
                        cta="binary_yes_no", rationale="Keep tax filing outside the conversation.")
        if tag == "price":
            if plan and plan.topic == "renewal":
                amount = ctx.data.get("renewal_amount")
                if type(amount) in (int, float) and amount > 0 and ctx.data.get("plan") == obj(ctx.merchant.get("subscription")).get("plan"):
                    return Send(body=f"The listed renewal amount is INR {amount}. The billing terms still need confirmation.",
                                cta="none", rationale="Quote the matching renewal amount.")
            if plan and plan.offer and not any(w in msg for w in ("campaign", "bulk", "advertising")):
                return Send(body=f"Current listing — {plan.offer}. Separate campaign or bulk pricing needs confirmation.",
                            cta="none", rationale="Distinguish the listed price from a new quote.")
            return Send(body="Price confirm karna baaki hai." if hi else "I don’t have a confirmed price for that.",
                        cta="none", rationale="No verified price for this request.")
        if tag == "objection":
            return Send(body="We can leave this on hold. What concern would you like to resolve first?",
                        cta="open_ended", rationale="Address the concern without pushing a commitment.")
        if tag == "action" and plan and plan.topic == "digest" and re.fullmatch(r"(?:please )?go ahead[.!]?", msg):
            tag = "details"
        if tag == "action":
            if plan and not ctx.customer and plan.topic != "digest":
                body = plan.followup + " Nothing has been activated or sent."
            elif ctx and ctx.customer:
                body = "No booking or order has been placed. Can you confirm directly with the team?"
            else:
                body = "Nothing has been activated. Which service should the draft feature?"
            return Send(body=body, cta=followup_cta(body), rationale="Give a supported next step without claiming execution.")
        if tag in ("positive", "details") and plan:
            if plan.topic == "digest" and history:
                item = digest_item(ctx)
                if text(item.get("title")).rstrip(".") not in history[0].get("body", ""):
                    return End(rationale="The original digest item has changed.")
            if tag == "details" and plan.topic != "digest" and history and plan.fact not in history[0].get("body", ""):
                return Send(body=plan.fact, cta="none", rationale="Use the latest context for updated details.")
            return Send(body=plan.followup, cta=followup_cta(plan.followup), rationale="Provide the requested material from the current plan.")
        if plan and plan.topic == "demand" and tag == "unclear":
            for offer in active_offers(ctx):
                service = offer.split("@")[0].strip().casefold()
                if len(service) >= 3 and service in msg:
                    return Send(body=f"Post draft — {offer}. Would you like to check availability?",
                                cta="binary_yes_no", rationale="The requested service matches an active listing.")
            return Send(body="A recent photo and booking contact would help. Which service should the post feature?",
                        cta="open_ended", rationale="Outline a service post without guessing its terms.")
        if plan:
            return Send(body="Which part of the reminder should I clarify?" if ctx.customer else "What would you like to check about this suggestion?",
                        cta="open_ended", rationale="Ask for clarification before assuming intent.")
        return End(rationale="No supported follow-up with enough context to act.")


def respond(db, reply, handler):
    conv = reply.conversation_id
    row = db.execute("SELECT * FROM conversations WHERE id=?", (conv,)).fetchone()
    mid, cid = reply.merchant_id, reply.customer_id
    now = reply.received_at.timestamp()
    if row:
        if ((mid is not None and mid != row["merchant"]) or
                ("customer_id" in reply.model_fields_set and cid != row["customer"])):
            return End(rationale="Conversation participants do not match.")
        mid, cid = row["merchant"], row["customer"]
    if not mid or (reply.from_role == "customer") != bool(cid):
        return End(rationale="Cannot establish sender identity.")
    customer = fetch(db, "customer", cid)
    if cid and (not customer or customer.get("merchant_id") != mid):
        return End(rationale="Customer association unavailable.")
    if not row:
        db.execute("INSERT INTO conversations VALUES(?,?,?,?,?,?,?)",
                   (conv, mid, cid, None, "open", now, now))
    events = db.execute("SELECT * FROM messages WHERE conversation=? ORDER BY rowid", (conv,)).fetchall()
    history = [json.loads(e["event"]) for e in events]
    opted_out = db.execute("""SELECT 1 FROM conversations WHERE merchant=? AND customer IS ?
                              AND state='optout'""", (mid, cid)).fetchone()
    tag = intent(reply.message)
    stop = tag == "stop"
    if opted_out or stop:
        # Honor even an out-of-order opt-out.
        db.execute("UPDATE conversations SET state='optout' WHERE merchant=? AND customer IS ?", (mid, cid))
    if events and reply.turn_number <= events[-1]["turn"]:
        if not (opted_out or stop) and len(events) >= 2 and history[-2] == reply.model_dump(mode="json"):
            if history[-1].get("action") != "send":
                return history[-1]
            original = fetch(db, "trigger", row["trigger_id"])
            latest = resolve(db, original, reply.received_at) if original else None
            if latest and (latest.merchant["merchant_id"], (latest.customer or {}).get("customer_id")) == (mid, cid):
                current = LocalHandler().respond(reply, history[:-2], latest)
                if current.model_dump() == history[-1] and safe_copy(latest, current.body, current.cta):
                    return current
        return End(rationale="Turn already processed or out of order.")
    if row and not (stop or opted_out) and (row["state"] in ("end", "declined") or now < row["updated"]):
        return End(rationale="Closed conversation or stale inbound message.")
    trigger = fetch(db, "trigger", row["trigger_id"]) if row else None
    ctx = resolve(db, trigger, reply.received_at) if trigger else None
    if ctx and (ctx.merchant["merchant_id"], (ctx.customer or {}).get("customer_id")) != (mid, cid):
        ctx = None
    if stop or opted_out:
        decision = End(rationale="Recipient opted out of messaging.")
    elif row and row["trigger_id"] and not ctx:
        decision = End(rationale="The underlying context is no longer eligible.")
    elif cid and not ctx:
        decision = End(rationale="No current consent for this reminder.")
    else:
        decision = handler.respond(reply, history, ctx)
    log_event(db, conv, reply.turn_number, reply.from_role, reply.received_at, reply)
    if isinstance(decision, Send):
        if (not session(db, conv).free_form(reply.received_at)
                or not safe_copy(ctx, decision.body, decision.cta)
                or decision != LocalHandler().respond(reply, history, ctx)):
            decision = End(rationale="Session or copy validation failed.")
    if isinstance(decision, Send) and any(event.get("body") == decision.body for event in history):
        decision = End(rationale="The requested information was already shared.")
    log_event(db, conv, reply.turn_number, "merchant_on_behalf" if cid else "vera", reply.received_at, decision)
    delay = decision.wait_seconds if isinstance(decision, Wait) else 86400 if isinstance(decision, Send) else 0
    if row and row["state"] == "wait" and isinstance(decision, End):
        delay = max(delay, row["blocked_until"] - now)
    state = "optout" if stop or opted_out else decision.action
    if state == "end" and tag == "decline":
        state, delay = "declined", 86400
    if state == "end" and tag == "auto":
        delay = 86400
    db.execute("UPDATE conversations SET state=?,updated=?,blocked_until=? WHERE id=?",
               (state, now, now + delay, conv))
    return decision
