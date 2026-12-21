"""Auto Follow page (read-only queue view for now, per PRD section 8)."""

from __future__ import annotations

from app.constants import OperationType
from app.ui.queue_page import QueuePage


class AutoFollowPage(QueuePage):
    """Auto Follow queue page."""

    OPERATION_TYPE = OperationType.FOLLOW.value
    BANNER_PREFIX = "follow"
    EMPTY_ICON = "user-plus"
    IS_UNFOLLOW = False
    TITLE_KEY = "nav.auto_follow"
    SUBTITLE_KEY = "page.auto_follow.subtitle"
