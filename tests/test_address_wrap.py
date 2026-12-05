# -*- coding: utf-8 -*-
"""Синтетическая регрессия переноса строки внутри названия улицы."""
import csv
import json

import pytest

from pii_shield import detectors as det
from pii_shield.documents import open_document
from pii_shield.masker import MaskConfig, mask_text, mask_units, unmask_text, verify
from pii_shield.tags import make_tag
from pii_shield.vault import Vault


# Нулевой индекс, вымышленный населённый пункт и искусственное название.
# Никаких адресов из документов или внешних источников.
PREFIX = "000000, г. Выдумкоград, ул. Синтетическая"
TAIL = "Тестовая, д. 987, офис 654"
ADDRESS = PREFIX + "\n" + TAIL


def _spans(result):
    return [(s.start, s.end, s.label, s.value) for s in result.spans]


def _assert_full(source, address, style="hash"):
    start = source.index(address)
    result = mask_text(source, cfg=MaskConfig(style=style))
    tag = make_tag("ADDRESS", 1, style)
    assert _spans(result) == [(start, start + len(address), "ADDRESS", address)]
    assert result.text == source[:start] + tag + source[start + len(address):]
    assert not verify(result.text)
    assert unmask_text(result.text, result.vault, "sequential") == (source, [])
    assert unmask_text(tag, result.vault, "canonical") == (address, [])


@pytest.mark.parametrize("line_break", ["\n", "\r\n", "  \n  "])
@pytest.mark.parametrize("style", ["hash", "bracket", "angle"])
@pytest.mark.parametrize("marker", ["ул.", "улица"])
def test_full_address(line_break, style, marker):
    address = PREFIX.replace("ул.", marker) + line_break + TAIL
    _assert_full("Адрес: " + address + "; Назначение: обработка материалов", address, style)


@pytest.mark.parametrize("suffix", ["; Сумма: 100 рублей", "\nСумма: 100 рублей",
                                    "\tофис 8", "\n\nофис 8", "\nофис 8"])
def test_neighbour_field_kept(suffix):
    _assert_full(ADDRESS + suffix, ADDRESS)


@pytest.mark.parametrize("name", ["Синтетическая Проверочная", "Синтетическая Модельная Условная"])
def test_long_name(name):
    address = PREFIX + " " + name + "\n" + TAIL
    _assert_full(address, address)


@pytest.mark.parametrize("house", ["д. 987А/1", "дом 987-1", "д. 987, корп. 2, кв. 8"])
def test_house_variants(house):
    address = PREFIX + "\nТестовая, " + house
    _assert_full(address, address)


def test_existing_one_line_address():
    address = PREFIX + " " + TAIL
    _assert_full(address, address)


@pytest.mark.parametrize("boundary", ["\n\n", "\r\n \r\n", ";\n", "\nНазначение: "])
def test_no_new_span_across_fields(boundary):
    source = PREFIX + boundary + TAIL
    # Старые находки не удаляются, но новый шаблон не должен склеить поля.
    assert all(not (s.start < len(PREFIX) and s.end > len(PREFIX) + len(boundary))
               for s in det.d_address(source))


def test_existing_tab_in_one_line_address():
    # Это существующее поведение однострочного детектора, а не новый wrap.
    address = PREFIX + "\t" + TAIL
    _assert_full(address, address)


def test_no_join_without_house_marker():
    source = PREFIX + "\nТестовая, 987"
    assert all(s.end <= len(PREFIX) for s in det.d_address(source))


def test_no_join_without_index():
    source = ADDRESS.removeprefix("000000, ")
    assert not any(s.value == source for s in det.d_address(source))


def test_disabled_address_label():
    result = mask_text(ADDRESS, cfg=MaskConfig(labels={"EMAIL"}))
    assert result.text == ADDRESS and not result.spans


def test_custom_priority_and_old_address_candidate():
    cfg = MaskConfig(labels={"ADDRESS", "CUSTOM"}, custom_terms=["Тестовая"])
    result = mask_text(ADDRESS, cfg=cfg)
    assert [s.label for s in result.spans] == ["ADDRESS", "CUSTOM"]
    assert result.spans[0].start == 0
    assert result.spans[1].value == "Тестовая"
    assert unmask_text(result.text, result.vault, "sequential") == (ADDRESS, [])


def test_repeated_addresses():
    source = ADDRESS + "; " + ADDRESS
    result = mask_text(source)
    assert result.text == "#ADDRESS_1#; #ADDRESS_1#"
    assert len(result.vault.entities) == 1 and len(result.spans) == 2
    assert unmask_text(result.text, result.vault, "sequential") == (source, [])


