"""A chat scope: the boundary that keeps one conversation world separate.

A scope binds the three things that must never cross between products:
storage, keys, and permissions. The shared library works with scopes but never
defines product-specific ones.
"""

from __future__ import annotations

from dataclasses import dataclass


class ScopeBindingError(ValueError):
    """Raised when an operation would cross scope boundaries."""


def _clean_namespace(value: str, *, field: str) -> str:
    name = str(value or "").strip()
    if not name:
        raise ValueError(f"scope {field} must not be empty")
    return name


@dataclass(frozen=True)
class Scope:
    """Identity of one isolated chat context.

    ``storage_namespace`` and ``key_namespace`` are opaque identifiers owned by
    the caller (a database name, a directory, a keyring id...). The library
    only requires that they are present and never mixed across scopes.
    """

    name: str
    storage_namespace: str
    key_namespace: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", _clean_namespace(self.name, field="name"))
        object.__setattr__(
            self,
            "storage_namespace",
            _clean_namespace(self.storage_namespace, field="storage_namespace"),
        )
        object.__setattr__(
            self,
            "key_namespace",
            _clean_namespace(self.key_namespace, field="key_namespace"),
        )

    @property
    def scope_id(self) -> str:
        """Stable identifier for logs/audits (never a secret)."""
        return self.name


def assert_same_scope(expected: Scope, actual: Scope, *, operation: str) -> None:
    """Refuse to run an operation against a different scope."""
    if not isinstance(expected, Scope) or not isinstance(actual, Scope):
        raise ScopeBindingError(f"{operation}: scope is required")
    if expected != actual:
        raise ScopeBindingError(
            f"{operation}: scope {actual.scope_id!r} does not match bound scope {expected.scope_id!r}"
        )


def assert_separate_scopes(first: Scope, second: Scope) -> None:
    """Prove two scopes do not share storage or keys.

    Products call this at wiring time (and tests assert it) so two product
    scopes can never point at the same store or key namespace.
    """
    if not isinstance(first, Scope) or not isinstance(second, Scope):
        raise ScopeBindingError("both scopes are required")
    if first.name == second.name:
        raise ScopeBindingError("scopes must have different names")
    if first.storage_namespace == second.storage_namespace:
        raise ScopeBindingError(
            f"scopes {first.name!r} and {second.name!r} share a storage namespace"
        )
    if first.key_namespace == second.key_namespace:
        raise ScopeBindingError(
            f"scopes {first.name!r} and {second.name!r} share a key namespace"
        )
