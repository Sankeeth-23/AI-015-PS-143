"""Reusable, all-or-nothing CSV parsing and validation utilities."""

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Generic, TypeVar


T = TypeVar("T")
Parser = Callable[[dict[str, str]], T]


@dataclass(frozen=True)
class CsvValidationIssue:
    """One CSV input error tied to a file, row, and field."""

    filename: str
    row_number: int
    field_name: str
    message: str

    def __str__(self) -> str:
        return (
            f"{self.filename}: row {self.row_number}, "
            f"field {self.field_name}: {self.message}"
        )


class CsvInputError(ValueError):
    """Raised when one or more CSV records cannot be safely parsed."""

    def __init__(self, issues: tuple[CsvValidationIssue, ...]) -> None:
        if not issues:
            raise ValueError("CsvInputError requires at least one issue")
        self.issues = issues
        super().__init__("\n".join(str(issue) for issue in issues))


@dataclass(frozen=True)
class CsvSchema(Generic[T]):
    """Required headers and a typed parser for one CSV input file."""

    required_headers: tuple[str, ...]
    parser: Parser[T]
    optional_headers: tuple[str, ...] = ()
    allow_extra_headers: bool = False


def parse_text(value: str) -> str:
    """Return a trimmed, nonblank text value."""
    parsed = value.strip()
    if not parsed:
        raise ValueError("required value is missing")
    return parsed


def read_csv(path: str | Path, schema: CsvSchema[T]) -> list[T]:
    """Read a CSV file completely or raise without returning partial records."""
    csv_path = Path(path)
    filename = csv_path.name or str(csv_path)
    issues: list[CsvValidationIssue] = []
    records: list[T] = []

    try:
        file = csv_path.open("r", encoding="utf-8-sig", newline="")
    except OSError as error:
        raise CsvInputError(
            (
                CsvValidationIssue(
                    filename, 0, "__file__", f"cannot read file: {error}"
                ),
            )
        ) from error

    with file:
        reader = csv.reader(file, strict=True)
        try:
            headers = next(reader, None)
            if headers is None:
                raise CsvInputError(
                    (
                        CsvValidationIssue(
                            filename, 1, "__header__", "file is empty"
                        ),
                    )
                )
            header_row = reader.line_num
            normalized_headers = [header.strip() for header in headers]
            if not normalized_headers or any(not name for name in normalized_headers):
                issues.append(
                    CsvValidationIssue(
                        filename,
                        header_row,
                        "__header__",
                        "header names cannot be blank",
                    )
                )

            seen_headers: set[str] = set()
            for name in normalized_headers:
                if name in seen_headers and name:
                    issues.append(
                        CsvValidationIssue(
                            filename,
                            header_row,
                            name,
                            "duplicate column header",
                        )
                    )
                seen_headers.add(name)

            for required_header in schema.required_headers:
                if required_header not in normalized_headers:
                    issues.append(
                        CsvValidationIssue(
                            filename,
                            header_row,
                            required_header,
                            "required column header is missing",
                        )
                    )
            known_headers = set(schema.required_headers + schema.optional_headers)
            if not schema.allow_extra_headers:
                for name in normalized_headers:
                    if name and name not in known_headers:
                        issues.append(
                            CsvValidationIssue(
                                filename,
                                header_row,
                                name,
                                "unexpected column header",
                            )
                        )
            if issues:
                raise CsvInputError(tuple(issues))

            for row in reader:
                row_number = reader.line_num
                if not row:
                    continue
                if len(row) != len(normalized_headers):
                    if len(row) < len(normalized_headers):
                        missing_headers = normalized_headers[len(row):]
                        missing_required = [
                            name
                            for name in missing_headers
                            if name in schema.required_headers
                        ]
                        issues.extend(
                            CsvValidationIssue(
                                filename,
                                row_number,
                                name,
                                "required value is missing",
                            )
                            for name in missing_required
                        )
                    issues.append(
                        CsvValidationIssue(
                            filename,
                            row_number,
                            "__row__",
                            f"expected {len(normalized_headers)} values, "
                            f"found {len(row)}",
                        )
                    )
                    continue

                raw_record = dict(zip(normalized_headers, row))
                try:
                    records.append(schema.parser(raw_record))
                except CsvInputError as error:
                    issues.extend(
                        CsvValidationIssue(
                            filename,
                            row_number,
                            issue.field_name,
                            issue.message,
                        )
                        for issue in error.issues
                    )
                except (TypeError, ValueError) as error:
                    field_name = _field_from_error(
                        str(error), schema.required_headers
                    )
                    issues.append(
                        CsvValidationIssue(
                            filename, row_number, field_name, str(error)
                        )
                    )
        except csv.Error as error:
            issues.append(
                CsvValidationIssue(
                    filename,
                    reader.line_num or 1,
                    "__row__",
                    f"malformed CSV: {error}",
                )
            )

    if issues:
        raise CsvInputError(tuple(issues))
    return records


def _field_from_error(message: str, field_names: tuple[str, ...]) -> str:
    lowered_message = message.lower()
    for field_name in field_names:
        if field_name.lower() in lowered_message:
            return field_name
    return "__record__"
