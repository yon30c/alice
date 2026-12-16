from __future__ import annotations

import io
import unittest
import zipfile

from alice.office_reader import OfficeDocumentError, extract_office_document


class OfficeReaderTests(unittest.TestCase):
    def test_rejects_unsupported_legacy_formats(self):
        with self.assertRaisesRegex(OfficeDocumentError, "Supported formats"):
            extract_office_document("legacy.doc", b"not a document")

    def test_rejects_invalid_zip(self):
        with self.assertRaisesRegex(OfficeDocumentError, "valid modern Office"):
            extract_office_document("broken.docx", b"not a zip archive")

    def test_rejects_oversized_input(self):
        with self.assertRaisesRegex(OfficeDocumentError, "12 MB"):
            extract_office_document("large.docx", b"x" * (12 * 1024 * 1024 + 1))

    def test_rejects_invalid_character_limit(self):
        with self.assertRaisesRegex(OfficeDocumentError, "max_chars"):
            extract_office_document("file.docx", b"x", max_chars=100)

    def test_rejects_high_compression_ratio(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("word/document.xml", "A" * 200_000)
        with self.assertRaisesRegex(OfficeDocumentError, "compression ratio"):
            extract_office_document("bomb.docx", buffer.getvalue())

    def test_extracts_docx_paragraph_and_table_when_dependency_installed(self):
        try:
            from docx import Document
        except ImportError:
            self.skipTest("python-docx optional dependency is not installed")
        document = Document()
        document.add_paragraph("Payment due by 30 June")
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Owner"
        table.cell(0, 1).text = "Alice"
        buffer = io.BytesIO()
        document.save(buffer)
        result = extract_office_document("contract.docx", buffer.getvalue())
        self.assertEqual(result["status"], "success")
        self.assertIn("Payment due by 30 June", result["text"])
        self.assertIn("Owner | Alice", result["text"])

    def test_extracts_xlsx_cells_when_dependency_installed(self):
        try:
            from openpyxl import Workbook
        except ImportError:
            self.skipTest("openpyxl optional dependency is not installed")
        workbook = Workbook()
        sheet = workbook.active
        sheet["A1"] = "Deadline"
        sheet["B1"] = "30 June"
        buffer = io.BytesIO()
        workbook.save(buffer)
        result = extract_office_document("schedule.xlsx", buffer.getvalue())
        self.assertIn("A1=Deadline", result["text"])
        self.assertIn("B1=30 June", result["text"])

    def test_extracts_pptx_slide_text_when_dependency_installed(self):
        try:
            from pptx import Presentation
            from pptx.util import Inches
        except ImportError:
            self.skipTest("python-pptx optional dependency is not installed")
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[5])
        shape = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(5), Inches(1))
        shape.text = "Submit the report"
        buffer = io.BytesIO()
        deck.save(buffer)
        result = extract_office_document("briefing.pptx", buffer.getvalue())
        self.assertIn("[Slide 1]", result["text"])
        self.assertIn("Submit the report", result["text"])


if __name__ == "__main__":
    unittest.main()
