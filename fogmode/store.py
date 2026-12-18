"""DynamoDB keys and item converters for table `fogmode`. design.md §7.4.

Phase 7.
"""


def to_item(kind, obj) -> dict:
    raise NotImplementedError("Phase 7")


def from_item(item) -> dict:
    raise NotImplementedError("Phase 7")
