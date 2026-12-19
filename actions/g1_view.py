"""
g1_view.py: switch G1 between the full window and the floating bubble.
Auto-discovered by core/action_loader.py.
"""
from __future__ import annotations


def g1_view_handler(parameters: dict, player=None, **kwargs) -> str:
    mode = str(parameters.get("mode", "bubble")).lower().strip()
    if player is None or not hasattr(player, "set_view"):
        return "Este modo só existe na interface nova."
    return player.set_view(mode)


TOOL = {
    "name": "g1_view",
    "description": (
        "Switches the G1 interface between the full window and a small floating bubble that "
        "follows the mouse cursor. Use mode='bubble' when the user says things like "
        "'G1, modo bola', 'recolhe-te', 'fica pequeno', 'modo retrátil', 'minimiza-te'. "
        "Use mode='full' when the user says 'G1, abre', 'mostra-te', 'abre a janela', 'volta ao normal'. "
        "This does NOT shut down the assistant."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "mode": {
                "type": "STRING",
                "description": "'bubble' for the floating ball, 'full' for the normal window",
            }
        },
        "required": ["mode"],
    },
    "handler": g1_view_handler,
}
