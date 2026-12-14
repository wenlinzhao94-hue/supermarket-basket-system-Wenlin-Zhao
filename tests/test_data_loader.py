"""Tests for DataLoader (file checks, structure validation, encodings)."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from src.data_loader import DataLoader, DataLoadError
from tests.helpers import REAL_CSV, SMALL_CSV


class DataLoaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp(prefix="sbs_loader_"))
        self.loader = DataLoader()

    def tearDown(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)

    def write(self, name: str, content: str | bytes) -> Path:
        path = self.folder / name
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
        return path

    def test_valid_csv(self) -> None:
        """LOAD-01 A valid CSV file is read. Expected: 11 rows, exactly the three required columns, all values kept as text."""
        frame = self.loader.load_csv(self.write("ok.csv", SMALL_CSV))
        self.assertEqual(len(frame), 11)
        self.assertEqual(list(frame.columns), ["Member_number", "Date", "itemDescription"])
        self.assertEqual(frame.loc[0, "Date"], "05-01-2015")
        self.assertEqual(frame.loc[10, "itemDescription"], "  EGGS")

    def test_missing_file(self) -> None:
        """LOAD-02 A file that does not exist. Expected: DataLoadError 'File not found'."""
        with self.assertRaisesRegex(DataLoadError, "File not found"):
            self.loader.load_csv(self.folder / "missing.csv")

    def test_missing_columns(self) -> None:
        """LOAD-03 A CSV without the itemDescription column. Expected: DataLoadError naming the missing column."""
        path = self.write("bad.csv", "Member_number,Date\n1,01-01-2015\n")
        with self.assertRaisesRegex(DataLoadError, "itemDescription"):
            self.loader.load_csv(path)

    def test_empty_file(self) -> None:
        """LOAD-04 An empty (0-byte) file. Expected: DataLoadError 'is empty'."""
        with self.assertRaisesRegex(DataLoadError, "empty"):
            self.loader.load_csv(self.write("empty.csv", ""))

    def test_header_only(self) -> None:
        """LOAD-05 A CSV with headers but no rows. Expected: DataLoadError 'no data rows'."""
        with self.assertRaisesRegex(DataLoadError, "no data rows"):
            self.loader.load_csv(self.write("header.csv", "Member_number,Date,itemDescription\n"))

    def test_wrong_extension(self) -> None:
        """LOAD-06 A .txt file. Expected: DataLoadError 'not a CSV file'."""
        with self.assertRaisesRegex(DataLoadError, "not a CSV file"):
            self.loader.load_csv(self.write("data.txt", SMALL_CSV))

    def test_binary_content(self) -> None:
        """LOAD-07 Invalid (binary) file content with a .csv name. Expected: DataLoadError instead of a crash."""
        with self.assertRaises(DataLoadError):
            self.loader.load_csv(self.write("binary.csv", b"\x00\x01\x02\x03\xff\xfe\x00"))

    def test_malformed_csv(self) -> None:
        """LOAD-08 A row with too many fields. Expected: DataLoadError 'not a valid CSV file'."""
        content = 'Member_number,Date,itemDescription\n1,01-01-2015,milk\n2,02-01-2015,"bread,x\n'
        with self.assertRaises(DataLoadError):
            self.loader.load_csv(self.write("broken.csv", content))

    def test_cp1252_fallback_and_bom(self) -> None:
        """LOAD-09 A UTF-8 file with BOM and a Windows-1252 file. Expected: both load; the BOM is not part of the first column name."""
        bom = self.loader.load_csv(self.write("bom.csv", "﻿" + SMALL_CSV))
        self.assertIn("Member_number", bom.columns)
        latin = "Member_number,Date,itemDescription\n1,01-01-2015,cr\xe8me\n".encode("cp1252")
        frame = self.loader.load_csv(self.write("latin.csv", latin))
        self.assertEqual(frame.loc[0, "itemDescription"], "cr\xe8me")
        self.assertEqual(self.loader.last_encoding, "cp1252")

    def test_extra_columns_ignored(self) -> None:
        """LOAD-10 Extra columns and spaces around headers. Expected: only the three required columns are returned."""
        path = self.write("extra.csv", " Member_number ,Date,itemDescription,price\n1,01-01-2015,milk,9\n")
        frame = self.loader.load_csv(path)
        self.assertEqual(list(frame.columns), ["Member_number", "Date", "itemDescription"])

    def test_upload_validation(self) -> None:
        """LOAD-11 Uploaded bytes: valid CSV loads; empty upload and non-CSV name are refused. Expected: 11 rows, then two DataLoadErrors."""
        frame = self.loader.load_uploaded_file(SMALL_CSV.encode(), "upload.csv")
        self.assertEqual(len(frame), 11)
        with self.assertRaises(DataLoadError):
            self.loader.load_uploaded_file(b"", "empty.csv")
        with self.assertRaises(DataLoadError):
            self.loader.load_uploaded_file(SMALL_CSV.encode(), "upload.xlsx")

    def test_original_file_unchanged(self) -> None:
        """LOAD-12 Loading the real dataset never modifies it. Expected: identical bytes before and after loading; 38,765 rows."""
        before = REAL_CSV.read_bytes()
        frame = self.loader.load_csv(REAL_CSV)
        self.assertEqual(len(frame), 38765)
        self.assertEqual(REAL_CSV.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
