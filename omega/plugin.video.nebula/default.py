# -*- coding: utf-8 -*-
"""Punto de entrada del plugin de Nebula para Kodi (la lógica vive en resources/lib/plugin.py)."""

import os
import sys

import xbmcaddon

_LIB = os.path.join(xbmcaddon.Addon("plugin.video.nebula").getAddonInfo("path"), "resources", "lib")
if _LIB not in sys.path:
    sys.path.insert(0, _LIB)

import plugin  # noqa: E402

if __name__ == "__main__":
    plugin.router(sys.argv)