@pytest.mark.parametrize("style", ["hash", "bracket", "angle"])
def test_context_and_shared_vault(style):
    units = [ADDRESS, "Обработка материалов", ADDRESS]
    cfg = MaskConfig(style=style)
    masked, vault, spans = mask_units(units, cfg=cfg, contexts=["Адрес", "", "Адрес"])
    assert masked == [make_tag("ADDRESS", 1, style), units[1], make_tag("ADDRESS", 1, style)]
    assert len(vault.entities) == 1 and len(spans) == 2
    assert all(s.start == 0 and s.end == len(ADDRESS) and s.value == ADDRESS for s in spans)
    state = {}
    assert [unmask_text(unit, vault, "sequential", state) for unit in masked] == [(u, []) for u in units]


def test_encrypted_vault(tmp_path):
    result = mask_text(ADDRESS)
    path = tmp_path / "vault.json"
    passphrase = "synthetic-test-only"
    result.vault.save(path, passphrase)
    assert ADDRESS not in path.read_text(encoding="utf-8")
    restored = Vault.load(path, passphrase)
    assert unmask_text(result.text, restored, "sequential") == (ADDRESS, [])
    assert unmask_text("#ADDRESS_1#", restored, "canonical") == (ADDRESS, [])


def _fixture(path):
    suffix = path.suffix
    if suffix in (".txt", ".md"):
        path.write_text(ADDRESS, encoding="utf-8")
    elif suffix == ".json":
        path.write_text(json.dumps({"address": ADDRESS}, ensure_ascii=False), encoding="utf-8")
    elif suffix == ".html":
        path.write_text("<p>" + ADDRESS + "</p>", encoding="utf-8")
    elif suffix in (".csv", ".tsv"):
        with path.open("w", encoding="utf-8", newline="") as handle:
            csv.writer(handle, delimiter="\t" if suffix == ".tsv" else ",").writerows(
                [["Адрес", "Описание"], [ADDRESS, "Обработка материалов"]])
    elif suffix == ".xlsx":
        import openpyxl
        workbook = openpyxl.Workbook()
        workbook.active.append(["Адрес", "Описание"])
        workbook.active.append([ADDRESS, "Обработка материалов"])
        workbook.save(path)
        workbook.close()
    elif suffix == ".docx":
        import docx
        doc = docx.Document()
        doc.add_paragraph(ADDRESS)
        doc.save(path)
    elif suffix == ".pdf":
        import fitz
        with fitz.open() as doc:
            page = doc.new_page()
            writer = fitz.TextWriter(page.rect)
            font = fitz.Font("cjk")
            for i, line in enumerate(ADDRESS.splitlines()):
                writer.append((48, 62 + i * 18), line, font=font, fontsize=10)
            writer.write_text(page)
            doc.save(path)
    else:
        raise AssertionError(suffix)


@pytest.mark.parametrize("suffix", [".txt", ".md", ".json", ".html", ".csv", ".tsv", ".xlsx", ".docx", ".pdf"])
def test_document_text_roundtrip(suffix, tmp_path):
    path = tmp_path / ("synthetic" + suffix)
    _fixture(path)
    before = path.read_bytes()
    adapter = open_document(path)
    units = adapter.read_units()
    assert sum(unit.count(ADDRESS) for unit in units) == 1
    masked, vault, spans = mask_units(units, contexts=adapter.read_contexts())
    assert len(spans) == 1 and spans[0].label == "ADDRESS" and spans[0].value == ADDRESS
    expected = [unit.replace(ADDRESS, "#ADDRESS_1#") for unit in units]
    assert masked == expected
    assert all(not verify(unit) for unit in masked)
    target = adapter.write_units(masked, tmp_path / ("masked" + suffix))
    if suffix == ".pdf":
        # Upstream PDF adapter exports text, not a redacted PDF.
        adapter._doc.close()
        assert target.suffix == ".txt"
    assert path.read_bytes() == before
    masked_adapter = open_document(target)
    assert masked_adapter.read_units() == expected
    state = {}
    restored = [unmask_text(unit, vault, "sequential", state) for unit in expected]
    assert restored == [(unit, []) for unit in units]
    if suffix != ".pdf":
        restored_path = masked_adapter.write_units([u for u, _ in restored], tmp_path / ("restored" + suffix))
        assert open_document(restored_path).read_units() == units


@pytest.mark.parametrize("suffix", [", к 8 часам", ", к 2026 году", ", к 2026",
                                    ", офис 654рублей", ", офис 654/7", ", офис 654 рублей",
                                    ", оф 7 часов", ", корпус 8 августа"])
def test_prose_after_house_is_not_part_of_address(suffix):
    address = PREFIX + "\nТестовая, д. 987"
    _assert_full(address + suffix, address)


@pytest.mark.parametrize("suffix", [", к. 2", ", корпус 2, кв. 8", ", офис 654"])
def test_explicit_unit_after_house(suffix):
    address = PREFIX + "\nТестовая, д. 987" + suffix
    _assert_full(address, address)


@pytest.mark.parametrize("suffix", [".5", "/7/8", "- 1", "рублей"])
def test_new_wrap_does_not_match_partial_house(suffix):
    source = PREFIX + "\nТестовая, д. 987" + suffix
    assert not any(s.end > len(PREFIX) for s in det.d_address(source))
