"""Application metadata persistence; MSB entities remain in planner storage."""

from planner.domain.content import json_bytes


def wire(value):
    """Канонический JSON для текстовых столбцов базы."""
    return json_bytes(value).decode()
