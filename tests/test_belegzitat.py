"""The mechanical quote check (ADR-0004 point 3, widened by ADR-0038)."""

from __future__ import annotations

from scanner.classify import belegtext, belegzitat_im_text

TEXT = (
    "Marc Busscher ist neuer Chief Financial Officer (CFO) beim Familienunternehmen C&A . "
    "Er hat die Position nach eigenen Angaben Anfang November angetreten. "
    "„Wir gehen mit Menschen anders um“, sagt die Geschäftsführerin."
)


def test_verbatim_quote_passes() -> None:
    assert belegzitat_im_text("Er hat die Position nach eigenen Angaben", TEXT)


def test_paraphrase_still_fails() -> None:
    assert not belegzitat_im_text("Er trat die Position im November an", TEXT)


def test_empty_quote_fails() -> None:
    assert not belegzitat_im_text("  ", TEXT)


def test_space_before_punctuation_is_ignored() -> None:
    assert belegzitat_im_text("beim Familienunternehmen C&A.", TEXT)


def test_typographic_quotes_are_folded() -> None:
    assert belegzitat_im_text('"Wir gehen mit Menschen anders um", sagt', TEXT)


def test_omission_with_pieces_in_order_passes() -> None:
    zitat = "Marc Busscher ist neuer ... nach eigenen Angaben Anfang November"
    assert belegzitat_im_text(zitat, TEXT)
    assert belegzitat_im_text(zitat.replace("...", "…"), TEXT)
    assert belegzitat_im_text(zitat.replace("...", "[...]"), TEXT)


def test_omission_with_pieces_out_of_order_fails() -> None:
    zitat = "nach eigenen Angaben Anfang November ... Marc Busscher ist neuer"
    assert not belegzitat_im_text(zitat, TEXT)


def test_omission_with_too_short_piece_fails() -> None:
    # "Er hat" alone would match almost any article.
    assert not belegzitat_im_text("Er hat ... sagt die Geschäftsführerin", TEXT)


def test_headline_counts_as_source_text() -> None:
    fund = {"titel": "Marc Busscher (52) wird CFO von C&A", "roh_text": TEXT}
    assert belegzitat_im_text("Marc Busscher (52) wird CFO von C&A", belegtext(fund))
    assert not belegzitat_im_text("Marc Busscher (52) wird CFO von C&A", TEXT)


def test_missing_headline_is_harmless() -> None:
    fund = {"titel": None, "roh_text": TEXT}
    assert belegzitat_im_text("Er hat die Position nach eigenen Angaben", belegtext(fund))
