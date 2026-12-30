"""LokSuno Stage 7 Voice Integration Bridge.

Connects the independent `loksuno-voice` module to LokSuno's real core services
behind fail-closed configuration flags (`voice_integration_enabled=False`,
`voice_live_calls_enabled=False`). Zero live calls/messages or hosted DDL executed here.
"""

from app.features.voice_bridge.router import router

__all__ = ["router"]
