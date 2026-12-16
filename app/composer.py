"""Pure deterministic planning and challenge template rendering."""
from datetime import datetime
from typing import Protocol

from .customer import customer_plan
from .facts import hindi
from .resolver import Contexts, eligible, instant, obj, text, route
from .schemas import Draft
from .strategies import STRATEGIES, Strategy, fallback_plan
from .quality import safe_copy


class Composer(Protocol):
    def compose(self, contexts: Contexts) -> Draft | None: ...


def plan_for(ctx):
    if not eligible(ctx):
        return
    if ctx.customer:
        return customer_plan(ctx)
    primary = STRATEGIES.get(ctx.slug, Strategy()).plan(ctx)
    if primary is None:
        return fallback_plan(ctx)
    if ctx.kind in ("perf_spike", "perf_dip") and ctx.data.get("placeholder") is True:
        return fallback_plan(ctx) or primary
    return primary


def render(ctx, plan):
    identity = obj(ctx.merchant.get("identity"))
    business = text(identity.get("name"))
    owner = text(identity.get("owner_first_name"))
    hi = hindi(ctx)
    if ctx.customer:
        if not business:
            return
        channel = obj(ctx.customer.get("preferences")).get("channel", "whatsapp")
        name = text(obj(ctx.customer.get("identity")).get("name")) if channel == "whatsapp" else ""
        greeting = ("Namaste" if hi else "Hi") + (f" {name}" if name else "")
        lead = f"{greeting}, {business} se message." if hi else f"{greeting}, this is {business}."
        side = "merchant"
    else:
        if not owner and not business:
            return
        if ctx.slug == "dentists" and owner and not owner.lower().startswith("dr"):
            owner = "Dr. " + owner
        lead = ("Namaste " if hi else "") + (owner or business) + ","
        side = "vera"
    ask = plan.ask
    if hi and not ctx.customer and plan.cta == "binary_yes_no" and not plan.topic.startswith("fallback"):
        # Retain specific evidence in the question when switching register.
        if plan.topic == "offer":
            ask = (f"{plan.offer} ke liye post draft karun?" if plan.offer not in plan.fact
                   else "Iske liye post draft karun?")
        elif plan.topic == "digest" and plan.ask == "Want the summary?":
            ask = "Summary bhejun?"
        elif plan.topic == "thali":
            ask = "Headcount poochhne ke liye message draft karun?"
    params = [lead, plan.fact, ask]
    return Draft(template_name=f"{side}_{plan.topic}_{'hi' if hi else 'en'}_v2",
                 template_params=params, body=" ".join(params), cta=plan.cta, rationale=plan.reason)


class LocalComposer:
    def compose(self, contexts):
        plan = plan_for(contexts)
        if plan and (draft := render(contexts, plan)) and valid_draft(contexts, draft, plan):
            return draft


def valid_draft(ctx, draft, plan=None):
    # Rebuild the permitted text from the current facts at the provider boundary.
    plan = plan or plan_for(ctx)
    return bool(plan and draft == render(ctx, plan) and safe_copy(ctx, draft.body, draft.cta)
                and draft.body == " ".join(draft.template_params))


def compose(category, merchant, trigger, customer=None, *, now=None):
    """Return a contract dict or None. Pass the judge clock for time-sensitive events."""
    if not all(isinstance(x, dict) for x in (category, merchant, trigger)):
        return
    if customer is not None and not isinstance(customer, dict):
        return
    clock = now if now is not None else trigger.get("now") or trigger.get("delivered_at") or "2026-04-26T10:35:00Z"
    clock = clock if isinstance(clock, datetime) else instant(clock)
    if not clock or not clock.tzinfo:
        return
    ctx = route(Contexts(category, merchant, trigger, customer, clock))
    if ctx is None:
        return
    draft = LocalComposer().compose(ctx)
    if draft:
        return dict(**draft.model_dump(), send_as="merchant_on_behalf" if ctx.customer else "vera",
                    suppression_key=text(trigger["suppression_key"]))
