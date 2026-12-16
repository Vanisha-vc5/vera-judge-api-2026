"""Category playbooks. Every proposed action has a local, inspectable follow-up."""
from dataclasses import dataclass
import re

from .facts import active_offers, clean, digest_item, metric, percent, relevant_offer, when
from .resolver import instant, items, obj, text


@dataclass(frozen=True)
class Plan:
    topic: str
    fact: str
    ask: str
    followup: str
    reason: str
    offer: str = ""
    cta: str = "binary_yes_no"


class Strategy:
    focus = "listing"
    step = "Listing checklist — opening hours and contact number. Are both current?"

    def special(self, ctx):
        return None

    def plan(self, ctx):
        p, kind = ctx.data, ctx.kind
        identity = obj(ctx.merchant.get("identity"))
        business = text(identity.get("name"))
        offer = relevant_offer(ctx)
        special = self.special(ctx)
        if special:
            return special
        if kind in ("supply_alert", "ipl_match_today", "active_planning_intent"):
            return
        if kind in ("perf_dip", "perf_spike", "seasonal_perf_dip"):
            change = metric(ctx)
            if not change:
                return
            label, value, window = change
            direction = "up" if value > 0 else "down"
            subject = "CTR is" if label == "ctr" else f"{label} are"
            fact = f"your {subject} {direction} {percent(abs(value))} over {window}."
            perf = obj(ctx.merchant.get("performance"))
            count = perf.get(label)
            if label == "ctr" and type(count) in (float, int) and 0 <= count <= 1:
                fact += f" Your current click-through rate is {percent(count)}."
            if ctx.kind == "perf_dip" and label == "calls" and identity.get("verified") is False:
                return Plan("performance", fact + " Your Google profile is unverified.",
                            "Want the steps to verify your listing?",
                            "The verification options are in your Business Profile. Does the call button reach your current number?",
                            "Investigate the call path and verification gap without assuming causation.")
            if kind == "seasonal_perf_dip" and ctx.slug == "gyms" and p.get("is_expected_seasonal") is True:
                members = obj(ctx.merchant.get("customer_aggregate")).get("total_active_members")
                group = f"{members} active members" if type(members) is int and members > 0 else "current members"
                return Plan("retention", fact + " This fits the expected seasonal dip.",
                            f"Want a check-in draft for your {group}?", "Draft for opted-in members — What training time would make it easier to get a session in this week?",
                            "An expected seasonal decline makes retention a useful first step.")
            if offer:
                return Plan("offer", fact, f"Shall I draft a post featuring {offer}?", f"Post draft — {business} offers {offer}. Would you like to check availability?",
                            "Connect the performance change to an active priced service.", offer)
            if label in ("calls", "ctr") and value < 0:
                return Plan("performance", fact, "Want the steps to test the call button on your listing?",
                            "For a mobile check, the key detail is the number shown after tapping Call. Does the number match your business line?",
                            "Check the enquiry path before recommending a paid campaign.")
            ask = {
                "salons": "Want a photo checklist for your next style post?",
                "restaurants": "Want a menu checklist before the next rush?",
                "gyms": "Want a checklist for making trial classes easier to find?",
                "pharmacies": "Want a checklist for your pickup hours and contact details?",
                "dentists": "Want a checklist for the appointment details patients see?",
            }.get(ctx.slug, "Want a listing checklist?")
            return Plan("performance", fact, ask, self.step,
                        "Check the listing against the latest measured change.")
        if kind == "dormant_with_vera" and not p.get("placeholder"):
            gap = p.get("days_since_last_merchant_message")
            lapse = obj(ctx.merchant.get("customer_aggregate")).get("lapsed_90d_plus")
            if type(gap) is int and gap >= 14 and type(lapse) is int and lapse > 0:
                return Plan("recovery", f"{lapse} customers haven’t visited {business} in at least 90 days.",
                            "Want a check-in draft for those who opted in?",
                            "Draft — Which day would suit you for another visit?",
                            "A measured retention issue offers a useful alternative to another subscription reminder.")
        if kind == "curious_ask_due" and business and identity.get("owner_first_name"):
            subject = {"salons":"style", "restaurants":"dish", "dentists":"treatment",
                       "gyms":"class", "pharmacies":"pickup service"}.get(ctx.slug,"service")
            lead = business_fact(ctx, prefer_calls=True) or f"Let’s plan this week’s post for {business}."
            return Plan("demand", lead, f"Which {subject} should I feature in this week’s post?",
                        f"Which {subject} do people ask about most?",
                        "Ask for observed demand before suggesting a service.", cta="open_ended")
        if kind == "gbp_unverified" and identity.get("verified") is False:
            place = text(identity.get("locality"))
            location = f" in {place}" if place else ""
            lead = business_fact(ctx)
            status = f"{business}{location} is unverified on Google."
            return Plan("verification", f"{lead} {status}".strip(),
                        "Want the verification steps?", "Your Business Profile shows available verification methods. Are the name, address and phone correct before you start?",
                        "The listing has a confirmed verification gap.")
        if kind == "review_theme_emerged":
            theme, n = clean(p.get("theme")), p.get("occurrences_30d")
            if theme == "delivery late":
                theme = "late delivery"
            if theme and type(n) is int and n > 0:
                return Plan("reviews", f"reviews mentioned {theme} {n} times in the last 30 days.",
                            "Want a reply draft for those reviews?", f"Draft — Thanks for flagging {theme}. Could you share the details privately so we can look into it?",
                            "Address a repeated review theme directly.")
        if kind == "milestone_reached":
            n, goal = p.get("value_now"), p.get("milestone_value")
            if p.get("metric") == "review_count" and type(n) is int and type(goal) is int and 0 < n < goal:
                return Plan("reviews", f"{business} has {n} reviews, close to {goal}.",
                            "Want a short message asking guests for honest feedback?", "Draft — Would you share an honest Google review of your visit?",
                            "The review milestone is approaching.")
        if kind == "renewal_due":
            sub = obj(ctx.merchant.get("subscription"))
            days = sub.get("days_remaining", p.get("days_remaining"))
            plan = text(sub.get("plan", p.get("plan")))
            if plan and type(days) is int and 0 <= days <= 30 and sub.get("status") != "expired":
                return Plan("renewal", f"your {plan} subscription has {days} {'day' if days == 1 else 'days'} left.",
                            "Want a renewal checklist before you commit?", "Renewal checklist — amount, billing period and included features. Which term needs clarification?",
                            "A near-term plan expiry warrants a billing review.")
        if kind == "winback_eligible" and obj(ctx.merchant.get("subscription")).get("status") == "expired":
            n = p.get("lapsed_customers_added_since_expiry")
            if type(n) is int and n > 0:
                return Plan("recovery", f"{n} more customers have lapsed since your subscription expired.",
                            "Want a follow-up draft for customers who opted in?",
                            "Draft — Which service would you like to come back for?",
                            "Use measured lapse counts without assuming why customers left.")
        if kind in ("festival_upcoming", "offer_campaign") and offer:
            event, dt = text(p.get("festival")), instant(p.get("date"))
            if kind == "festival_upcoming" and (not event or not dt or not 0 <= (dt.date()-ctx.now.date()).days <= 21):
                return
            occasion = f"{event} is on {when(p['date'])}." if kind == "festival_upcoming" else f"{offer} is active."
            format_name = "a photo caption" if ctx.slug == "salons" else "a post"
            ask = f"Want {format_name} featuring {offer}?" if kind == "festival_upcoming" else f"Want {format_name} for it?"
            lead = f"Ahead of {event} on {when(p['date'])}, " if kind == "festival_upcoming" else ""
            caption = (f"Caption draft — {lead}{business} offers {offer}. Would you like to check availability?"
                       if lead else f"Draft — {business} offers {offer}. Would you like to check availability?")
            return Plan("offer", occasion, ask, caption,
                        "Use an active priced offer in a relevant campaign.", offer)
        if kind == "category_trend_movement":
            for raw in items(ctx.category.get("trend_signals")):
                trend = obj(raw)
                query, growth = text(trend.get("query")), trend.get("delta_yoy")
                if query and query == p.get("query") and type(growth) in (float,int) and 0 < growth <= 100:
                    return Plan("trend", f"searches for “{query}” rose {growth:.0%} year on year.",
                                f"Want a {self.focus} checklist?", self.step,
                                "The trigger matches a measured category trend.")
        # New trigger names can reference an existing, sourced category item.
        if kind not in ("regulation_change", "cde_opportunity") and not any(
                part in kind.split("_") for part in ("research", "digest", "bulletin", "compliance")):
            return
        item = digest_item(ctx)
        source, title = text(item.get("source")), text(item.get("title")).rstrip(".")
        if source and title:
            summary = text(item.get("summary"))
            published = re.search(r"\b\d{4}-\d{2}-\d{2}\b", source)
            if published and (date := instant(published.group())) and date > ctx.now:
                return
            cohort = ""
            if kind == "cde_opportunity":
                event = instant(item.get("date"))
                if event and event <= ctx.now:
                    return
                if event:
                    cohort = f" Scheduled for {event:%d %b at %H:%M}."
                if type(item.get("credits")) is int and item["credits"] > 0:
                    cohort += f" {item['credits']} credits."
            if (ctx.slug == "dentists" and item.get("patient_segment") == "high_risk_adults"
                    and "high_risk_adult_cohort" in items(ctx.merchant.get("signals"))):
                total = obj(ctx.merchant.get("customer_aggregate")).get("high_risk_adult_count")
                cohort = (f" Worth reviewing for your {total:,} high-risk adults."
                          if type(total) is int and total > 0 else " Relevant to your high-risk adult cohort.")
                if type(item.get("trial_n")) is int and item["trial_n"] > 0:
                    title = f"{item['trial_n']:,}-participant trial — {title}"
            ask = "Want the summary?" if summary else "Want the source reference?"
            if summary and kind == "regulation_change":
                ask = "Want the key changes before the deadline?"
            elif summary and kind == "cde_opportunity":
                ask = "Want the session outline?"
            return Plan("digest", f"{source} — {title}.{cohort}", ask,
                        summary or source, "The trigger identifies a specific cited category item.")


