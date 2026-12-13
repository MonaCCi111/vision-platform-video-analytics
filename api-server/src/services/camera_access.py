"""Camera-specific policy. The existing reviewer role is the MVP viewer."""
from enum import Enum

class CameraAction(str, Enum):
    VIEW = "view"
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    TRAIN = "train"

class CameraAccessPolicy:
    @staticmethod
    def allows(role, action: CameraAction) -> bool:
        value = getattr(role, "value", role)
        if not isinstance(action, CameraAction):
            return False
        return value == "admin" or (value == "reviewer" and action is CameraAction.VIEW)
