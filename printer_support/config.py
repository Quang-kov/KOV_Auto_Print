import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    database: str
    fernet_key: str
    intake_token: str
    agent_token: str
    worker_token: str
    mode: str = "simulation"
    lease_seconds: int = 120
    session_ttl_seconds: int = 1800
    worker_id: str = "poc-windows-01"
    remote_profile: str | None = None
    rpa_remote_enabled: bool = False
    capture_token: str | None = None
    capture_enabled: bool = False

    def __post_init__(self):
        if self.mode not in {"simulation", "windows_remote", "windows_local"}:
            raise ValueError("Unknown execution mode")
        if type(self.rpa_remote_enabled) is not bool:
            raise ValueError('rpa_remote_enabled must be a Boolean')
        if type(self.capture_enabled) is not bool:
            raise ValueError('capture_enabled must be a Boolean')
        tokens = [self.intake_token, self.agent_token, self.worker_token]
        if len(set(tokens)) != 3 or any(len(t) < 32 for t in tokens):
            raise ValueError("Three distinct role tokens of at least 32 characters are required")
        if self.capture_token is not None and (not isinstance(self.capture_token, str)
                or len(self.capture_token) < 32 or self.capture_token in tokens):
            raise ValueError('Capture token must be distinct and at least 32 characters')
        if self.capture_enabled and self.capture_token is None:
            raise ValueError('Capture token required when capture is enabled')
        if not 30 <= self.lease_seconds <= 600:
            raise ValueError("Invalid lease duration")
        if not 60 <= self.session_ttl_seconds <= 7200:
            raise ValueError("Invalid credential retention duration")


def load_settings(path="runtime/config.json"):
    return Settings(**json.loads(Path(path).read_text(encoding="utf-8")))