class Dental(Strategy):
    focus = "clinic profile"
    step = "Patient checklist — treatments, consultation hours and appointment number. Can a patient find the number beside the hours?"

    def special(self, ctx):
        p = ctx.data
        if ctx.kind == "competitor_opened":
            name, distance = text(p.get("competitor_name")), p.get("distance_km")
            if name and type(distance) in (float, int) and 0 < distance <= 10:
                area = text(obj(ctx.merchant.get("identity")).get("locality"))
                origin = f" from your {area} clinic" if area else " away"
                return Plan("local", f"{name} opened {distance} km{origin}.",
                            "Want a checklist for the appointment details patients see?", self.step,
                            "Nearby competition makes accurate appointment details useful.")


class Salon(Strategy):
    focus = "service photo"
    step = "Photo checklist — client permission, service name and booking contact. Which style should the caption feature?"


class Restaurant(Strategy):
    focus = "menu"
    step = "Menu checklist — current prices, pickup hours and order number. Can guests find all of them on mobile?"

    def special(self, ctx):
        p = ctx.data
        identity = obj(ctx.merchant.get("identity"))
        if ctx.kind == "ipl_match_today":
            match, venue = text(p.get("match")), text(p.get("venue"))
            start = instant(p.get("match_time_iso"))
            if not start or not match or not venue or not text(p.get("city")) or start <= ctx.now:
                return
            if start.date() != ctx.now.astimezone(start.tzinfo).date() or p.get("city") != identity.get("city"):
                return
            area = text(identity.get("locality"))
            local = f" in {area}" if area else ""
            return Plan("ipl", f"{match} starts at {start:%H:%M} at {venue} today.",
                        f"Want a pre-match pickup caption for fans{local}?",
                        f"Caption draft — For {match} today, would you like the menu and pickup times?",
                        "A local match is approaching. Avoid promising unverified match-day discounts.")
        if ctx.kind == "active_planning_intent" and "thali" in text(p.get("intent_topic")):
            offer = relevant_offer(ctx)
            place = text(identity.get("locality"))
            area = f" in {place}" if place else ""
            anchor = f"the menu lists {offer}." if offer else "a bulk quote depends on group size."
            return Plan("thali", f"office lunch planning{area} — {anchor}",
                        "Want a draft asking for headcount before you quote?",
                        "Draft — How many people should we quote for a team thali lunch?",
                        "Continue the merchant's corporate meal planning without inventing bulk terms.", offer)


