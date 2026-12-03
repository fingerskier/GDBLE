import configparser
from pathlib import Path
import unittest

import artifact_provenance as provenance

MANIFEST = Path(__file__).resolve().parent.parent / "addons/gdble/gdble.gdextension"


class ManifestTests(unittest.TestCase):
    def test_every_native_library_has_manifest_keys(self):
        parser = configparser.ConfigParser(delimiters=("=",))
        parser.optionxform = str
        parser.read(MANIFEST, encoding="utf-8")
        libraries = {key: value.strip('"') for key, value in parser["libraries"].items()}
        for name in provenance.NATIVE:
            bundle = name.split("/", 1)[0]
            path = "res://addons/gdble/" + (bundle if bundle.endswith(".xcframework") else name)
            for profile in ("debug", "release"):
                keys = [key for key, value in libraries.items() if value == path and key.split(".")[1:2] == [profile]]
                self.assertTrue(keys, f"{name} has no {profile} key in {MANIFEST.name}")


if __name__ == "__main__":
    unittest.main()
