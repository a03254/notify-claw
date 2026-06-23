"""Probe script: verify we can access and read Windows toast notifications.

Run this once to confirm the WinRT UserNotificationListener works on this machine
before building the full forwarder. It prints the access status and dumps any
notifications currently sitting in the Action Center.
"""
import asyncio
import sys


def _extract_texts(notification):
    """Pull all text lines (title + body) out of a UserNotification's visual."""
    texts = []
    try:
        visual = notification.notification.visual
    except Exception:
        return texts
    try:
        bindings = visual.bindings
    except Exception:
        bindings = None
    if not bindings:
        return texts
    for binding in bindings:
        try:
            for el in binding.get_text_elements():
                if el.text:
                    texts.append(el.text)
        except Exception:
            pass
    return texts


async def main():
    try:
        from winsdk.windows.ui.notifications.management import (
            UserNotificationListener,
            UserNotificationListenerAccessStatus,
        )
        from winsdk.windows.ui.notifications import NotificationKinds
    except Exception as exc:  # pragma: no cover
        print(f"[probe] failed to import winsdk: {exc!r}")
        print("[probe] install with: pip install winsdk")
        sys.exit(2)

    listener = UserNotificationListener.current
    status = await listener.request_access_async()
    print(f"[probe] access status = {status!r} (ALLOWED == {UserNotificationListenerAccessStatus.ALLOWED!r})")

    if status != UserNotificationListenerAccessStatus.ALLOWED:
        print("[probe] NOT ALLOWED — notifications cannot be read via WinRT on this account.")
        print("[probe] Check: Settings > Privacy & security > Notifications, and that the app is allowed.")
        sys.exit(1)

    notes = await listener.get_notifications_async(NotificationKinds.TOAST)
    try:
        count = notes.size
    except Exception:
        count = len(list(notes))
    print(f"[probe] current toast notifications in Action Center: {count}")

    for n in notes:
        try:
            app = n.app_info.display_info.display_name if n.app_info else "<no app>"
        except Exception:
            app = "<app error>"
        texts = _extract_texts(n)
        print(f"  - id={n.id} app={app!r} texts={texts}")

    print("[probe] OK — WinRT notification access works.")


if __name__ == "__main__":
    asyncio.run(main())
