from importlib.metadata import version

import buska_core


def test_version_matches_package_metadata():
    assert buska_core.__version__ == version("buska-core")
