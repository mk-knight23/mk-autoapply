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

class DocxSafetyTest(unittest.TestCase):
    def test_rejects_oversized_uncompressed_document(self):
        import zipfile
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'large.docx'
            with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
                archive.writestr('word/document.xml', b' ' * (11 * 1024 * 1024))
            with self.assertRaisesRegex(ValueError, 'size'):
                parse_resume_file(path)

    def test_upload_persists_manual_review(self):
        import io
        import zipfile
        from core.candidates.storage import CandidateRegistry
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            registry = CandidateRegistry(data_dir=root / 'data', repo_root=root)
            candidate = registry.create_candidate(full_name='Synthetic Person')
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, 'w') as archive:
                archive.writestr('word/document.xml', '<w:document xmlns:w="urn:test"><w:p><w:r><w:t>hello@example.test</w:t></w:r></w:p></w:document>')
            registry.upload_resume_bytes(candidate['candidate_id'], 'resume.docx', buf.getvalue())
            saved = registry.get_context(candidate['candidate_id']).load_profile()['lastParsedResume']
            self.assertTrue(saved['manual_review_required'])
            self.assertFalse(saved['verified'])
