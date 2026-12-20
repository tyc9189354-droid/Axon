"""Desktop-only SSH onboarding, independent of model-facing tools."""
from .setup import SSHSetup, SSHSetupError

__all__ = ["SSHSetup", "SSHSetupError"]
