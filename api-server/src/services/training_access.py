"""User access to saved training data; live analysis has a separate policy."""
from enum import Enum
from fastapi import HTTPException
from ..dependencies import is_api_token_authenticated


class TrainingAction(str, Enum):
    VIEW = "view"
    COLLECT = "collect"
    DOWNLOAD = "download"
    EXPORT = "export"
    RENAME = "rename"
    DELETE = "delete"


class TrainingAccessPolicy:
    @staticmethod
    def allows(user, action: TrainingAction) -> bool:
        role = getattr(user, "global_role", None)
        return (isinstance(action, TrainingAction)
                and getattr(role, "value", role) == "admin"
                and not is_api_token_authenticated(user))

    @classmethod
    def require(cls, user, action: TrainingAction):
        if not cls.allows(user, action):
            raise HTTPException(403, detail={"error_description": "Training requires an administrator user session"})
        return user
