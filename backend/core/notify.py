"""الإشعارات داخل النظام (القسم 4.1)، ومعها نبضة إلى أجهزة من فعّلها (core/push.py)."""

from collections.abc import Iterable

from core import authority, push
from core.models import Notification, User


def send(users: Iterable[User], *, kind: str, title: str, body: str = "", link: str = "") -> None:
    seen: set[int] = set()
    rows = []
    for user in users:
        if user.pk in seen or not user.is_active:
            continue
        seen.add(user.pk)
        rows.append(Notification(user=user, kind=kind, title=title, body=body, link=link))
    Notification.objects.bulk_create(rows)
    push.announce([row.user for row in rows], link)


def send_to_roles(roles: Iterable[str], **message) -> None:
    users: list[User] = []
    for role in roles:
        users.extend(authority.holders(role))
    send(users, **message)