class Gym(Strategy):
    focus = "class schedule"
    step = "Trial checklist — class time, eligibility and available places. Which class would suit a beginner?"

    def special(self, ctx):
        if ctx.kind == "active_planning_intent" and "kids" in text(ctx.data.get("intent_topic")) and "yoga" in text(ctx.data.get("intent_topic")):
            topic = clean(ctx.data.get("intent_topic")).replace("kids yoga", "kids’ yoga")
            members = obj(ctx.merchant.get("customer_aggregate")).get("total_active_members")
            lead = (f"you have {members:,} active members." if type(members) is int and members > 0
                    else "Before setting a timetable, it helps to know which days suit families.")
            return Plan("yoga", lead, f"Want a parent poll to plan dates for the {topic}?",
                        f"Draft — Which days would suit your family for a {topic}?",
                        "Establish scheduling preferences before publishing dates.")


class Pharmacy(Strategy):
    focus = "pharmacy listing"
    step = "Pickup checklist — opening hours, pharmacist contact and collection details. Are the hours current?"

    def special(self, ctx):
        if ctx.kind == "category_seasonal" and ctx.data.get("shelf_action_recommended") is True:
            season = clean(ctx.data.get("season"))
            entry = digest_item(ctx)
            source, title = text(entry.get("source")), text(entry.get("title"))
            # Avoid extrapolating a grouped headline to products with different deltas.
            for trend in items(ctx.data.get("trends")):
                match = re.fullmatch(r"([a-zA-Z]+)_demand_\+(\d+)", text(trend))
                if match and source and season:
                    product, change = match.groups()
                    if re.search(rf"\b{product}\b[^;]*\bup {change}%", title, re.I):
                        return Plan("season", f"{source} reports {product} demand up {change}% for {season}.",
                                    "Want a checklist to compare that with your own stock?",
                                    "Shelf checklist — recent sales, available stock and expiry dates. Are there gaps for the pharmacist to review?",
                                    "Use the matching seasonal signal without assuming local demand.")
        if ctx.kind == "supply_alert":
            batches = [text(b) for b in items(ctx.data.get("affected_batches")) if text(b)]
            source = text(digest_item(ctx).get("source")) or text(ctx.data.get("source"))
            if batches and source:
                return Plan("supply", f"{source} — batches {', '.join(batches)}. The manufacturer needs verification.",
                            "Want a pack-by-pack verification checklist?",
                            "Pack checklist — manufacturer and batch ID against the original notice. Are there any exact matches for the pharmacist to review?",
                            "Cross-check the supplied batch identifiers without assuming stock exposure.")


