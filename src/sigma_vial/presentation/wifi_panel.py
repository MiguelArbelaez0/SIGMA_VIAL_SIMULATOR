"""Cliente TCP del ESP32. La sesión se confirma al recibir PONG."""

import re
import sys
from time import monotonic

from PySide6.QtCore import QIODevice, QProcess, QSettings, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtNetwork import QAbstractSocket, QHostAddress, QTcpSocket
from PySide6.QtSerialPort import QSerialPort
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QGroupBox,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QToolTip,
)

from sigma_vial.infrastructure.presentation_wifi import PRESENTATION_SSID, wlan_ssids
from sigma_vial.infrastructure.usb_camera import com_port


def demand_text(response):
    match = re.fullmatch(
        r"OK NS=(\d+) EO=(\d+) TOTAL=(\d+) MAYOR=(NS|EO|EMPATE|SIN_DEMANDA)"
        r"(?: N=\d+ S=\d+ E=\d+ O=\d+)?",
        response,
    )
    if not match:
        return ""
    ns, eo, total, axis = match.groups()
    if axis == "SIN_DEMANDA":
        return "No hay vehículos esperando en el cruce."
    count = int(eo if axis == "EO" else ns)
    vehicles = "vehículo" if count == 1 else "vehículos"
    if axis == "EMPATE":
        return f"Empate: {count} {vehicles} en cada eje ({total} en total)."
    name = "Norte y Sur" if axis == "NS" else "Oriente y Occidente"
    return f"Hay más vehículos esperando entre {name}: {count} de {total} en total."


