"""Reconstruct simulated WhatsApp state from persisted events across restarts."""
from dataclasses import dataclass
from datetime import datetime, timedelta
import json


@dataclass
class Session:
    created: datetime | None = None
    inbound: datetime | None = None
    outbound: dict | None = None

    @property
    def expires(self):
        return self.inbound + timedelta(hours=24) if self.inbound else None

    def free_form(self, now):
        return bool(self.inbound and self.inbound <= now < self.expires)


def session(db, conversation):
    result = Session()
    for row in db.execute("SELECT * FROM messages WHERE conversation=? ORDER BY rowid", (conversation,)):
        when = datetime.fromisoformat(row["ts"])
        result.created = result.created or when
        if row["role"] in ("merchant", "customer"):
            result.inbound = when
        elif "body" in (event := json.loads(row["event"])):
            result.outbound = event
    return result
