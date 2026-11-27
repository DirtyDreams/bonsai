"""bonsai — wtyczka statusu lokalnego llama-servera.

Połowa agentowa jest pusta: brak narzędzi, hooków i dostawcy pamięci. Praca dzieje
się w ``desktop/plugin.js`` (chip w pasku) i ``dashboard/plugin_api.py`` (``/status``
+ ``/start|/stop|/restart``).
"""


def register(ctx=None):
    """Kontrakt hosta: wtyczka nie wnosi nic do rdzenia agenta."""

    return None
