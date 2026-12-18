"""NotifyFn (DynamoDB stream, NOTIFY# inserts): claim, publish to SNS, mark SENT. design.md §7.5.

Phase 7.
"""


def handler(event, context) -> dict:
    raise NotImplementedError("Phase 7")
