"""Canonical display format for newly allocated ticket numbers."""

PREFIXES = {
    "INCIDENT": "INC",
    "SERVICE_REQUEST": "SR",
    "CHANGE_REQUEST": "CHG",
}


def format_ticket_number(ticket_type: str, number: int) -> str:
    return f"{PREFIXES[ticket_type]}{number:06d}"
