"""File: app/core/identity.py

Who is calling (R-18, D-13). Stub: the ``X-User-Id`` header is looked up in ``approvers.csv`` (the
reporting export). No password, no token: anyone can send any id, which is acceptable only for the demo.

Production keeps the same ``Identity`` contract and the same ``IdentityProvider.resolve`` call, but the
id comes from a verified SSO token (OIDC/SAML claim) and the role from Ridgeline's access list / groups.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.core.logging import traced
from app.db.reporting import ReportingRepository


@dataclass(frozen=True)
class Identity:
    """The caller, as every permission check sees it."""

    user_id: str
    name: str
    role: str
    region: str

    @property
    @traced("Tells whether the caller is a quote specialist")
    def is_specialist(self) -> bool:
        """True for role quote_specialist."""
        return self.role == "quote_specialist"


class IdentityProvider(Protocol):
    """Anything that can turn a credential into an Identity (header stub today, SSO in production)."""

    @traced("Contract: resolves a credential to an Identity")
    def resolve(self, credential: str) -> Identity | None:
        """Return the Identity for ``credential`` or None when unknown."""
        ...


class ReportingIdentityProvider:
    """Stub provider: the credential is a user id from approvers.csv."""

    @traced("Builds the header-based identity provider over the reporting export")
    def __init__(self, repo: ReportingRepository) -> None:
        """Keep the read-only repository."""
        self.repo = repo

    @traced("Resolves an X-User-Id against approvers.csv")
    def resolve(self, credential: str) -> Identity | None:
        """Return the Identity or None for an unknown id."""
        approver = self.repo.get_approver(credential.strip().upper())
        if approver is None:
            return None
        return Identity(user_id=approver.approver_id, name=approver.name, role=approver.role, region=approver.region)
