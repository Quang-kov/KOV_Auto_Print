"""Explicit simulation: never opens UltraViewer, downloads installers or prints."""
from .windows import DriverStop, CustomerAction


class SimulatedDriver:
    def __init__(self, job):
        self.job = job
        self.installed = job["scenario"] != "missing_app"

    def connect(self):
        if self.job["scenario"] == "connection_failure":
            raise DriverStop("CONNECTION_FAILED")

    def probe_app(self):
        return self.installed

    def install_app(self):
        if self.job["scenario"] == "admin_required" and not self.job["customer_actions_done"]:
            raise CustomerAction("ADMIN_APPROVAL")
        self.installed = True

    def check_printer(self):
        scenario = self.job["scenario"]
        if scenario == "reconnect_usb" and not self.job["customer_actions_done"]:
            raise CustomerAction("RECONNECT_USB")
        if scenario == "admin_required" and not self.job["customer_actions_done"]:
            raise CustomerAction("ADMIN_APPROVAL")
        if scenario == "unknown_device":
            raise DriverStop("UNKNOWN_DEVICE")
        if scenario == "driver_failure":
            raise DriverStop("DRIVER_FAILED")
        return True

    def print_test(self):
        return True

    def close(self):
        pass
