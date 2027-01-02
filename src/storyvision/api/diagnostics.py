"""Consistent diagnostic fields; raw exceptions belong in local logs."""

import logging
from uuid import uuid4


def report_error(
    logger: logging.Logger, event: str, error: Exception, *, identifier: str | None = None, **fields: str
) -> str:
    identifier = identifier or uuid4().hex
    context = {"sv_event": event, "sv_request_id": identifier, **{f"sv_{key}": value for key, value in fields.items()}}
    logger.error(
        "%s request_id=%s %s", event, identifier,
        " ".join(f"{key}={value}" for key, value in fields.items()),
        exc_info=error, extra=context,
    )
    return identifier


def failure_message(identifier: str, action: str = "服务处理") -> str:
    return f"{action}失败，请重试。排查编号：{identifier}"
