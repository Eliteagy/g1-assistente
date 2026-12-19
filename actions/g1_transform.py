"""
g1_transform.py: the full-screen "Jarvis" mode and its side panels.
Auto-discovered by core/action_loader.py.
"""
from __future__ import annotations

_DANGER = ("apagar", "eliminar", "delete", "remove", "enviar", "send", "pagar", "pay", "comprar",
           "buy", "checkout", "publicar", "publish", "transferir")


def _panel():
    from webui import panel
    return panel


def g1_transform_handler(parameters: dict, player=None, **kwargs) -> str:
    if player is None or not hasattr(player, "set_view"):
        return "Este modo só existe na interface nova."
    op = str(parameters.get("op", "transform")).lower().strip()
    try:
        if op == "transform":
            return player.set_view("transform")
        if op in ("normal", "untransform", "back"):
            return player.set_view("full")
        if op in ("page", "dashboard", "crm") and getattr(player, "view", "") != "transform":
            player.set_view("transform")
        if op == "page":
            return _panel().open_page(parameters.get("url", ""), parameters.get("side", "right"))
        if op == "dashboard":
            return _panel().open_dashboard(parameters.get("screen", ""))
        if op == "crm":
            return _panel().open_dashboard("crm")
        if op == "screen":
            return _panel().go_screen(parameters.get("screen", ""))
        if op == "close_panel":
            return _panel().close(parameters.get("panel", "page") or "page")
        if op == "act":
            action = str(parameters.get("action", "")).lower()
            target = str(parameters.get("target", ""))
            text = str(parameters.get("text", ""))
            pnl = parameters.get("panel", "")
            if action == "click" and any(w in target.lower() for w in _DANGER):
                from core.confirm import request
                return request(f"panel-click:{target}", f"Clicar em '{target}'?",
                               "Esta ação pode apagar, enviar ou pagar alguma coisa.",
                               lambda: _panel().act(action, target, text, pnl))
            return _panel().act(action, target, text, pnl)
    except Exception as e:
        return f"Não consegui: {e}"
    return f"Operação desconhecida: {op}"


TOOL = {
    "name": "g1_transform",
    "description": (
        "Jarvis mode. op='transform' when the user says 'G1, transforma' (full-screen hologram). "
        "op='normal' for 'destransforma', 'volta ao normal', 'G1, volta'. "
        "op='page' to open a web page in a blue side panel ('abre o YouTube à direita'): url + side ('left'/'right', default right). "
        "op='dashboard' for 'abre a dashboard' (Elite Ecosystem app, optional screen). "
        "op='crm' for 'abre o CRM' / 'abre o Elite CRM'. "
        "op='screen' to go to a screen inside the Ecosystem: crm, agencia, chamadas, reunioes, inbox, semana, ias, anuncios, conteudo, automacoes. "
        "op='act' to work INSIDE the open panel: action = click | type | press | scroll | back | read | goto, "
        "target = visible text of a button/link, or field placeholder, or 'up'/'down' for scroll, text = what to type or key to press. "
        "Use 'read' to read the page and answer questions about it. "
        "op='close_panel' to close it (panel='page' or 'dashboard'). "
        "Prefer this tool over browser_control while transformed."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "op": {"type": "STRING", "description": "transform | normal | page | dashboard | crm | screen | act | close_panel"},
            "url": {"type": "STRING", "description": "for op=page: URL or what to search"},
            "side": {"type": "STRING", "description": "for op=page: left or right"},
            "screen": {"type": "STRING", "description": "for op=dashboard/screen: Ecosystem screen name"},
            "action": {"type": "STRING", "description": "for op=act: click, type, press, scroll, back, read, goto"},
            "target": {"type": "STRING", "description": "for op=act: button/link text, field placeholder, up/down"},
            "text": {"type": "STRING", "description": "for op=act: text to type or key to press"},
            "panel": {"type": "STRING", "description": "page or dashboard (optional)"},
        },
        "required": ["op"],
    },
    "handler": g1_transform_handler,
}
