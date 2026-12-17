"""pywebview im WKWebView mit der Content-Security-Policy von Zeitspur vertraeglich machen (nur Mac).

Die Oberflaeche erlaubt Skripte nur mit Nonce und kein eval (timeline_ui/index.html, Audit-Regel). WebView2 unter
Windows laesst eingespielten Code trotzdem eval benutzen, WebKit nicht. pywebview braucht es an zwei Stellen:
- api.js baut die Funktionen der Bruecke (window.pywebview.api.*) mit new Function - die CSP verweigert das,
  die Bruecke fehlt, "pywebviewready" kommt nie, und die Oberflaeche bleibt leer stehen;
- Window.evaluate_js packt jedes Skript in eval - darueber liefert pywebview auch die Antworten von Python an
  die Oberflaeche zurueck (util.js_bridge_call).
Statt die CSP aufzuweichen, baut Zeitspur die Bruecke hier ohne eval: dieselben Funktionen als gewoehnliche
Closures, und evaluate_js fuehrt das Skript direkt aus wie run_js (WKWebView liefert den Wert des letzten
Ausdrucks). Zeitspur selbst benutzt nur run_js. Geprueft fuer die gepinnte pywebview-Version (requirements.txt).
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

API_NEW_FUNCTION = """      nestedObject[functionName] = new Function(
        sanitize_params(params),
        funcBody
      );"""
API_CLOSURE = """      nestedObject[functionName] = (function (name) {
        return function () {
          var __id = (Math.random() + '').substring(2);
          var promise = new Promise(function (resolve, reject) {
            window.pywebview._checkValue(name, resolve, reject, __id);
          });
          window.pywebview._jsApiCallback(name, Array.prototype.slice.call(arguments), __id);
          return promise;
        };
      })(funcName);"""


def csp_safe_js(js_code: str) -> str:
    """Die Skripte von pywebview ohne new Function. ValueError, wenn die Stelle nicht (mehr) passt."""
    if js_code.count(API_NEW_FUNCTION) != 1:
        raise ValueError("pywebview: unbekannte Fassung von api.js - Bruecke nicht anpassbar")
    return js_code.replace(API_NEW_FUNCTION, API_CLOSURE)


def patch_pywebview() -> bool:
    """Einmal vor webview.start() aufrufen. True, wenn die Bruecke jetzt ohne eval auskommt."""
    import webview.util as util
    from webview.window import Window

    if getattr(util, "_zeitspur_csp_safe", False):
        return True
    original = util.load_js_files

    def load_js_files(window, platform):
        js_code, finish_script = original(window, platform)
        try:
            js_code = csp_safe_js(js_code)
        except ValueError:
            log.error("Bruecke zur Oberflaeche nicht anpassbar - die Oberflaeche bleibt vermutlich leer")
        return js_code, finish_script

    def evaluate_js(self, script, callback=None):
        """Ohne eval (CSP): fuehrt das Skript aus wie run_js; Ergebnis ist der Wert des letzten Ausdrucks."""
        return self.run_js(script)

    util.load_js_files = load_js_files
    Window.evaluate_js = evaluate_js
    util._zeitspur_csp_safe = True
    return True