class WifiPanel(QGroupBox):
    def __init__(self, queue_counts=None, settings=None, north_observation=lambda: None):
        super().__init__("Procesador ESP32")
        self.settings = (
            settings if settings is not None else QSettings("SIGMA VIAL", "Procesador ESP32")
        )
        self.address = QLineEdit(self.settings.value("ip", "192.168.4.1", type=str))
        self.address.setPlaceholderText("IP del monitor serie")
        self.address.hide()
        self.button = QPushButton("Conectar al ESP32", self)
        self.change_address = QPushButton("Cambiar dirección")
        self.change_address.clicked.connect(self.edit_address)
        self.queue_counts = queue_counts
        self.north_observation = north_observation
        self.sample_token = None
        self.decision = None
        self.sample_button = QPushButton("Consultar vehículos en espera")
        self.sample_button.setEnabled(False)
        self.sample_button.clicked.connect(self.send_sample)
        self.camera_mode = QCheckBox("Procesar imágenes de las cuatro cámaras en el ESP32")
        self.camera_mode.setToolTip(
            "Las cámaras deben estar conectadas por Wi-Fi al punto de acceso del procesador."
        )
        self.camera_mode.toggled.connect(self._camera_mode_changed)
        self.calibrate_cameras = QPushButton("Calibrar cámaras con las vías vacías")
        self.calibrate_cameras.hide()
        self.calibrate_cameras.setEnabled(False)
        self.calibrate_cameras.clicked.connect(self.request_camera_calibration)
        self.sent = QLabel()
        self.reply = QLabel()
        for label in (self.sent, self.reply):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.hide()
        self.status = QLabel("Sin conexión")
        self.status.setWordWrap(True)
        self.wifi_settings = QPushButton("Abrir Wi-Fi de Windows")
        self.wifi_settings.hide()
        self.wifi_settings.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("ms-settings:network-wifi"))
        )
        layout = QGridLayout(self)
        self.result = QLabel()
        self.result.setWordWrap(True)
        self.result.hide()
        self.counts = QLabel()
        self.counts.setWordWrap(True)
        self.counts.hide()
        self.details = QCheckBox("Ver mensajes técnicos")
        self.details.hide()
        self.details.toggled.connect(self.sent.setVisible)
        self.details.toggled.connect(self.reply.setVisible)
        layout.addWidget(self.status, 0, 0)
        layout.addWidget(self.change_address, 0, 1)
        layout.addWidget(self.address, 1, 0)
        layout.addWidget(self.sample_button, 1, 1)
        layout.addWidget(self.camera_mode, 2, 0, 1, 2)
        layout.addWidget(self.calibrate_cameras, 3, 0, 1, 2)
        layout.addWidget(self.result, 4, 0, 1, 2)
        layout.addWidget(self.counts, 5, 0, 1, 2)
        layout.addWidget(self.details, 6, 0, 1, 2)
        layout.addWidget(self.sent, 7, 0, 1, 2)
        layout.addWidget(self.reply, 8, 0, 1, 2)
        layout.addWidget(self.wifi_settings, 9, 0, 1, 2)
        self.button.clicked.connect(self.toggle)
        self.address.returnPressed.connect(self.toggle)
        self.socket = None
        self.running = False
        self.ready = False
        self.pending = None
        self.wlan = QProcess(self)
        self.wlan.finished.connect(self._wlan_finished)
        self.check_network = False
        self.auto_timer = QTimer(self)
        self.auto_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.auto_timer.setInterval(1000)
        self.auto_timer.timeout.connect(self.send_sample)
        self.retry = QTimer(self)
        self.retry.setSingleShot(True)
        self.retry.timeout.connect(self.connect_device)

    def edit_address(self):
        dialog = QInputDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle("Cambiar dirección del ESP32")
        dialog.setLabelText("Puerto USB (ej. COM3) o dirección IPv4 del procesador")
        dialog.setTextValue(self.address.text())
        dialog.textValueSelected.connect(self.apply_address)
        dialog.open()

    def apply_address(self, text):
        ip = QHostAddress(text.strip())
        port = com_port(text)
        if not port and ip.protocol() != QAbstractSocket.NetworkLayerProtocol.IPv4Protocol:
            self.change_address.setToolTip("Introduce un puerto COM o una dirección IPv4 válida.")
            QToolTip.showText(
                self.change_address.mapToGlobal(self.change_address.rect().center()),
                self.change_address.toolTip(),
                self.change_address,
            )
            return
        self.change_address.setToolTip("")
        address = port or ip.toString()
        if address == self.address.text() and self.socket is not None:
            return
        self.disconnect_device()
        self.address.setText(address)
        self.toggle()

    def set_running(self, running):
        self.running = running
        self.decision = None
        self.accept_decision = False
        if not self.ready:
            return
        if running:
            self.status.setText("Esperando primera muestra")
            self.auto_timer.start()
        else:
            self.auto_timer.stop()
            self.status.setText(
                "En pausa" if self.reply.text() else "En pausa · esperando primera muestra"
            )

    def reset_samples(self):
        reconnect = self.socket is not None or self.retry.isActive()
        self.disconnect_device()
        self.running = False
        self.sent.clear()
        self.reply.clear()
        self.result.clear()
        self.result.hide()
        if reconnect:
            self.connect_device()

    def send_sample(self):
        if not self.ready or self.pending is not None:
            return
        if self.camera_mode.isChecked():
            self.sample_token = None
            self.accept_decision = self.running
            self.sample_time = monotonic()
            self.pending = "CAMARAS"
            self.sample_button.setEnabled(False)
            self.calibrate_cameras.setEnabled(False)
            self.socket.write(b"CAMARAS\n")
            self.timer.start(5000)
            return
        if self.queue_counts is None:
            return
        counts = list(self.queue_counts())
        observation = self.north_observation()
        self.sample_token = None
        if observation is not None:
            self.sample_token, counts[0] = observation
        self.accept_decision = self.running and observation is not None
        self.sample_time = monotonic()
        self.pending = "TRAFICO " + " ".join(str(count) for count in counts)
        self.sample_button.setEnabled(False)
        self.calibrate_cameras.setEnabled(False)
        self.socket.write((self.pending + "\n").encode("ascii"))
        self.timer.start(5000)

    def processor_axis(self):
        if self.decision and self.ready and self.running:
            token, axis, timestamp, camera_source = self.decision
            if camera_source and self.camera_mode.isChecked() and monotonic() - timestamp <= 2:
                return axis
            current = self.north_observation()
            if (
                not camera_source
                and current
                and current[0] is token
                and monotonic() - timestamp <= 2
            ):
                return axis
            self.decision = None
        return None

    def _camera_mode_changed(self, enabled):
        self.calibrate_cameras.setVisible(enabled)
        self.calibrate_cameras.setEnabled(self.ready and enabled and self.pending is None)

    def request_camera_calibration(self):
        if not self.ready or self.pending is not None:
            return
        self.pending = "CALIBRAR"
        self.sample_button.setEnabled(False)
        self.calibrate_cameras.setEnabled(False)
        self.socket.write(b"CALIBRAR\n")
        self.timer.start(5000)

    def toggle(self):
        if self.socket is not None:
            self.disconnect_device()
        else:
            self.retry.stop()
            self.check_network = (
                sys.platform == "win32" and self.address.text().strip() == "192.168.4.1"
            )
            self.connect_device()

    def _wlan_finished(self, code, exit_status):
        args = self.wlan.arguments()
        names = wlan_ssids(bytes(self.wlan.readAllStandardOutput()))
        if code or not self.check_network or self.ready:
            return
        if args == ["wlan", "show", "interfaces"] and names == {b"Estudiantes-CEIPA"}:
            self.check_network = False
            if QSettings("SIGMA VIAL", "Cámaras").value("red_wifi") != "ceipa":
                self.wlan.start("netsh", ["wlan", "connect", f"name={PRESENTATION_SSID}"])

    def connect_device(self):
        ip = QHostAddress(self.address.text().strip())
        port = com_port(self.address.text())
        if not port and ip.protocol() != QAbstractSocket.NetworkLayerProtocol.IPv4Protocol:
            self.status.setText("Introduce la dirección IPv4 del monitor serie.")
            self.address.show()
            return
        socket = QSerialPort(self) if port else QTcpSocket(self)
        self.socket = socket
        self.address.hide()
        socket.setReadBufferSize(64)
        self.pending = None
        timer = self.timer = QTimer(socket)
        timer.setSingleShot(True)

        def finish(message):
            if self.socket is socket:
                check_network = self.check_network
                self.disconnect_device(message)
                self.check_network = check_network
                if check_network and self.wlan.state() == QProcess.ProcessState.NotRunning:
                    self.wlan.start("netsh", ["wlan", "show", "interfaces"])
                self.button.setText("Reintentar")
                self.retry.start(4000)

        def receive():
            if self.socket is not socket:
                return
            if not socket.canReadLine():
                if socket.bytesAvailable() >= 64:
                    finish("Respuesta TCP demasiado larga")
                return
            response = bytes(socket.readLine()).rstrip(b"\r\n").decode("ascii", errors="replace")
            if port:
                # El puerto serie también publica diagnósticos del punto de acceso.
                while response != "PONG" and not response.startswith(("OK ", "ERROR ")):
                    if not socket.canReadLine():
                        return
                    response = bytes(socket.readLine()).strip().decode("ascii", errors="replace")
            if self.pending is not None and response.startswith(("OK ", "ERROR ")):
                timer.stop()
                self.reply.setText(f"ESP32 responde: {response}")
                self.details.show()
                if self.pending == "CALIBRAR":
                    self.sent.setText("PC solicita recalibrar las cuatro cámaras")
                    self.counts.setText("Deja las vías vacías y las cámaras quietas unos segundos.")
                    self.counts.show()
                    self.pending = None
                    self.sample_button.setEnabled(True)
                    self.calibrate_cameras.setEnabled(self.camera_mode.isChecked())
                    self.status.setText("Calibración de cámaras solicitada")
                    return
                request = self.pending
                self.sent.setText(
                    "PC solicita una muestra de las cuatro cámaras"
                    if request == "CAMARAS"
                    else f"PC envía (N, S, E, O): {request}"
                )
                if request == "CAMARAS":
                    camera_counts = re.search(r" N=(\d+) S=(\d+) E=(\d+) O=(\d+)$", response)
                    if camera_counts:
                        n, s, e, o = camera_counts.groups()
                        self.counts.setText(
                            "Imágenes procesadas por el ESP32\n"
                            f"Norte: {n}   Sur: {s}   Oriente: {e}   Occidente: {o}"
                        )
                    else:
                        self.counts.setText(
                            "Falta una imagen reciente de alguna cámara. "
                            "La simulación sigue activa."
                        )
                else:
                    n, s, e, o = request.split()[1:]
                    source = (
                        "Norte medido por cámara · Otros accesos simulados"
                        if self.sample_token is not None
                        else "Filas medidas por el simulador"
                    )
                    self.counts.setText(
                        f"{source}\nNorte: {n}   Sur: {s}   Oriente: {e}   Occidente: {o}"
                    )
                self.pending = None
                self.sample_button.setEnabled(True)
                self.calibrate_cameras.setEnabled(self.camera_mode.isChecked())
                summary = demand_text(response)
                self.decision = None
                if summary and self.accept_decision:
                    axis = {"NS": "ns", "EO": "ew"}.get(response.rsplit("=", 1)[-1])
                    if request == "CAMARAS" and axis is None:
                        axis = {"MAYOR=NS": "ns", "MAYOR=EO": "ew"}.get(
                            re.search(r"MAYOR=(NS|EO)", response).group(0)
                            if re.search(r"MAYOR=(NS|EO)", response)
                            else ""
                        )
                    if axis:
                        self.decision = (
                            self.sample_token,
                            axis,
                            self.sample_time,
                            request == "CAMARAS",
                        )
                        if self.processor_axis():
                            name = "Norte–Sur" if axis == "ns" else "Oriente–Occidente"
                            summary += f" El procesador pide dar paso a {name}."
                self.result.setText(summary)
                self.result.setVisible(bool(summary))
                self.counts.setVisible(bool(summary))
                if not summary:
                    self.status.setText(
                        "Esperando imágenes recientes de las cuatro cámaras"
                        if request == "CAMARAS"
                        else "La placa no pudo interpretar estos conteos."
                    )
                else:
                    self.status.setText("Datos actuales" if self.running else "En pausa")
            elif not self.ready and response == "PONG":
                timer.stop()
                self.ready = True
                self.check_network = False
                self.wifi_settings.hide()
                self.settings.setValue("ip", port or ip.toString())
                self.button.setText(f"ESP32 conectado · {port}" if port else "ESP32 conectado")
                self.button.setToolTip("Desconectar del ESP32")
                self.sent.clear()
                self.reply.clear()
                self.status.setText("Placa conectada. Esperando el primer conteo.")
                self.sample_button.setEnabled(self.queue_counts is not None)
                self.calibrate_cameras.setEnabled(self.camera_mode.isChecked())
                if self.running:
                    self.auto_timer.start()
            else:
                finish("Respuesta TCP inesperada")

        def send_ping():
            if self.socket is not socket:
                return
            self.status.setText("Esperando que responda la placa…")
            socket.write(b"PING\n")
            timer.start(5000)

        def timeout():
            if self.pending is not None:
                finish("Tiempo agotado sin respuesta a la muestra")
            elif port:
                finish(f"La placa no respondió por {port}")
            elif socket.state() == QAbstractSocket.SocketState.ConnectedState:
                finish("Se abrió la conexión, pero la placa no respondió")
            else:
                finish("Tiempo agotado al conectar al puerto TCP 5050")

        timer.timeout.connect(timeout)
        self.status.setText(
            "Reconectando · lectura desactualizada"
            if self.reply.text()
            else "Conectando al puerto TCP 5050…"
        )
        self.button.setText("Conectando…")
        self.button.setToolTip("Cancelar el intento de conexión")
        self.address.setEnabled(False)
        if port:
            self.status.setText(f"Conectando a {port} por USB…")
            socket.setPortName(port)
            socket.setBaudRate(115200)
            if not socket.open(QIODevice.OpenModeFlag.ReadWrite):
                finish(socket.errorString())
                return

            def serial_handshake():
                if self.socket is socket:
                    socket.clear()
                    socket.readyRead.connect(receive)
                    send_ping()

            socket.errorOccurred.connect(
                lambda error: (
                    finish(socket.errorString())
                    if error != QSerialPort.SerialPortError.NoError
                    else None
                )
            )
            QTimer.singleShot(1500, socket, serial_handshake)
            return
        socket.connected.connect(send_ping)
        socket.readyRead.connect(receive)
        socket.errorOccurred.connect(lambda _: finish(socket.errorString()))
        socket.disconnected.connect(lambda: finish("Desconectado"))
        timer.start(5000)
        socket.connectToHost(ip, 5050)

    def disconnect_device(self, message=""):
        self.check_network = False
        self.retry.stop()
        self.auto_timer.stop()
        self.ready = False
        self.decision = None
        self.result.hide()
        self.counts.hide()
        self.details.setChecked(False)
        self.details.hide()
        self.pending = None
        socket, self.socket = self.socket, None
        if socket is not None:
            if isinstance(socket, QSerialPort):
                socket.close()
            else:
                socket.abort()
            socket.deleteLater()
        self.sample_button.setEnabled(False)
        self.calibrate_cameras.setEnabled(False)
        self.address.setEnabled(True)
        self.button.setText("Conectar al ESP32")
        self.button.setToolTip("")
        state = "Sin conexión · lectura desactualizada" if self.reply.text() else "Sin conexión"
        presentation = self.address.text().strip() == "192.168.4.1"
        self.wifi_settings.setVisible(bool(message) and presentation and sys.platform == "win32")
        if message:
            if port := com_port(self.address.text()):
                self.status.setText(f"{state}. {port}: {message}. Reintento automático.")
                return
            network_hint = (
                "Alimenta el ESP32 por USB y selecciona SIGMA-VIAL-Prueba-cf98 en el Wi-Fi del PC"
                if presentation
                else "Comprueba que el PC pueda llegar a la IP del ESP32"
            )
            endpoint = f"{self.address.text().strip()}:5050"
            state = f"{state}. {network_hint}. Reintento automático. {endpoint} · {message}"
        self.status.setText(state)
