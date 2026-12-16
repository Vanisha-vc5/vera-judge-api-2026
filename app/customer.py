from .facts import clean, hindi, when
from .resolver import instant, items, obj, text
from .strategies import Plan


def customer_plan(ctx):
    c, p = ctx.customer, ctx.data
    prefs = obj(c.get("preferences"))
    services = items(obj(c.get("relationship")).get("services_received"))
    slot = clean(prefs.get("preferred_slots"))
    hi = hindi(ctx)
    if ctx.kind == "recall_due":
        due, service = instant(p.get("due_date")), clean(p.get("service_due"))
        if not due or not service or ctx.slug == "pharmacies":
            return
        if not -14 <= (due.date()-ctx.now.date()).days <= 45:
            return
        date = when(p["due_date"])
        service = service.replace(" month ", "-month ")
        reminder = f"Aapki {service} {date} ko due hai." if hi else f"Your {service} is due on {date}."
        if due.date() < ctx.now.date():
            reminder = f"Aapki {service} {date} ko due thi." if hi else f"Your {service} was due on {date}."
        options = []
        for slot_info in items(p.get("available_slots")):
            start = instant(obj(slot_info).get("iso"))
            if start and ctx.now < start < instant(ctx.trigger["expires_at"]) and "T" in slot_info["iso"]:
                preferred = slot == "weekday evening" and start.weekday() < 5 and start.hour >= 17
                options.append((not preferred, start))
        if options:
            start = min(options)[1]
            label = start.strftime("%d %b, %H:%M")
            ask = f"{label} ka slot theek rahega?" if hi else f"Would {label} suit you?"
            return Plan("recall", reminder,
                        ask, f"{label} ki booking clinic se confirm karein." if hi else f"Please confirm {label} directly with the clinic. No booking has been made.",
                        "Propose a future slot from the recall, using its timestamp and the customer's preference.")
        return Plan("recall", reminder,
                    "Kaunsa time convenient rahega?" if hi else "What time would suit you?",
                    "Please share a preferred time for the team to check. No appointment has been booked.",
                    "Service and date match a consented recall.", cta="open_ended")
    if ctx.kind in ("wedding_package_followup", "bridal_followup") and ctx.slug == "salons":
        wedding = instant(p.get("wedding_date"))
        if not wedding or wedding <= ctx.now or prefs.get("wedding_date", p["wedding_date"]) != p["wedding_date"]:
            return
        if "bridal_trial" not in services and not instant(p.get("trial_completed")):
            return
        if p.get("trial_completed") and instant(p["trial_completed"]) and instant(p["trial_completed"]) > ctx.now:
            return
        day = slot.title() if slot else ""
        return Plan("bridal", f"Your bridal trial gives us a look to refine before your {when(p['wedding_date'])} wedding.",
                    f"Would a {day} styling session work for you?" if day else "Would you like a styling consultation?",
                    "Please share a convenient date for a bridal consultation. Availability needs confirmation.",
                    "A completed trial and upcoming wedding support a planning follow-up.")
    if ctx.kind in ("customer_lapsed_hard", "customer_lapsed_soft") and ctx.slug == "gyms":
        if c.get("state") != ctx.kind.removeprefix("customer_") or not services:
            return
        time = f" {slot}" if slot else ""
        gap = p.get("days_since_last_visit")
        lead = "You can ease back into training at your own pace."
        if type(gap) is int and gap > 0:
            lead = f"It’s been {gap} days since your last visit. You can restart at your own pace."
        return Plan("winback", lead if not hi else "Apni pace par training restart kar sakte hain.",
                    f"Would a{time} session suit you?" if not hi else f"{time.strip().capitalize()} session options check karein?",
                    "Please share a convenient day for the team to check the schedule.",
                    "A lapsed member opted into winback and has prior training history.")
    if ctx.kind == "chronic_refill_due" and ctx.slug == "pharmacies":
        date = instant(p.get("stock_runs_out_iso"))
        if not date or not 0 < (date-ctx.now).total_seconds() <= 14*86400:
            return
        day = when(p["stock_runs_out_iso"])
        return Plan("refill", f"{day} ke liye refill reminder hai." if hi else f"A refill reminder for {day}.",
                    "Pharmacist se availability poochni hai?" if hi else "Would you like to check availability with the pharmacist?",
                    "Availability pharmacist se confirm karein. Abhi order place nahi hua hai." if hi else "Please contact the pharmacist directly to confirm availability. No order has been placed.",
                    "Date-only reminder within refill consent. No treatment details.")
    if ctx.kind == "appointment_tomorrow":
        dt = instant(p.get("appointment_at"))
        if dt and (dt.date()-ctx.now.astimezone(dt.tzinfo).date()).days == 1:
            return Plan("appointment", f"Your appointment is tomorrow at {dt:%H:%M}.",
                        "Does this time still work?", "Please contact the team directly for any schedule changes.",
                        "The scheduled appointment falls on the next local day.")
    if ctx.kind == "trial_followup" and ctx.slug == "gyms" and "kids_yoga_trial" in services:
        trial = when(p.get("trial_date"))
        if trial and instant(p.get("trial_date")) <= ctx.now:
            options = [instant(value) for entry in items(p.get("next_session_options"))
                       if "T" in (value := text(obj(entry).get("iso")))]
            upcoming = min((dt for dt in options if dt and ctx.now < dt < instant(ctx.trigger["expires_at"])), default=None)
            if upcoming:
                return Plan("trial", f"After the kids’ yoga trial on {trial}, there’s a session option on {upcoming:%d %b at %H:%M}.",
                            "Would that suit your family?", "Please confirm availability with the studio before visiting.",
                            "Use a supplied future session on the consented parent channel.")
            return Plan("trial", f"We’re following up on the kids’ yoga trial on {trial}.",
                        "Which day works best?", "Please share a preferred day for timetable review.",
                        "Parent channel and program consent match the trial.", cta="open_ended")
