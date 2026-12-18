import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from core.candidates.resume_parser import parse_resume_file


class ResumeSafetyTest(unittest.TestCase):
    def test_corrupt_pdf_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'bad.pdf'
            path.write_bytes(b'junk fake@example.test Python')
            with self.assertRaises(ValueError):
                parse_resume_file(path)

    def test_encrypted_pdf_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'locked.pdf'
            path.write_bytes(b'%PDF-1.4\n')
            module = types.SimpleNamespace(PdfReader=lambda _, **kwargs: types.SimpleNamespace(is_encrypted=True))
            with patch.dict(sys.modules, {'pypdf': module}):
                with self.assertRaises(ValueError):
                    parse_resume_file(path)

    def test_scanned_pdf_requires_manual_review(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'scan.pdf'
            path.write_bytes(b'%PDF-1.4\n')
            page = types.SimpleNamespace(extract_text=lambda: '')
            module = types.SimpleNamespace(PdfReader=lambda _, **kwargs: types.SimpleNamespace(is_encrypted=False, pages=[page]))
            with patch.dict(sys.modules, {'pypdf': module}):
                parsed = parse_resume_file(path)
            self.assertTrue(parsed['manual_review_required'])
            self.assertEqual(parsed['text_length'], 0)
            self.assertFalse(parsed['verified'])

class RealPdfSafetyTest(unittest.TestCase):
    def test_real_text_blank_and_encrypted(self):
        from pypdf import PdfWriter
        from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            writer = PdfWriter()
            page = writer.add_blank_page(width=612, height=792)
            font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
            page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): writer._add_object(font)})})
            content = DecodedStreamObject()
            content.set_data(b'BT /F1 12 Tf 50 700 Td (alex@example.test Python 5 years experience) Tj ET')
            page[NameObject('/Contents')] = writer._add_object(content)
            text_path = folder / 'text.pdf'
            writer.write(text_path)
            parsed = parse_resume_file(text_path)
            self.assertEqual(parsed['extracted']['email'], 'alex@example.test')
            self.assertIn('Python', parsed['extracted']['skills'])
            self.assertTrue(parsed['manual_review_required'])
            self.assertFalse(parsed['verified'])

            blank = PdfWriter()
            blank.add_blank_page(width=612, height=792)
            blank_path = folder / 'blank.pdf'
            blank.write(blank_path)
            parsed = parse_resume_file(blank_path)
            self.assertEqual(parsed['text_length'], 0)
            self.assertTrue(parsed['manual_review_required'])

            encrypted = PdfWriter()
            encrypted.add_blank_page(width=612, height=792)
            encrypted.encrypt('synthetic-password')
            locked_path = folder / 'locked.pdf'
            encrypted.write(locked_path)
            with self.assertRaisesRegex(ValueError, 'Encrypted PDF'):
                parse_resume_file(locked_path)
