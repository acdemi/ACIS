"""The OpenAPI document must advertise the package version, not a stale literal."""

from __future__ import annotations

import acis
import acis.api.app as app_module


def test_openapi_version_matches_package_version():
    assert app_module.app.version == acis.__version__
    assert app_module.app.openapi()["info"]["version"] == acis.__version__