STRATEGIES = {"dentists": Dental(), "salons": Salon(), "restaurants": Restaurant(),
              "gyms": Gym(), "pharmacies": Pharmacy()}


def business_fact(ctx, prefer_calls=False):
    """Use one measured business fact. A customer count is never an opt-in count."""
    perf = obj(ctx.merchant.get("performance"))
    days = perf.get("window_days")
    if type(days) is int and days > 0:
        order = ("calls", "views") if prefer_calls else ("views", "calls")
        for name in (*order, "directions", "leads"):
            count = perf.get(name)
            if type(count) is int and count >= 0:
                noun = {"directions": "direction requests"}.get(name, name)
                if count == 1:
                    noun = noun.removesuffix("s")
                return f"your listing recorded {count:,} {noun} in the last {days} days."
    totals = obj(ctx.merchant.get("customer_aggregate"))
    for key, label in (("total_unique_ytd", "unique customers this year"),
                       ("total_active_members", "active members")):
        total = totals.get(key)
        if type(total) is int and total > 0:
            return f"your records show {total:,} {label}."
    return ""


# Known playbooks with missing evidence retain their own abstention rules.
PLAYBOOKS = {
    "supply_alert", "ipl_match_today", "active_planning_intent", "perf_dip",
    "perf_spike", "seasonal_perf_dip", "dormant_with_vera", "curious_ask_due",
    "gbp_unverified", "review_theme_emerged", "milestone_reached", "renewal_due",
    "winback_eligible", "festival_upcoming", "offer_campaign", "category_trend_movement",
    "regulation_change", "cde_opportunity", "competitor_opened", "category_seasonal",
    "research_digest", "outreach_review",
}


