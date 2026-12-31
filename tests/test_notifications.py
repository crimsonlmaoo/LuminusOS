"""Offline checks for the HZOS Android notification listener and feed wiring."""
from __future__ import annotations

import pathlib
import unittest
import xml.etree.ElementTree as ET


SHELL = pathlib.Path(__file__).resolve().parents[1]
SOURCE = SHELL / "src" / "org" / "hzos" / "shell"
ANDROID = "{http://schemas.android.com/apk/res/android}"


class NotificationContractTests(unittest.TestCase):
    def test_manifest_declares_user_granted_android_listener_service(self):
        root = ET.parse(SHELL / "AndroidManifest.xml").getroot()
        service = root.find(".//service[@" + ANDROID + "name='.HzosNotificationListenerService']")
        self.assertIsNotNone(service)
        self.assertEqual(service.get(ANDROID + "exported"), "true")
        self.assertEqual(service.get(ANDROID + "permission"),
                         "android.permission.BIND_NOTIFICATION_LISTENER_SERVICE")
        actions = [action.get(ANDROID + "name") for action in service.findall(".//action")]
        self.assertIn("android.service.notification.NotificationListenerService", actions)

    def test_listener_synchronizes_events_ranking_and_user_dismissal(self):
        source = (SOURCE / "HzosNotificationListenerService.java").read_text(encoding="utf-8")
        for required in (
            "onListenerConnected()", "getActiveNotifications()", "getCurrentRanking()",
            "onNotificationPosted(StatusBarNotification sbn, RankingMap rankingMap)",
            "onNotificationRemoved(StatusBarNotification sbn, RankingMap rankingMap,",
            "onNotificationRankingUpdate(RankingMap rankingMap)", "cancelNotification(key)",
            "getNotificationChannels(packageName, user)", "sbn.getGroupKey()",
            "redactPrivateContent()", "keyguard.isDeviceLocked()", "Display.STATE_DOZE",
            "Display.STATE_DOZE_SUSPEND", "!power.isInteractive()",
        ):
            with self.subTest(required=required):
                self.assertIn(required, source)
        self.assertNotIn("Settings.Secure.putString", source)

    def test_model_keeps_actions_but_redacts_private_text(self):
        source = (SOURCE / "NotificationEntry.java").read_text(encoding="utf-8")
        for required in (
            "final String packageName", "final String channelId", "final String channelName",
            "final String groupKey", "final PendingIntent contentIntent", "final List<Action> actions",
            "notification.publicVersion", "Notification.VISIBILITY_SECRET", "actionsHidden",
            '"Content hidden"',
        ):
            with self.subTest(required=required):
                self.assertIn(required, source)

    def test_feed_route_dock_badge_settings_open_actions_dismiss_and_back(self):
        shell = (SOURCE / "ShellActivity.java").read_text(encoding="utf-8")
        surface = (SOURCE / "NotificationSurface.java").read_text(encoding="utf-8")
        store = (SOURCE / "NotificationStore.java").read_text(encoding="utf-8")
        for required in (
            'route.equals("systemux://notifications")', "NotificationStore.addObserver(this)",
            "NotificationStore.removeObserver(this)", "pane.notificationShortcut",
            "pane.notifications", "Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS",
            "entry.contentIntent.send", "action.pendingIntent.send", "ActivityOptions",
            "setLaunchDisplayId", "NotificationStore.dismiss(key)",
            "if (notificationsOpen)",
        ):
            with self.subTest(required=required):
                self.assertIn(required, shell)
        self.assertIn('"No notifications"', surface)
        self.assertIn('"Dismiss"', surface)
        self.assertIn("actions.dismiss(entry.key)", surface)
        self.assertIn("ENTRIES.put(entry.key, entry)", store)
        self.assertIn("Collections.sort(copy", store)


if __name__ == "__main__":
    unittest.main()
