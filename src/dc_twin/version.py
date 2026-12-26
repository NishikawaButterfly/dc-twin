"""The version of the dc-twin package and the version of its simulation engine.

Nothing else sets either one: the build reads __version__ from this file, and the engine, the API
and the CLI import them. Every result records ENGINE_VERSION and its computation hash covers it,
so a new engine version changes every computation hash.
"""

__version__ = "0.3.0.dev0"
ENGINE_VERSION = "2.0.0-dev.1"
