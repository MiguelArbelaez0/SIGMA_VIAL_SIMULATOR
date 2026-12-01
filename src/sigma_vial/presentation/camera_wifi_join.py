"""Conexión al perfil Wi-Fi guardado sin bloquear la Central de Monitoreo."""

from time import monotonic

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from sigma_vial.infrastructure.presentation_wifi import (
    PRESENTATION_SSID,
    active_windows_profile,
    refresh_windows_scan,
    wlan_ssids,
)


class CameraWifiJoin(QObject):
    finished = Signal(bool)

    def __init__(self, parent):
        super().__init__(parent)
        self.process = QProcess(self)
        self.process.finished.connect(self._read_result)
        self.process.errorOccurred.connect(self._process_error)
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self._run)
        self.deadline = QTimer(self, singleShot=True)
        self.deadline.timeout.connect(lambda: self._finish(False))
        self.restore_profile = None

    def start(self):
        if self.deadline.isActive():
            return
        self.next_command = ["show", "interfaces"]
        self.next_attempt = 0
        self.attempted = False
        self.deadline.start(35000)
        self._run()

    def _run(self):
        self.process.start("netsh", ["wlan", *self.next_command])

    def _read_result(self, code, _status):
        output = bytes(self.process.readAllStandardOutput())
        if not self.deadline.isActive():
            return
        if self.next_command == ["show", "interfaces"]:
            if code == 0 and PRESENTATION_SSID.encode() in wlan_ssids(output):
                self._finish(True)
                return
            if monotonic() >= self.next_attempt:
                profile = active_windows_profile(output)
                if self.attempted and not self.restore_profile and profile:
                    self.restore_profile = profile
                    self.next_command = ["disconnect", f"interface={profile[0]}"]
                    self.next_attempt = 0
                    self.timer.start(0)
                    return
                refresh_windows_scan(output)
                self.next_attempt = monotonic() + 9
                self.next_command = ["show", "networks"]
                self.timer.start(3500)
                return
        elif self.next_command == ["show", "networks"]:
            self.attempted = True
            self.next_command = ["connect", f"name={PRESENTATION_SSID}"]
            if self.restore_profile:
                self.next_command.append(f"interface={self.restore_profile[0]}")
            self.timer.start(0)
            return
        self.next_command = ["show", "interfaces"]
        self.timer.start(800)

    def _process_error(self, error):
        if self.deadline.isActive() and error == QProcess.ProcessError.FailedToStart:
            self._finish(False)

    def _finish(self, success):
        if success:
            self.restore_profile = None
        self.cancel()
        self.finished.emit(success)

    def cancel(self):
        self.timer.stop()
        self.deadline.stop()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
            self.process.waitForFinished(500)
        if self.restore_profile:
            interface, profile = self.restore_profile
            self.restore_profile = None
            QProcess.startDetached(
                "netsh", ["wlan", "connect", f"interface={interface}", f"name={profile}"]
            )
