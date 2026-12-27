from pathlib import Path

import pytest

import liberty

CELLS = Path(__file__).resolve().parent / "cells.lib"


@pytest.mark.parametrize("text, same", [
    ("(A B + C)'", "!((A & B) | C)"), ("A' B'", "!(A+B)"), ("!A ^ B * C | D", "(((!A)^B)*C)+D"),
    ("A''", "A"), ("A & 1 | 0", "A"), ("A !B", "A*(B')")])
def test_functions(text, same):
    names = ["A", "B", "C", "D"]
    assert liberty.table(liberty.parse(text), names) == liberty.table(liberty.parse(same), names)


@pytest.mark.parametrize("text", ["", "A +", "(A", "A)", "A $ B"])
def test_bad_functions(text):
    with pytest.raises(ValueError):
        liberty.parse(text)


def test_cells():
    library = liberty.load([CELLS])
    cells = library.cells
    assert (library.name, len(cells), library.nand.name) == ("tiny", 16, "NAND2_1")
    assert (library.adder[0].name, library.adder[1:]) == ("FA_1", ("S", False, "CO", False))
    assert {n for n, c in cells.items() if not c.usable} == {"CHEAP_NAND", "SDFF_1", "ICG_1"}
    assert cells["EDFF_1"].roles == {"CK": "clock", "EN": "enable"}
    assert cells["DFFR_1"].roles == {"CK": "clock", "RN": "reset"}
    assert cells["ICG_1"].kind == "other" and cells["SDFF_1"].kind == "register"
    files = library.files()
    assert "INV_1" in files["cells.genlib"] and "INV_4" not in files["cells.genlib"]     # smallest
    assert "CHEAP" not in files["cells.genlib"] and "SDFF" not in files["cells.lib"]
    assert "-cell $_DFFE_PN_ x" in files["registers.ys"] and "DLATCH" not in files["registers.ys"]


def test_inverted_adder(tmp_path):
    text = CELLS.read_text().replace('"A ^ B ^ CI"', '"!(A ^ B ^ CI)"')
    (tmp_path / "t.lib").write_text(text)
    library = liberty.load([tmp_path / "t.lib"])
    assert library.adder[1:] == ("S", True, "CO", False)
    assert "assign Y[i] = ~s;" in library.files()["adder.v"]


def test_several_files(tmp_path):
    text = CELLS.read_text()
    at = text.index("  cell (DFF_1)")
    (tmp_path / "logic.lib").write_text(text[:at] + "}\n")
    (tmp_path / "registers.lib").write_text('library (more) {\n' + text[at:])
    with pytest.raises(ValueError, match="tiny has no D flip-flop.*choose all"):
        liberty.load([tmp_path / "logic.lib"])
    both = liberty.load([tmp_path / "logic.lib", tmp_path / "registers.lib"])
    assert both.name == "tiny + more" and len(both.cells) == 16


def test_not_a_library(tmp_path):
    file = tmp_path / "t.lib"
    for text, why in (("module t; endmodule", "not a Liberty file"),
                      ("library (t) { cell (a) { area : 1; ", "cannot read line 1"),
                      ("library (t) { timing () { a : 1; ", "middle of a group"),
                      ("library (t) { }", "no inverter and no buffer")):
        file.write_text(text)
        with pytest.raises(ValueError, match=why):
            liberty.load([file])
    with pytest.raises(ValueError, match="Cannot read"):
        liberty.load([tmp_path / "none.lib"])
