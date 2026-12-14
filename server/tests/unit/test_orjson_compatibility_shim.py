"""Keep transitive ``orjson`` imports on the patched compatibility implementation."""

import importlib

import meteorjson


def test_orjson_import_uses_meteorjson_compatibility_shim() -> None:
    compatible = importlib.import_module("orjson")

    assert compatible is meteorjson
    assert compatible.loads(compatible.dumps({"ready": True})) == {"ready": True}
