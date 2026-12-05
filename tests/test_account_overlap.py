"""Регрессия: частичная находка CARD не должна вытеснять полный ACCOUNT."""

import pytest

from pii_shield import MaskConfig, detectors as det, find_spans


def _digits(count, separator=" "):
    # Арифметическая фикстура: нули, а не выданный номер счёта или карты.
    raw = "0" * count
    return separator.join(raw[i:i + 4] for i in range(0, count, 4))


def _signature(spans):
    return [(s.start, s.end, s.label, s.value) for s in spans]


def _find(text, labels):
    return find_spans(text, MaskConfig(labels=set(labels)))


@pytest.mark.parametrize("separator", [" ", "-", ""])
def test_full_account_wins(separator):
    account = _digits(20, separator)
    text = "Счёт: " + account + "."
    start = text.index(account)
    assert _signature(_find(text, {"ACCOUNT", "CARD"})) == [
        (start, start + len(account), "ACCOUNT", account)
    ]


@pytest.mark.parametrize("length", [13, 16, 19])
@pytest.mark.parametrize("separator", [" ", "-", ""])
def test_standalone_card_keeps_detection(length, separator):
    card = _digits(length, separator)
    assert _signature(_find(card, {"ACCOUNT", "CARD"})) == [
        (0, len(card), "CARD", card)
    ]


def test_card_only_configuration_unchanged():
    text = _digits(20)
    cards = list(det.d_card(text))
    assert cards and cards[0].end < len(text)
    assert _signature(_find(text, {"CARD"})) == _signature(cards)


def test_valid_card_followed_by_separate_digit():
    card = _digits(19)
    text = card + " 7"
    assert _signature(_find(text, {"ACCOUNT", "CARD"})) == [
        (0, len(card), "CARD", card)
    ]


def test_other_high_priority_overlap_is_not_removed():
    text = _digits(20)
    card = next(det.d_card(text))
    # Distinct suffix: the same zero group occurs earlier, so use a separate
    # literal in the test to ensure CUSTOM wins only on the final group.
    text = text[:card.end + 1] + "0001"
    cfg = MaskConfig(labels={"ACCOUNT", "CARD", "CUSTOM"}, custom_terms=["0001"])
    spans = find_spans(text, cfg)
    assert _signature(spans) == [
        (card.start, card.end, "CARD", card.value),
        (card.end + 1, len(text), "CUSTOM", "0001"),
    ]


def test_card_extending_beyond_account_is_not_removed():
    # The low-level generic overlap resolver remains unchanged.
    account = det.Span(5, 29, "ACCOUNT", "0" * 24, 90)
    card = det.Span(0, 19, "CARD", "0" * 19, 93)
    assert det.resolve_overlaps([account, card]) == [card]


def test_multiple_accounts():
    account = _digits(20)
    text = account + "; " + account
    assert _signature(_find(text, {"ACCOUNT", "CARD"})) == [
        (0, len(account), "ACCOUNT", account),
        (len(account) + 2, len(text), "ACCOUNT", account),
    ]


@pytest.mark.parametrize("style", ["hash", "bracket", "angle"])
@pytest.mark.parametrize("separator", [" ", "-", ""])
def test_mask_and_restore_complete_account(style, separator):
    from pii_shield.masker import MaskConfig, mask_text, unmask_text, verify
    from pii_shield.tags import make_tag

    account = _digits(20, separator)
    source = "Счёт: " + account + "."
    result = mask_text(source, cfg=MaskConfig(style=style))
    assert result.text == "Счёт: " + make_tag("ACCOUNT", 1, style) + "."
    assert _signature(result.spans) == [(6, 6 + len(account), "ACCOUNT", account)]
    assert not verify(result.text)
    assert unmask_text(result.text, result.vault, "sequential") == (source, [])
    assert unmask_text(result.text, result.vault, "canonical") == (source, [])


def test_mask_units_with_context_and_repeated_account():
    from pii_shield.masker import mask_units, unmask_text, verify

    account = _digits(20)
    source = [account, account]
    masked, vault, spans = mask_units(source, contexts=["Счёт", "Счёт"])
    assert masked == ["#ACCOUNT_1#", "#ACCOUNT_1#"]
    assert _signature(spans) == [(0, len(account), "ACCOUNT", account)] * 2
    assert all(not verify(unit) for unit in masked)
    state = {}
    assert [unmask_text(unit, vault, "sequential", state) for unit in masked] == [
        (account, []), (account, [])
    ]


def test_mask_preserves_card_only_selection():
    from pii_shield.masker import MaskConfig, mask_text, unmask_text

    card = _digits(19)
    text = card + " 7"
    result = mask_text(text, cfg=MaskConfig(labels={"CARD"}))
    assert result.text == "#CARD_1# 7"
    assert unmask_text(result.text, result.vault, "sequential") == (text, [])


def test_mask_does_not_override_account_allowlist():
    from pii_shield.masker import MaskConfig, mask_text

    account = _digits(20)
    cfg = MaskConfig(labels={"CARD", "ACCOUNT"}, allowlist=[account])
    result = mask_text(account, cfg=cfg)
    assert all(s.label != "ACCOUNT" for s in result.spans)


@pytest.mark.parametrize("separator", [" ", "-"])
@pytest.mark.parametrize("extra", ["left", "right"])
def test_longer_number_does_not_change_partial_account_classification(separator, extra):
    account = _digits(20, separator)
    text = "0000" + separator + account if extra == "left" else account + separator + "0000"
    labels = {"CARD", "ACCOUNT"}
    original_spans = det.resolve_overlaps([
        s for _, detector in det.all_detectors() for s in detector(text)
        if s.label in labels
    ])
    # For these fixtures the second pass does not add a finding. Do not
    # promote a partial ACCOUNT from a longer unseparated numeric chain.
    assert _signature(_find(text, labels)) == _signature(original_spans)


@pytest.mark.parametrize("separator", ["\t", "  "])
def test_second_pass_neighbouring_number_is_not_lost(separator):
    from pii_shield.masker import mask_text, unmask_text

    account = _digits(20)
    neighbour = _digits(9, "-")
    text = account + separator + neighbour
    cfg = MaskConfig(labels={"ACCOUNT", "CARD", "PHONE"})
    result = mask_text(text, cfg=cfg)
    # Original second pass found PHONE across the tail of the first match.
    # It extends beyond ACCOUNT; replacing CARD alone would lose coverage.
    assert _signature(result.spans) == [
        (0, 19, "CARD", text[:19]),
        (20, len(text), "PHONE", text[20:]),
    ]
    assert unmask_text(result.text, result.vault, "sequential") == (text, [])


def test_ambiguous_adjacent_values_do_not_remove_coverage():
    text = _digits(20) + " " + _digits(8)
    cfg = MaskConfig(labels={"ACCOUNT", "CARD", "PHONE"})
    spans = find_spans(text, cfg)
    assert _signature(spans) == [
        (0, 19, "CARD", text[:19]),
        (20, len(text), "PHONE", text[20:]),
    ]


def test_residual_warning_can_detect_separate_unmasked_number():
    from pii_shield.masker import mask_text, verify
    text = _digits(20) + "\t" + _digits(24, "  ")
    result = mask_text(text)
    assert result.spans[0].label == "ACCOUNT"
    # More complete initial masking may expose an already-unmasked residual
    # to the next verification. Do not suppress the warning.
    assert verify(result.text)
