from datetime import date

import pytest

from src.models.establishment import Establishment
from src.models.member import Member
from src.services import registration_service as registration_service_module
from src.services.registration_service import (
    RegistrationError,
    RegistrationService,
)

INVALID_MODEL_FIELDS = [
    (Member, "uan", ""),
    (Member, "uan", None),
    (Member, "name", ""),
    (Member, "name", None),
    (Member, "date_of_birth", "not-a-date"),
    (Member, "joining_date", "not-a-date"),
    (Member, "eps_membership_status", 1),
    (Member, "higher_pension_option", 1),
    (Member, "member_actual_wage_option", 1),
    (Member, "employer_actual_wage_option", 1),
    (Member, "establishment_id", ""),
    (Member, "establishment_id", None),
    (Establishment, "establishment_id", ""),
    (Establishment, "establishment_id", None),
    (Establishment, "establishment_name", ""),
    (Establishment, "establishment_name", None),
    (Establishment, "employee_count", -1),
    (Establishment, "employee_count", True),
    (Establishment, "notified_sick_unit_status", 1),
]


def make_establishment(
    establishment_id: str = "EST-1",
) -> Establishment:
    return Establishment(
        establishment_id=establishment_id,
        establishment_name=f"Establishment {establishment_id}",
        employee_count=25,
        notified_sick_unit_status=False,
    )


def make_member(
    uan: str = "UAN-1",
    establishment_id: str = "EST-1",
) -> Member:
    return Member(
        uan=uan,
        name=f"Member {uan}",
        date_of_birth=date(1990, 1, 1),
        joining_date=date(2020, 1, 1),
        eps_membership_status=True,
        higher_pension_option=False,
        member_actual_wage_option=False,
        employer_actual_wage_option=False,
        establishment_id=establishment_id,
    )


def make_invalid_model(
    model_type: type[Member] | type[Establishment],
    field_name: str,
    invalid_value: object,
) -> Member | Establishment:
    record = (
        make_member(uan="UAN-INVALID")
        if model_type is Member
        else make_establishment("EST-INVALID")
    )
    setattr(record, field_name, invalid_value)
    return record


def test_register_establishment_and_member_successfully() -> None:
    service = RegistrationService()
    establishment = make_establishment()
    member = make_member()

    assert service.register_establishment(establishment) == establishment
    assert service.register_member(member) == member
    assert tuple(service.establishments) == ("EST-1",)
    assert tuple(service.members) == ("UAN-1",)


def test_multiple_members_can_reference_one_establishment() -> None:
    service = RegistrationService()

    service.register_batch(
        [make_establishment()],
        [make_member("UAN-1"), make_member("UAN-2")],
    )

    assert set(service.members) == {"UAN-1", "UAN-2"}
    assert all(
        member.establishment_id == "EST-1" for member in service.members.values()
    )


def test_batch_validates_member_reference_against_staged_establishments() -> None:
    service = RegistrationService()

    service.register_batch(
        [make_establishment("EST-NEW")],
        [make_member("UAN-NEW", "EST-NEW")],
    )

    assert service.get_member("UAN-NEW") == make_member("UAN-NEW", "EST-NEW")


def test_unknown_establishment_reference_is_rejected() -> None:
    service = RegistrationService()

    with pytest.raises(RegistrationError, match="unknown establishment"):
        service.register_member(make_member(establishment_id="MISSING"))

    assert not service.members


def test_duplicate_uan_is_rejected_without_overwriting() -> None:
    service = RegistrationService()
    service.register_establishment(make_establishment())
    original = make_member()
    service.register_member(original)

    with pytest.raises(RegistrationError, match="UAN 'UAN-1'"):
        service.register_member(make_member(uan="UAN-1"))

    assert service.get_member("UAN-1") == original


def test_duplicate_establishment_id_is_rejected_without_overwriting() -> None:
    service = RegistrationService()
    original = make_establishment()
    service.register_establishment(original)

    with pytest.raises(RegistrationError, match="establishment ID 'EST-1'"):
        service.register_establishment(
            Establishment("EST-1", "Replacement", 10, True)
        )

    assert service.get_establishment("EST-1") == original


def test_batch_duplicate_ids_are_rejected_atomically() -> None:
    service = RegistrationService()
    original_establishment = make_establishment("EST-OLD")
    original_member = make_member("UAN-OLD", "EST-OLD")
    service.register_batch([original_establishment], [original_member])
    before_establishments = dict(service.establishments)
    before_members = dict(service.members)

    with pytest.raises(RegistrationError, match="establishment ID"):
        service.register_batch(
            [
                make_establishment("EST-NEW"),
                make_establishment("EST-NEW"),
            ],
            [make_member("UAN-NEW", "EST-NEW")],
        )

    assert dict(service.establishments) == before_establishments
    assert dict(service.members) == before_members


def test_failed_member_validation_rolls_back_whole_batch() -> None:
    service = RegistrationService()
    old_establishment = make_establishment("EST-OLD")
    old_member = make_member("UAN-OLD", "EST-OLD")
    service.register_batch([old_establishment], [old_member])
    before_establishments = dict(service.establishments)
    before_members = dict(service.members)

    with pytest.raises(RegistrationError, match="unknown establishment"):
        service.register_batch(
            [make_establishment("EST-NEW")],
            [
                make_member("UAN-NEW", "EST-NEW"),
                make_member("UAN-BAD", "UNKNOWN"),
            ],
        )

    assert dict(service.establishments) == before_establishments
    assert dict(service.members) == before_members


