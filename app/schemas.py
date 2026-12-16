from datetime import datetime
from typing import Annotated, Literal
from pydantic import AwareDatetime, BeforeValidator, BaseModel, ConfigDict, Field, JsonValue, StrictInt, StringConstraints

def iso_time(value):
    # Pydantic otherwise accepts Unix seconds and millisecond strings.
    if not isinstance(value, datetime) and not (
        isinstance(value, str) and "T" in value.upper()
    ):
        raise ValueError("Expected ISO date and time with UTC offset")
    # Leave room for timezone conversion and the 24-hour session window.
    year = value.year if isinstance(value, datetime) else int(value[:4])
    if not 2 <= year <= 9998:
        raise ValueError("Timestamp outside supported calendar range")
    return value


Timestamp = Annotated[AwareDatetime, BeforeValidator(iso_time)]
Text = Annotated[str, StringConstraints(pattern=r"\S")]
Scope = Literal["category", "merchant", "customer", "trigger"]
CTA = Literal["none", "open_ended", "binary_yes_no", "multi_choice_slot", "binary_confirm_cancel"]


class Context(BaseModel):
    model_config = ConfigDict(extra='allow')
    scope: Scope
    context_id: Text
    version: Annotated[StrictInt, Field(ge=0, le=2**63-1)]
    payload: dict[str, JsonValue]
    delivered_at: Timestamp


class Ack(BaseModel):
    accepted: Literal[True] = True
    ack_id: Text
    stored_at: Timestamp


class Tick(BaseModel):
    now: Timestamp
    available_triggers: list[Text]


class Draft(BaseModel):
    template_name: Text
    template_params: list[str]
    body: Text
    cta: CTA
    rationale: Text


class Action(Draft):
    conversation_id: Text
    merchant_id: Text
    customer_id: Text | None
    send_as: Literal["vera", "merchant_on_behalf"]
    trigger_id: Text
    suppression_key: Text


class Actions(BaseModel):
    actions: list[Action] = Field(max_length=20)


class Reply(BaseModel):
    conversation_id: Text
    merchant_id: Text | None = None
    customer_id: Text | None = None
    from_role: Literal["merchant", "customer"]
    message: Text
    received_at: Timestamp
    turn_number: Annotated[StrictInt, Field(gt=0, le=2**63-1)]


class Send(BaseModel):
    action: Literal["send"] = "send"
    body: Text
    cta: CTA
    rationale: Text


class Wait(BaseModel):
    action: Literal["wait"] = "wait"
    wait_seconds: int = Field(gt=0)
    rationale: Text


class End(BaseModel):
    action: Literal["end"] = "end"
    rationale: Text


Decision = Send | Wait | End


class Health(BaseModel):
    status: Literal["ok"] = "ok"
    uptime_seconds: int
    contexts_loaded: dict[Scope, int]


class Metadata(BaseModel):
    team_name: str
    team_members: list[str]
    model: str
    approach: str
    contact_email: str
    version: str
    submitted_at: str
