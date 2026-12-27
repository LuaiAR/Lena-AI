from pathlib import Path
from xml.etree import ElementTree


def test_android_launcher_name():
    root = Path(__file__).resolve().parents[2]
    app = ElementTree.parse(root / "mobile/android/app/src/main/AndroidManifest.xml").find("application")
    label = "{http://schemas.android.com/apk/res/android}label"
    assert app.get(label) == "Lena AI"
    assert app.find("activity").get(label, app.get(label)) == "Lena AI"
