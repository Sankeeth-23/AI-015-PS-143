"""In-memory registry for establishments and their members."""

from dataclasses import dataclass, replace
from copy import deepcopy
from types import MappingProxyType
from typing import Iterable, Mapping

from src.models.establishment import Establishment
from src.models.member import Member


class RegistrationError(ValueError):
    """Raised when registration data conflicts with registry constraints."""


@dataclass(frozen=True)
class RegistrationResult:
    """Read-only view of the records accepted by one registration request."""

    establishments: tuple[Establishment, ...]
    members: tuple[Member, ...]


class RegistrationService:
    """Register model objects atomically in process memory."""

    def __init__(self) -> None:
        self._establishments: dict[str, Establishment] = {}
        self._members: dict[str, Member] = {}

    def register_establishment(
        self, establishment: Establishment
    ) -> Establishment:
        """Register one establishment without replacing an existing ID."""
        self._validate_establishment(establishment)
        if establishment.establishment_id in self._establishments:
            raise RegistrationError(
                f"establishment ID {establishment.establishment_id!r} "
                "is already registered"
            )
        stored = deepcopy(establishment)
        self._establishments[establishment.establishment_id] = stored
        return deepcopy(stored)

    def register_member(self, member: Member) -> Member:
        """Register one member whose establishment is already registered."""
        self._validate_member(member)
        if member.uan in self._members:
            raise RegistrationError(f"UAN {member.uan!r} is already registered")
        if member.establishment_id not in self._establishments:
            raise RegistrationError(
                f"member {member.uan!r} references unknown establishment "
                f"{member.establishment_id!r}"
            )
        stored = deepcopy(member)
        self._members[member.uan] = stored
        return deepcopy(stored)

    def register_batch(
        self,
        establishments: Iterable[Establishment] = (),
        members: Iterable[Member] = (),
    ) -> RegistrationResult:
        """Validate and stage all records before atomically updating the registry."""
        establishment_batch = tuple(establishments)
        member_batch = tuple(members)

        staged_establishments = dict(self._establishments)
        for establishment in establishment_batch:
            self._validate_establishment(establishment)
            establishment_id = establishment.establishment_id
            if establishment_id in staged_establishments:
                raise RegistrationError(
                    f"establishment ID {establishment_id!r} is already registered"
                )
            staged_establishments[establishment_id] = deepcopy(establishment)

        staged_members = dict(self._members)
        for member in member_batch:
            self._validate_member(member)
            if member.uan in staged_members:
                raise RegistrationError(
                    f"UAN {member.uan!r} is already registered"
                )
            if member.establishment_id not in staged_establishments:
                raise RegistrationError(
                    f"member {member.uan!r} references unknown establishment "
                    f"{member.establishment_id!r}"
                )
            staged_members[member.uan] = deepcopy(member)

        result = RegistrationResult(
            establishments=tuple(deepcopy(item) for item in establishment_batch),
            members=tuple(deepcopy(item) for item in member_batch),
        )
        self._establishments = staged_establishments
        self._members = staged_members
        return result

    def get_establishment(self, establishment_id: str) -> Establishment | None:
        """Return the establishment for an ID, or None when not registered."""
        establishment = self._establishments.get(establishment_id)
        return deepcopy(establishment) if establishment is not None else None

    def get_member(self, uan: str) -> Member | None:
        """Return the member for a UAN, or None when not registered."""
        member = self._members.get(uan)
        return deepcopy(member) if member is not None else None

    @property
    def establishments(self) -> Mapping[str, Establishment]:
        """Return a read-only mapping of registered establishments."""
        return MappingProxyType(deepcopy(self._establishments))

    @property
    def members(self) -> Mapping[str, Member]:
        """Return a read-only mapping of registered members."""
        return MappingProxyType(deepcopy(self._members))

    @staticmethod
    def _validate_establishment(establishment: Establishment) -> None:
        if not isinstance(establishment, Establishment):
            raise TypeError("establishment must be an Establishment")
        replace(establishment)

    @staticmethod
    def _validate_member(member: Member) -> None:
        if not isinstance(member, Member):
            raise TypeError("member must be a Member")
        replace(member)
