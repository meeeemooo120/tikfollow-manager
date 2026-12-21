"""Auto Unfollow page (read-only queue view for now, per PRD section 9)."""

from __future__ import annotations

from app.constants import OperationType
from app.ui.queue_page import QueuePage


class AutoUnfollowPage(QueuePage):
    """Auto Unfollow queue page."""

    OPERATION_TYPE = OperationType.UNFOLLOW.value
    BANNER_PREFIX = "unfollow"
    EMPTY_ICON = "user-minus"
    IS_UNFOLLOW = True
    TITLE_KEY = "nav.auto_unfollow"
    SUBTITLE_KEY = "page.auto_unfollow.subtitle"
