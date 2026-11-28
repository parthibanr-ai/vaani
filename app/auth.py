"""Demo users and role permissions."""
import hmac
from dataclasses import dataclass

from app import config

READ = {"search_knowledge", "check_stock"}
FIELD = {"raise_ticket", "log_fault", "save_field_note", "create_purchase_request"}
ROLE_TOOLS = {
    "viewer": READ,
    "technician": READ | FIELD,
    "supervisor": READ | FIELD | {"update_record"},
}


@dataclass(frozen=True)
class User:
    id: str
    name: str
    role: str
    plant: str

    def can(self, tool: str) -> bool:
        return tool in ROLE_TOOLS.get(self.role, set())


USERS = {
    u.id: u
    for u in (
        User("ravi", "Ravi", "technician", "Plant B"),
        User("meena", "Meena", "supervisor", "Plant B"),
        User("guest", "Guest", "viewer", "Plant B"),
    )
}


def check_access_code(code: str) -> bool:
    """Fails closed: with no ACCESS_CODE configured, nobody gets in."""
    return bool(config.ACCESS_CODE) and hmac.compare_digest(
        (code or "").encode(), config.ACCESS_CODE.encode()
    )
