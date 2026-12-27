from pathlib import Path
from xml.etree import ElementTree


def test_mobile_private_preferences_stay_excluded():
    main = Path(__file__).resolve().parents[2] / "mobile/android/app/src/main"
    android = "{http://schemas.android.com/apk/res/android}"
    app = ElementTree.parse(main / "AndroidManifest.xml").find("application")
    assert app.get(android + "allowBackup") == "false"
    assert app.get(android + "fullBackupContent") == "false"
    assert app.get(android + "dataExtractionRules") == "@xml/privacy"
    rules = ElementTree.parse(main / "res/xml/privacy.xml")
    for channel in ("cloud-backup", "device-transfer"):
        assert rules.find(channel + "/exclude[@domain='sharedpref'][@path='.']") is not None
