"""Build discovery must support normal Fabric inheritance and isolated profiles."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location("mcstore_build", Path(__file__).resolve().parents[1] / "fabric-mod/build.py")
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)


class BuildInstallationTests(unittest.TestCase):
    def test_inherited_profile_uses_parent_game_and_child_libraries(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            parent = root / "versions/26.3"
            child = root / "versions/fabric"
            parent.mkdir(parents=True)
            child.mkdir()
            (parent / "26.3.jar").write_bytes(b"fixture")
            (parent / "26.3.json").write_text(json.dumps({
                "javaVersion": {"majorVersion": 25}, "assetIndex": {"id": "34"},
                "libraries": [{"name": "example:shared:1"}, {"name": "example:base:1"}],
            }), encoding="utf-8")
            (child / "fabric.json").write_text(json.dumps({
                "inheritsFrom": "26.3", "mainClass": "net.fabricmc.loader.impl.launch.knot.KnotClient",
                "libraries": [{"name": "example:shared:2"}],
            }), encoding="utf-8")
            metadata, jar = build.resolve_version(root, "fabric")
            self.assertEqual(jar, parent / "26.3.jar")
            self.assertEqual(metadata["javaVersion"]["majorVersion"], 25)
            self.assertEqual(metadata["assetIndex"]["id"], "34")
            self.assertEqual({lib["name"] for lib in metadata["libraries"]}, {"example:shared:2", "example:base:1"})
            mods = root / "mods"
            mods.mkdir()
            api = mods / "fabric-api-test+26.3.jar"
            api.write_bytes(b"fixture")
            self.assertEqual(build.fabric_api_jar(root, "fabric"), api)
            local = child / "mods"
            local.mkdir()
            local_api = local / api.name
            local_api.write_bytes(b"fixture")
            self.assertEqual(build.fabric_api_jar(root, "fabric"), local_api)

    def test_cycle_and_path_escape_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "versions/loop"
            folder.mkdir(parents=True)
            (folder / "loop.json").write_text(json.dumps({"inheritsFrom": "loop"}), encoding="utf-8")
            with self.assertRaises(ValueError):
                build.resolve_version(root, "loop")
            with self.assertRaises(ValueError):
                build.resolve_version(root, "../outside")
