# -*- coding: utf-8 -*-
"""Ventana de vinculación con código QR.

Muestra un QR que lleva directo a la página de autorización (con el código ya puesto),
la dirección corta y el código para escribirlo a mano, y una cuenta atrás. Mientras
está abierta va llamando a poll() hasta que devuelve algo (vinculado), caduca o el
usuario pulsa Atrás. Se pinta con controles propios, así que se ve igual en cualquier skin.
"""

import os
import time

import xbmc
import xbmcgui

import segno

# Acciones de Kodi que cierran la ventana: Atrás, Esc, Detener, menú contextual atrás.
_CLOSE_ACTIONS = {9, 10, 13, 92, 110, 122}

W, H = 1280, 720
PX, PY, PW, PH = 150, 105, 980, 510  # panel
QR = 340


def make_qr_png(url, path):
    """QR (nivel M) en PNG, oscuro sobre blanco con margen; sin depender de Pillow."""
    qr = segno.make(url, error="m", micro=False)
    # ~ 340 px de lado: escala según la versión del QR para que sea nítido.
    scale = max(4, int(QR / (qr.symbol_size(border=2)[0])) + 1)
    qr.save(path, kind="png", scale=scale, border=2, dark="#0b0d1a", light="#ffffff")
    return path


class LinkWindow(xbmcgui.WindowDialog):
    def __init__(self, media_dir, service, qr_path, short_url, code, expires_in, method_hint=""):
        super().__init__()
        self.cancelled = False
        self.expires_in = max(1, int(expires_in))
        self.started = time.time()
        m = lambda n: os.path.join(media_dir, n)  # noqa: E731

        self.addControl(xbmcgui.ControlImage(0, 0, W, H, m("ui_dim.png")))
        self.addControl(xbmcgui.ControlImage(PX, PY, PW, PH, m("ui_panel.png")))

        # Columna izquierda: QR sobre una tarjeta blanca
        qx, qy = PX + 50, PY + 70
        self.addControl(xbmcgui.ControlImage(qx - 10, qy - 10, QR + 20, QR + 20, m("ui_qrcard.png")))
        self.addControl(xbmcgui.ControlImage(qx, qy, QR, QR, qr_path, aspectRatio=0))
        self.addControl(xbmcgui.ControlLabel(qx - 10, qy + QR + 22, QR + 20, 30,
                                             "[B]Escanéalo con el móvil[/B]", font="font13",
                                             textColor="FFE8E6FF", alignment=0x00000002))

        # Columna derecha
        rx, rw = PX + 470, PW - 470 - 50
        self.addControl(xbmcgui.ControlImage(rx, PY + 52, 56, 56, m("ui_emblem.png"), aspectRatio=2))
        self.addControl(xbmcgui.ControlLabel(rx + 72, PY + 50, rw - 72, 34, "NEBULA",
                                             font="font13", textColor="FF9DE8FF"))
        self.addControl(xbmcgui.ControlLabel(rx + 72, PY + 76, rw - 72, 40, f"[B]Vincular {service}[/B]",
                                             font="font30_title", textColor="FFFFFFFF"))

        steps = (
            "[COLOR FF9DE8FF]1[/COLOR]  Escanea el QR: se abre la página de "
            f"{service} con el código ya puesto.\n"
            "[COLOR FFC69BFF]2[/COLOR]  Inicia sesión si te lo pide y confirma.\n"
            "[COLOR FFF08BE0]3[/COLOR]  Esta pantalla se cierra sola al terminar."
        )
        box = xbmcgui.ControlTextBox(rx, PY + 140, rw, 130, font="font12", textColor="FFD6D4EE")
        self.addControl(box)
        box.setText(steps)

        self.addControl(xbmcgui.ControlLabel(rx, PY + 280, rw, 30,
                                             f"¿Sin móvil? Entra en [B]{short_url}[/B] y escribe:",
                                             font="font12", textColor="FFA9A6C8"))
        self.addControl(xbmcgui.ControlImage(rx, PY + 318, rw, 84, m("ui_codebox.png")))
        self.addControl(xbmcgui.ControlLabel(rx, PY + 330, rw, 60, f"[B]{code}[/B]", font="font45",
                                             textColor="FFFFFFFF", alignment=0x00000002 | 0x00000004))

        # Cuenta atrás con barra
        self.bar_w = rw
        self.bar_x, self.bar_y = rx, PY + 428
        self.addControl(xbmcgui.ControlImage(rx, self.bar_y, rw, 6, m("ui_bar_bg.png")))
        self.bar = xbmcgui.ControlImage(rx, self.bar_y, rw, 6, m("ui_bar.png"))
        self.addControl(self.bar)
        self.status = xbmcgui.ControlLabel(rx, self.bar_y + 14, rw, 28, "", font="font12", textColor="FFA9A6C8")
        self.addControl(self.status)
        hint = method_hint or "Atrás para cancelar"
        self.addControl(xbmcgui.ControlLabel(rx, self.bar_y + 14, rw, 28, hint, font="font12",
                                             textColor="FF7D7A9E", alignment=0x00000001))
        self.tick()

    def left(self):
        return max(0, int(self.expires_in - (time.time() - self.started)))

    def tick(self, extra=""):
        left = self.left()
        self.status.setLabel(extra or f"Esperando… caduca en {left // 60}:{left % 60:02d}")
        self.bar.setWidth(max(1, int(self.bar_w * left / self.expires_in)))

    def onAction(self, action):
        if action.getId() in _CLOSE_ACTIONS:
            self.cancelled = True


def run(media_dir, profile_dir, service, url, short_url, code, expires_in, poll, interval=5):
    """Abre la ventana y llama a poll() cada `interval` segundos.

    Devuelve lo que devuelva poll() en cuanto no sea None; None si se cancela o caduca.
    Si poll() lanza una excepción, se cierra la ventana y se propaga.
    """
    os.makedirs(profile_dir, exist_ok=True)
    # Nombre único: Kodi guarda en caché las imágenes por ruta.
    qr_path = os.path.join(profile_dir, f"qr-{int(time.time())}-{abs(hash(code)) % 100000}.png")
    make_qr_png(url, qr_path)
    win = LinkWindow(media_dir, service, qr_path, short_url, code, expires_in)
    monitor = xbmc.Monitor()
    result = None
    try:
        win.show()
        next_poll = time.time() + 2
        while not win.cancelled and win.left() > 0 and not monitor.abortRequested():
            if time.time() >= next_poll:
                result = poll()
                if result is not None:
                    win.tick("[COLOR FF8CF0B4]¡Listo! Cuenta vinculada[/COLOR]")
                    xbmc.sleep(900)
                    break
                next_poll = time.time() + interval
            win.tick()
            if monitor.waitForAbort(0.25):
                break
    finally:
        win.close()
        del win
        try:
            os.remove(qr_path)
        except OSError:
            pass
    return result
