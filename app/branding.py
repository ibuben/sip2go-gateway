DEFAULT_ORGANIZATION_NAME = "sip2go"
MAX_ORGANIZATION_NAME_LEN = 16


def normalize_organization_name(name: str | None) -> str:
    cleaned = (name or "").strip()[:MAX_ORGANIZATION_NAME_LEN]
    return cleaned or DEFAULT_ORGANIZATION_NAME
