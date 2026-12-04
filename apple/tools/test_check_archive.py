import pathlib
import plistlib
import tempfile
import unittest

from check_archive import check_archive


class CheckArchiveTests(unittest.TestCase):
    def archive(self, version="0.1.0", build="2", complication_build=None,
                share_id="com.lunaschal.mobile.share", share_build=None,
                widgets_id="com.lunaschal.mobile.widgets", widgets_build=None,
                safari_id="com.lunaschal.mobile.safari", safari_build=None, safari_missing=None):
        root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(root))
        app = root / "Products/Applications/Lunaschal.app"
        for bundle, identifier, platform in (
            (app, "com.lunaschal.mobile", "iPhoneOS"),
            (app / "Watch/LunaschalWatch.app", "com.lunaschal.mobile.watchkitapp", "WatchOS"),
        ):
            bundle.mkdir(parents=True)
            info = dict(CFBundleIdentifier=identifier, CFBundleSupportedPlatforms=[platform],
                        CFBundleShortVersionString=version, CFBundleVersion=build,
                        ITSAppUsesNonExemptEncryption=False, NSMicrophoneUsageDescription="Record",
                        WKCompanionAppBundleIdentifier="com.lunaschal.mobile")
            (bundle / "Info.plist").write_bytes(plistlib.dumps(info))
            (bundle / "Assets.car").write_bytes(b"assets")
            privacy = dict(NSPrivacyTracking=False, NSPrivacyAccessedAPITypes=[dict(
                NSPrivacyAccessedAPIType="NSPrivacyAccessedAPICategoryDiskSpace",
                NSPrivacyAccessedAPITypeReasons=["E174.1"])])
            (bundle / "PrivacyInfo.xcprivacy").write_bytes(plistlib.dumps(privacy))
        appex = app / "Watch/LunaschalWatch.app/PlugIns/LunaschalWatchWidgets.appex"
        appex.mkdir(parents=True)
        (appex / "Info.plist").write_bytes(plistlib.dumps(dict(
            CFBundleIdentifier="com.lunaschal.mobile.watchkitapp.widgets",
            CFBundleSupportedPlatforms=["WatchOS"], CFBundleShortVersionString=version,
            CFBundleVersion=complication_build or build,
            NSExtension=dict(NSExtensionPointIdentifier="com.apple.widgetkit-extension"))))
        (appex / "PrivacyInfo.xcprivacy").write_bytes(b"manifest")
        share = app / "PlugIns/LunaschalShare.appex"
        share.mkdir(parents=True)
        (share / "Info.plist").write_bytes(plistlib.dumps(dict(
            CFBundleIdentifier=share_id, CFBundleSupportedPlatforms=["iPhoneOS"],
            CFBundleShortVersionString=version, CFBundleVersion=share_build or build,
            ITSAppUsesNonExemptEncryption=False,
            NSExtension=dict(NSExtensionPointIdentifier="com.apple.share-services"))))
        (share / "PrivacyInfo.xcprivacy").write_bytes(plistlib.dumps(dict(NSPrivacyTracking=False)))
        widgets = app / "PlugIns/LunaschalWidgets.appex"
        widgets.mkdir(parents=True)
        (widgets / "Info.plist").write_bytes(plistlib.dumps(dict(
            CFBundleIdentifier=widgets_id, CFBundleSupportedPlatforms=["iPhoneOS"],
            CFBundleShortVersionString=version, CFBundleVersion=widgets_build or build,
            ITSAppUsesNonExemptEncryption=False,
            NSExtension=dict(NSExtensionPointIdentifier="com.apple.widgetkit-extension"))))
        (widgets / "PrivacyInfo.xcprivacy").write_bytes(plistlib.dumps(dict(NSPrivacyTracking=False)))
        safari = app / "PlugIns/LunaschalSafari.appex"
        (safari / "lib").mkdir(parents=True)
        (safari / "Info.plist").write_bytes(plistlib.dumps(dict(
            CFBundleIdentifier=safari_id, CFBundleSupportedPlatforms=["iPhoneOS"],
            CFBundleShortVersionString=version, CFBundleVersion=safari_build or build,
            ITSAppUsesNonExemptEncryption=False,
            NSExtension=dict(NSExtensionPointIdentifier="com.apple.Safari.web-extension"))))
        (safari / "PrivacyInfo.xcprivacy").write_bytes(plistlib.dumps(dict(NSPrivacyTracking=False)))
        for name in ("manifest.json", "background.js", "content.js", "content.css", "lib/apply.js",
                     "lib/fields.js", "lib/fill.js", "lib/overlay.js", "lib/filename.js"):
            if name != safari_missing:
                (safari / name).write_text("//")
        return root

    def test_rejects_complications_built_with_another_number(self):
        with self.assertRaisesRegex(ValueError, "complication versions differ"):
            check_archive(self.archive(build="2", complication_build="1"), "2")

    def test_accepts_the_requested_build(self):
        check_archive(self.archive(build="1.4"), "1.4")
        check_archive(self.archive(build="2"))

    def test_rejects_an_archive_that_ignored_the_build_number(self):
        # What every release since the first one uploaded: XcodeGen's 1 / 1.0.
        with self.assertRaisesRegex(ValueError, "not the requested 2"):
            check_archive(self.archive(version="1.0", build="1"), "2")

    def test_rejects_an_unexpanded_build_setting(self):
        with self.assertRaisesRegex(ValueError, "not numeric"):
            check_archive(self.archive(build="$(CURRENT_PROJECT_VERSION)"))

    def test_rejects_widgets_that_are_not_ours_or_out_of_step(self):
        with self.assertRaisesRegex(ValueError, "widget extension identity"):
            check_archive(self.archive(widgets_id="com.example.widgets"))
        with self.assertRaisesRegex(ValueError, "widget extension versions differ"):
            check_archive(self.archive(build="3", widgets_build="1"))

    def test_rejects_a_safari_extension_that_is_not_ours_or_out_of_step(self):
        with self.assertRaisesRegex(ValueError, "Safari extension identity"):
            check_archive(self.archive(safari_id="com.example.safari"))
        with self.assertRaisesRegex(ValueError, "Safari extension versions differ"):
            check_archive(self.archive(build="3", safari_build="1"))

    def test_rejects_a_safari_extension_whose_web_files_were_not_copied(self):
        with self.assertRaisesRegex(ValueError, "missing lib/apply.js"):
            check_archive(self.archive(safari_missing="lib/apply.js"))

    def test_rejects_a_share_extension_that_is_not_ours_or_out_of_step(self):
        with self.assertRaisesRegex(ValueError, "share extension identity"):
            check_archive(self.archive(share_id="com.example.share"))
        with self.assertRaisesRegex(ValueError, "share extension versions differ"):
            check_archive(self.archive(build="3", share_build="1"))


if __name__ == "__main__":
    unittest.main()
