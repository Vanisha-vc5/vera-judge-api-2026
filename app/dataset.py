import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    "category": ("categories", "slug"),
    "merchant": ("merchants", "merchant_id"),
    "customer": ("customers", "customer_id"),
    "trigger": ("triggers", "id"),
}


def records(data, scope):
    plural, key = SOURCES[scope]
    if isinstance(data, list):
        for item in data:
            yield from records(item, scope)
    elif isinstance(data, dict):
        identifier = data.get(key)
        if isinstance(identifier, str) and identifier.strip():
            yield identifier, data
        elif isinstance(data.get("context_id"), str) and isinstance(data.get("payload"), dict):
            yield data["context_id"], data["payload"]
        else:
            for wrapper in (plural, scope, "items", "data"):
                if wrapper in data:
                    yield from records(data[wrapper], scope)
                    break


def load(root=ROOT / "expanded"):
    for scope, (plural, _) in SOURCES.items():
        paths = sorted((root / plural).glob("*.json")) or [root / f"{plural}_seed.json"]
        for path in paths:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            for identifier, payload in records(data, scope):
                yield scope, identifier, payload
