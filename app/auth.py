"""Demo users and role permissions."""
import hmac
from dataclasses import dataclass

from app import config

READ = {"search_knowledge", "check_stock", "list_tickets", "shift_summary"}
FIELD = {"raise_ticket", "log_fault", "save_field_note", "request_part", "resolve_ticket",
         "record_safety_steps"}
# decide_purchase is deliberately a screen action only: no voice tool can approve spending
ROLE_TOOLS = {
    "viewer": READ,
    "technician": READ | FIELD,
    "supervisor": READ | FIELD | {"update_record", "set_ticket_status", "decide_purchase"},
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


def approver_for(user: User) -> User:
    """The supervisor at the user's plant, else any supervisor."""
    supervisors = [u for u in USERS.values() if u.can("decide_purchase")]
    return next((u for u in supervisors if u.plant == user.plant), supervisors[0])


def check_access_code(code: str) -> bool:
    """Fails closed: with no ACCESS_CODE configured, nobody gets in."""
    return bool(config.ACCESS_CODE) and hmac.compare_digest(
        (code or "").encode(), config.ACCESS_CODE.encode()
    )
