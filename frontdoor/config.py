"""Settings read from the environment (.env is loaded by the start script)."""
import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    # Signing secret of an HTTPS endpoint ("whsec_..." or raw). Empty = no signature check,
    # and then the HTTP server only listens on localhost (see __main__). Relay: not used.
    secret: str = field(default_factory=lambda: os.environ.get("SIMHOURS_SIGNING_SECRET", ""),
                        repr=False)
    # Relay transport (no public address): the front door connects out to Sim Hours.
    relay_url: str = field(default_factory=lambda: os.environ.get("SIMHOURS_RELAY_URL")
                           or "https://simhours.10academy.org/api/mcp/relay")
    relay_key: str = field(default_factory=lambda: os.environ.get("SIMHOURS_RELAY_KEY", ""),
                           repr=False)
    # How old a signed call may be before we refuse it (seconds).
    signature_max_age: int = int(os.environ.get("SIGNATURE_MAX_AGE", "300"))
    port: int = int(os.environ.get("PORT", "8080"))
    workdir: str = os.environ.get("OPERATOR_WORKDIR", os.path.abspath("./work"))
    name: str = os.environ.get("OPERATOR_NAME", "operator-agent")
    version: str = os.environ.get("OPERATOR_VERSION", "0.1.0")
    repo_url: str = os.environ.get("OPERATOR_REPO_URL", "")
    # deliver answers "deferred" if the work is not done after this long (contract: 60 s). That first answer is also what every
    # repeat gets, so it waits nearly as long as the contract allows.
    deliver_wait_s: float = float(os.environ.get("DELIVER_WAIT_S", "50"))
    # deliver answers with `ack`, one line on what the event led to. The contract names the field and not its type; DELIVER_ACK=off leaves it out.
    deliver_ack: bool = os.environ.get("DELIVER_ACK", "on").lower() != "off"
    # stop waits this long for a world write already on the wire (contract: 15 s in all).
    stop_wait_s: float = float(os.environ.get("STOP_WAIT_S", "8"))

    @property
    def db_path(self) -> str:
        os.makedirs(self.workdir, exist_ok=True)
        return os.path.join(self.workdir, "frontdoor.sqlite3")


settings = Settings()