def test_invalid_record_type_rolls_back_whole_batch() -> None:
    service = RegistrationService()
    existing = make_establishment("EST-OLD")
    service.register_establishment(existing)
    before_establishments = dict(service.establishments)

    with pytest.raises(TypeError, match="Establishment"):
        service.register_batch(
            [make_establishment("EST-NEW"), object()],  # type: ignore[list-item]
            [],
        )

    assert dict(service.establishments) == before_establishments
    assert dict(service.members) == {}


def test_failed_duplicate_member_batch_preserves_existing_registry() -> None:
    service = RegistrationService()
    service.register_establishment(make_establishment())
    service.register_member(make_member())
    before_establishments = dict(service.establishments)
    before_members = dict(service.members)

    with pytest.raises(RegistrationError, match="UAN 'UAN-2'"):
        service.register_batch(
            [make_establishment("EST-2")],
            [
                make_member("UAN-2", "EST-2"),
                make_member("UAN-2", "EST-2"),
            ],
        )

    assert dict(service.establishments) == before_establishments
    assert dict(service.members) == before_members


def test_lookup_returns_existing_records_and_none_for_missing() -> None:
    service = RegistrationService()
    service.register_batch([make_establishment()], [make_member()])

    assert service.get_establishment("EST-1") == make_establishment()
    assert service.get_member("UAN-1") == make_member()
    assert service.get_establishment("MISSING") is None
    assert service.get_member("MISSING") is None


def test_returned_collections_cannot_mutate_internal_registry() -> None:
    service = RegistrationService()
    service.register_batch([make_establishment()], [make_member()])

    with pytest.raises(TypeError):
        service.establishments["EST-2"] = make_establishment("EST-2")  # type: ignore[index]
    with pytest.raises(TypeError):
        service.members["UAN-2"] = make_member("UAN-2")  # type: ignore[index]

    members = service.members
    members["UAN-1"].name = "Changed copy"
    establishments = service.establishments
    establishments["EST-1"].establishment_name = "Changed copy"
    assert service.get_member("UAN-1") == make_member()
    assert service.get_establishment("EST-1") == make_establishment()


def test_registration_copies_input_objects_and_lookup_results() -> None:
    service = RegistrationService()
    establishment = make_establishment()
    member = make_member()
    service.register_batch([establishment], [member])

    member.name = "Changed after registration"
    establishment.establishment_name = "Changed after registration"
    service.get_member("UAN-1").name = "Changed lookup copy"  # type: ignore[union-attr]
    service.get_establishment("EST-1").establishment_name = "Changed lookup copy"  # type: ignore[union-attr]

    assert service.get_member("UAN-1") == make_member()
    assert service.get_establishment("EST-1") == make_establishment()


def test_repeated_registration_of_same_objects_is_rejected() -> None:
    service = RegistrationService()
    establishment = make_establishment()
    member = make_member()
    service.register_batch([establishment], [member])

    with pytest.raises(RegistrationError, match="establishment ID"):
        service.register_batch([establishment], [])
    with pytest.raises(RegistrationError, match="UAN"):
        service.register_batch([], [member])


@pytest.mark.parametrize(
    ("model_type", "field_name", "invalid_value"),
    INVALID_MODEL_FIELDS,
)
def test_individual_registration_revalidates_mutated_model_fields(
    model_type: type[Member] | type[Establishment],
    field_name: str,
    invalid_value: object,
) -> None:
    service = RegistrationService()
    service.register_batch([make_establishment()], [make_member()])
    before_establishments = dict(service.establishments)
    before_members = dict(service.members)
    record = make_invalid_model(model_type, field_name, invalid_value)

    with pytest.raises((TypeError, ValueError)):
        if isinstance(record, Establishment):
            service.register_establishment(record)
        else:
            service.register_member(record)

    assert dict(service.establishments) == before_establishments
    assert dict(service.members) == before_members


@pytest.mark.parametrize(
    ("model_type", "field_name", "invalid_value"),
    INVALID_MODEL_FIELDS,
)
def test_batch_registration_revalidates_mutated_model_fields_atomically(
    model_type: type[Member] | type[Establishment],
    field_name: str,
    invalid_value: object,
) -> None:
    service = RegistrationService()
    service.register_batch([make_establishment()], [make_member()])
    before_establishments = dict(service.establishments)
    before_members = dict(service.members)
    record = make_invalid_model(model_type, field_name, invalid_value)

    with pytest.raises((TypeError, ValueError)):
        if isinstance(record, Establishment):
            service.register_batch([record], [])
        else:
            service.register_batch([], [record])

    assert dict(service.establishments) == before_establishments
    assert dict(service.members) == before_members


def test_batch_result_copy_failure_preserves_existing_registry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = RegistrationService()
    service.register_batch([make_establishment()], [make_member()])
    before_establishments = dict(service.establishments)
    before_members = dict(service.members)
    original_deepcopy = registration_service_module.deepcopy
    deepcopy_calls = 0

    def fail_result_copy(value: object) -> object:
        nonlocal deepcopy_calls
        deepcopy_calls += 1
        if deepcopy_calls == 3:
            raise RuntimeError("forced result-copy failure")
        return original_deepcopy(value)

    monkeypatch.setattr(registration_service_module, "deepcopy", fail_result_copy)

    with pytest.raises(RuntimeError, match="forced result-copy failure"):
        service.register_batch(
            [make_establishment("EST-NEW")],
            [make_member("UAN-NEW", "EST-NEW")],
        )

    assert dict(service.establishments) == before_establishments
    assert dict(service.members) == before_members
