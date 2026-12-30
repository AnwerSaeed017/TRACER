"""Identity value objects: external identifiers, aliases, merge records."""

import unicodedata
from datetime import datetime, timedelta

import pytest

from tests.support import T0
from tracer.modules.knowledge.domain.identity import (
    Alias,
    ExternalIdentifier,
    GraphNodeId,
    IdentifierTakenError,
    MergeRecord,
    normalize_alias,
)
from tracer.shared.errors import InvalidValueError
from tracer.shared.identifiers import UserId


class TestExternalIdentifier:
    def test_is_a_key_within_a_source_system(self) -> None:
        identifier = ExternalIdentifier("sap", " SUP-001 ")
        assert identifier.external_key == "SUP-001"  # trimmed, case kept: keys are opaque
        assert str(identifier) == "sap:SUP-001"
        assert identifier != ExternalIdentifier("procurement-portal", "SUP-001")

    @pytest.mark.parametrize("system", ["SAP", "s", "-sap", "sap system", "", "a" * 61])
    def test_source_system_names_are_short_lowercase_slugs(self, system: str) -> None:
        with pytest.raises(InvalidValueError, match="source system"):
            ExternalIdentifier(system, "SUP-001")

    @pytest.mark.parametrize("key", ["", "   ", "k" * 129])
    def test_the_key_is_non_empty_and_bounded(self, key: str) -> None:
        with pytest.raises(InvalidValueError):
            ExternalIdentifier("sap", key)

    def test_the_conflict_error_lists_the_identifiers_for_a_person(self) -> None:
        error = IdentifierTakenError(
            "SUPPLIER", [ExternalIdentifier("sap", "B"), ExternalIdentifier("sap", "A")]
        )
        assert str(error) == "SUPPLIER identifier already assigned to another node (sap:A, sap:B)"


class TestAlias:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("ACME Ltd.", "acme ltd"),
            ("  acme   LTD ", "acme ltd"),
            ("Acme-Components_GmbH", "acme components gmbh"),
            ("\N{FULLWIDTH LATIN CAPITAL LETTER A}CME", "acme"),  # full-width letter (NFKC)
            ("Straße", "strasse"),  # case folding, not just lower()
        ],
    )
    def test_normalisation_makes_spelling_variants_compare_equal(
        self, text: str, expected: str
    ) -> None:
        assert normalize_alias(text) == expected
        assert Alias(text).normalized == expected

    def test_aliases_keep_their_original_text_and_differ_by_it(self) -> None:
        assert Alias(" ACME Ltd. ").text == "ACME Ltd."
        assert Alias("ACME Ltd.") != Alias("acme ltd")  # two names, one comparison form

    @pytest.mark.parametrize("text", ["", "   ", "...", "a" * 301])
    def test_an_alias_needs_a_letter_or_digit_and_a_bounded_length(self, text: str) -> None:
        with pytest.raises(InvalidValueError):
            Alias(text)


class TestMergeRecord:
    def record(self, **changes: object) -> MergeRecord:
        values: dict[str, object] = {
            "sequence": 1,
            "survivor_id": GraphNodeId.new(),
            "merged_by": UserId.new(),
            "reason": "same VAT number",
            "evidence_ids": frozenset(),
            "merged_at": T0,
        } | changes
        return MergeRecord(**values)  # type: ignore[arg-type]

    def test_an_open_merge_is_not_reversed(self) -> None:
        assert not self.record().reversed

    def test_a_reversal_records_who_why_and_when(self) -> None:
        reversed_record = self.record(
            reversed_by=UserId.new(),
            reversal_reason="different legal entities",
            reversed_at=T0 + timedelta(hours=1),
        )
        assert reversed_record.reversed

    def test_a_partial_reversal_is_refused(self) -> None:
        with pytest.raises(InvalidValueError, match="who, why and when"):
            self.record(reversed_by=UserId.new())

    def test_sequence_reason_and_timestamps_are_checked(self) -> None:
        with pytest.raises(InvalidValueError):
            self.record(sequence=0)
        with pytest.raises(InvalidValueError):
            self.record(reason=" ")
        with pytest.raises(InvalidValueError):
            self.record(merged_at=datetime(2026, 11, 5, 9, 0))  # noqa: DTZ001  # naive on purpose


class TestAliasBounds:
    """Normalising can lengthen text; the stored comparison form is bounded on its own."""

    @pytest.mark.parametrize(
        ("character", "expands_to"),
        [
            ("\N{LATIN SMALL LETTER SHARP S}", 2),
            ("\N{LATIN SMALL LIGATURE FFI}", 3),
            ("\N{SQUARE APAATO}", 4),
            ("\N{ARABIC LIGATURE SALLALLAHOU ALAYHE WASALLAM}", 18),
        ],
    )
    def test_expansion_past_the_bound_is_a_validation_error(
        self, character: str, expands_to: int
    ) -> None:
        assert len(normalize_alias(character)) == expands_to
        with pytest.raises(InvalidValueError, match="too long once normalised"):
            Alias(character * 300)  # raw length is allowed; its comparison form is not

    def test_exact_boundaries(self) -> None:
        assert len(Alias("a" * 300).normalized) == 300
        sharp_s = "\N{LATIN SMALL LETTER SHARP S}"
        assert len(Alias(sharp_s * 150).normalized) == 300  # 150 characters -> exactly 300
        with pytest.raises(InvalidValueError, match="too long once normalised"):
            Alias(sharp_s * 151)
        with pytest.raises(InvalidValueError):
            Alias("a" * 301)  # raw bound still applies

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("M\N{LATIN SMALL LETTER U WITH DIAERESIS}ller GmbH", "müller gmbh"),
            ("Soci\N{LATIN SMALL LETTER E WITH ACUTE}té Générale", "société générale"),
            ("株式会社トヨタ", "株式会社トヨタ"),
            ("Acme\N{NO-BREAK SPACE}Components", "acme components"),
        ],
    )
    def test_ordinary_unicode_names(self, text: str, expected: str) -> None:
        assert Alias(text).normalized == expected


class TestNormalizationContract:
    """Stored aliases are looked up by this exact function. If one of these fails, existing rows
    no longer match what new lookups compute: write a re-normalisation migration first."""

    def test_unicode_data_version_is_pinned(self) -> None:
        assert unicodedata.unidata_version == "15.0.0"

    @pytest.mark.parametrize(
        ("text", "stored_form"),
        [
            ("ACME Ltd.", "acme ltd"),
            ("Acme-Components_GmbH & Co. KG", "acme components gmbh co kg"),
            ("\N{FULLWIDTH LATIN CAPITAL LETTER A}cme", "acme"),
            ("Stra\N{LATIN SMALL LETTER SHARP S}e 12", "strasse 12"),
            ("\N{LATIN CAPITAL LETTER I WITH DOT ABOVE}stanbul", "i̇stanbul"),
        ],
    )
    def test_golden_outputs(self, text: str, stored_form: str) -> None:
        assert normalize_alias(text) == stored_form