def fallback_plan(ctx):
    if ctx.customer is not None:
        return None
    fact = business_fact(ctx, prefer_calls=bool(ctx.review_kind))
    unseen = ctx.kind not in PLAYBOOKS and isinstance(ctx.trigger.get("payload", {}), dict)
    if unseen and not fact and (offer := next(active_offers(ctx), "")):
        return Plan("fallback_offer", f"your listing shows {offer}.",
                    "Want a checklist to verify the offer?",
                    "Offer checklist — name, terms and availability. Is the offer still available?",
                    "Merchant fallback. Unrecognized trigger. Verify only the active listing.", offer)
    if not fact:
        return None
    if ctx.review_kind:
        subject = {
            "dentists": "visit", "salons": "appointment", "gyms": "session",
            "restaurants": "visit", "pharmacies": "pickup",
        }.get(ctx.slug, "visit")
        if ctx.slug == "salons" and ctx.review_kind == "appointment_tomorrow":
            ask = "Want a confirmation draft for opted-in salon clients?"
            draft = "Draft for opted-in clients — Does your appointment time still suit you?"
        elif ctx.slug == "pharmacies" and ctx.review_kind.startswith("customer_lapsed"):
            ask = "Want a discreet pickup enquiry draft for opted-in customers?"
            draft = "Draft for opted-in customers — Would you like to check pickup availability with the pharmacist?"
        elif ctx.slug == "dentists":
            ask = "Want an appointment enquiry draft for opted-in patients?"
            draft = "Draft for opted-in patients — Which day would suit you for a consultation?"
        elif ctx.slug == "gyms":
            ask = "Want a session planning draft for opted-in members this week?"
            draft = "Draft for opted-in members — Which day would suit you for training this week?"
        elif ctx.review_kind.startswith("customer_lapsed"):
            ask = "Want a draft inviting opted-in customers back for a visit?"
            draft = "Draft for opted-in recipients — Would you like to plan another visit?"
        elif ctx.slug == "pharmacies" and ctx.review_kind == "chronic_refill_due":
            ask = "Want a discreet reminder draft for customers who opted into refill messages?"
            draft = "Draft for opted-in recipients — Would you like to check availability with the pharmacist?"
        else:
            article = "an" if subject == "appointment" else "a"
            ask = f"Want {article} {subject} reminder you can reuse for opted-in customers?"
            draft = f"Draft for opted-in recipients — Would you like help planning your next {subject}?"
        return Plan("fallback_review", fact, ask, draft,
                    "Merchant fallback because purpose-specific consent is missing. Offer a draft only.")

    # A placeholder cannot establish a competitor, occasion, milestone or trend.
    kind = ctx.kind
    sparse = ctx.data.get("placeholder") is True
    if kind in ("perf_spike", "perf_dip"):
        change = metric(ctx)
        if not sparse or (change and abs(change[1]) >= .10):
            return None
        reason = "The snapshot does not support the reported direction." if not change else "The observed change is small."
    elif kind == "competitor_opened":
        reason = "There is no verified competitor comparison."
    elif kind == "milestone_reached":
        reason = "The exact milestone is unconfirmed."
    elif kind == "dormant_with_vera":
        reason = "There is no verified inactivity interval."
    elif kind == "festival_upcoming" and not ctx.data.get("date"):
        reason = "No event date is confirmed."
    elif unseen:
        reason = "Unrecognized trigger. Only verified business figures were used."
    else:
        return None
    # Offer a useful next turn even when the trigger cannot substantiate a claim.
    ask, follow = {
        "restaurants": ("Want a pickup caption for today’s menu?",
                        "Caption draft — What would you like to order for pickup today?"),
        "salons": ("Want a caption for your next client-approved style photo?",
                   "Caption draft — Would you like to discuss this look with a stylist?"),
        "dentists": ("Want a checklist for the appointment details patients see?",
                     Dental.step),
        "gyms": ("Want a poll to plan this week’s trial classes?",
                 "Poll draft — Which day this week would suit you for a trial class?"),
        "pharmacies": ("Want a checklist for the pickup details customers see today?",
                       Pharmacy.step),
    }.get(ctx.slug, ("Want a checklist for today’s listing?", Strategy.step))
    if kind == "milestone_reached" and ctx.slug == "restaurants":
        ask = "Want a short feedback prompt for guests after their meal?"
        follow = "Draft — Which dish would you come back for?"
    elif kind == "competitor_opened" and ctx.slug == "restaurants":
        ask = "Want a menu checklist for guests deciding where to order today?"
        follow = Restaurant.step
    return Plan("fallback_check", fact, ask, follow,
                f"Merchant fallback. {reason} Use verified business data and offer a practical next step.")
