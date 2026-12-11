from decimal import Decimal
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework import status

from apps.papers.models import Category, Paper, Bundle
from apps.papers.serializers import PaperListSerializer, PaperDetailSerializer
from apps.papers.pdf_utils import merge_pdf_fields_incremental
from apps.papers.exam_parser import LayoutAwareExamParser, COMMAND_TERMS_WEIGHT
from apps.payments.models import UserPurchase

import fitz

User = get_user_model()


class PaperPaywallSecurityTestCase(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            email='student@example.com',
            username='student@example.com',
            password='testpassword123'
        )
        self.category = Category.objects.create(
            name='Cambridge IGCSE Mathematics',
            slug='cambridge-igcse-mathematics',
            is_active=True
        )

        # Generate a minimal valid 1-page PDF
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((50, 72), "1  Calculate the value of 2x + 7 when x = 3. [2 marks]")
        pdf_bytes = doc.tobytes()
        doc.close()

        self.sample_pdf = SimpleUploadedFile("test_paper.pdf", pdf_bytes, content_type="application/pdf")

        # Create a paid paper
        self.paid_paper = Paper.objects.create(
            title='2024 Extended Paper 4 Calculator',
            category=self.category,
            pdf_file=self.sample_pdf,
            is_free=False,
            is_premium=True,
            price=Decimal('4.99'),
            is_active=True
        )

        # Create a free paper
        self.free_pdf = SimpleUploadedFile("free_paper.pdf", pdf_bytes, content_type="application/pdf")
        self.free_paper = Paper.objects.create(
            title='2024 Specimen Paper 2',
            category=self.category,
            pdf_file=self.free_pdf,
            is_free=True,
            is_premium=False,
            price=Decimal('0.00'),
            is_active=True
        )

    def test_anonymous_user_blocked_from_paid_paper_file(self):
        """Anonymous users must receive 402 Payment Required when requesting paid paper PDF."""
        url = reverse('papers:paper-file', kwargs={'paper_id': self.paid_paper.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_402_PAYMENT_REQUIRED)
        self.assertFalse(response.data['success'])

    def test_authenticated_user_without_purchase_blocked(self):
        """Authenticated users without purchase record must receive 402 Payment Required."""
        self.client.force_authenticate(user=self.user)
        url = reverse('papers:paper-file', kwargs={'paper_id': self.paid_paper.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_402_PAYMENT_REQUIRED)

    def test_serializer_masks_paid_pdf_url_for_unauthorized_users(self):
        """PaperListSerializer and PaperDetailSerializer must NOT leak PDF url to unauthorized users."""
        serializer = PaperListSerializer(self.paid_paper)
        self.assertIsNone(serializer.data['pdf_url'])

        detail_serializer = PaperDetailSerializer(self.paid_paper)
        self.assertIsNone(detail_serializer.data['pdf_url'])

    def test_purchased_user_granted_access(self):
        """Once UserPurchase is created, user gets access to paid paper."""
        from apps.payments.models import Order
        order = Order.objects.create(
            user=self.user,
            subtotal=self.paid_paper.price,
            total_amount=self.paid_paper.price,
            status='completed'
        )
        UserPurchase.objects.create(
            user=self.user,
            order=order,
            paper=self.paid_paper,
            purchase_price=self.paid_paper.price,
            is_active=True
        )
        self.client.force_authenticate(user=self.user)
        url = reverse('papers:paper-file', kwargs={'paper_id': self.paid_paper.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response['Content-Type'], 'application/pdf')

    def test_free_paper_accessible_by_anonymous_users(self):
        """Free papers must be accessible without authentication."""
        url = reverse('papers:paper-file', kwargs={'paper_id': self.free_paper.id})
        response = self.client.get(url)
        self.assertIn(response.status_code, [status.HTTP_200_OK, status.HTTP_302_FOUND])

    def test_bundle_purchase_unlocks_individual_papers(self):
        """Purchasing a bundle must cleanly grant access to all individual papers inside it."""
        from apps.payments.models import Order
        bundle = Bundle.objects.create(
            name='Complete 2024 Exam Bundle',
            category=self.category,
            is_paid=True,
            price=Decimal('12.99'),
            is_active=True
        )
        bundle.papers.add(self.paid_paper)

        order = Order.objects.create(
            user=self.user,
            subtotal=bundle.price,
            total_amount=bundle.price,
            status='completed'
        )
        UserPurchase.objects.create(
            user=self.user,
            order=order,
            bundle=bundle,
            purchase_price=bundle.price,
            is_active=True
        )

        self.client.force_authenticate(user=self.user)
        url = reverse('papers:paper-file', kwargs={'paper_id': self.paid_paper.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response['Content-Type'], 'application/pdf')


class ExamParserTestCase(TestCase):
    def test_question_slicing_and_cognitive_scoring(self):
        """Test LayoutAwareExamParser on Cambridge multi-mark problem."""
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((50, 72), "1  (a) Show that x^2 - 4x + 4 = (x-2)^2. [2 marks]\n\n"
                                   "(b) Hence solve the equation (x-2)^2 = 9. [3 marks]")
        pdf_bytes = doc.tobytes()
        doc.close()

        parser = LayoutAwareExamParser(pdf_bytes)
        questions = parser.parse_all_questions()
        parser.close()

        self.assertGreaterEqual(len(questions), 1)
        q1 = questions[0]
        self.assertEqual(q1['question_number'], 1)
        self.assertEqual(q1['marks'], 5)
        self.assertIn('show that', q1['command_terms'])
        self.assertGreater(q1['cognitive_score'], 2.5)

    def test_report_generator_escapes_xml_special_characters(self):
        from apps.papers.pdf_report_generator import build_bifurcated_pdf_report
        pdf_bytes = build_bifurcated_pdf_report({
            'filename': 'exam_<2026>_&_paper.pdf',
            'subject': 'Mathematics <HL> & Core',
            'total_pages': 1,
            'pages_processed': 1,
            'total_words': 50,
            'engine': 'MathIB Engine <Test>',
            'items': [{
                'unit_ref': 'Q1 <Part A> & B',
                'marks': 4,
                'has_diagram': True,
                'topic': 'Inequalities <R>',
                'subtopic': 'Solve x < 5 & y > 0',
                'difficulty': 'Intermediate',
                'page_ref': 'Page 1 & 2',
                'justification': 'Inequality sign flips when x < 0',
                'key_notes': 'Verify boundary x <= 5 & y >= 1',
            }],
        })
        self.assertTrue(pdf_bytes.startswith(b'%PDF'))

    def test_paper_list_handles_invalid_ordering_and_pagination(self):
        url = reverse('papers:paper-list')
        response = self.client.get(url, {'ordering': 'invalid_field;DROP TABLE', 'page': 'abc', 'page_size': '-5'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])


class SanitizerAndSeederTestCase(TestCase):
    def test_document_sanitizer_strips_watermarks_links_and_metadata(self):
        """DocumentSanitizer v2 removes third-party watermarks/URIs/metadata while keeping math text."""
        from apps.papers.sanitizer import DocumentSanitizer

        doc = fitz.open()
        for page_num in range(1, 5):
            page = doc.new_page()
            page.insert_text((50, 100), f"{page_num}  Find the derivative of y = x^{page_num + 1} at x = 3. [3 marks]")
            page.insert_text((50, 20), "www.ilate.in  Imagine • Inspire • Improve")
            page.insert_text((50, 780), "www.exam-mate.com   savemyexams.com")
            page.insert_link({
                "kind": fitz.LINK_URI,
                "from": fitz.Rect(50, 765, 220, 795),
                "uri": "https://www.savemyexams.com/igcse/maths",
            })
        doc.set_metadata({"creator": "ILATE Academy", "author": "Save My Exams"})
        raw_bytes = doc.tobytes()
        doc.close()

        cleaned_bytes = DocumentSanitizer().sanitize(raw_bytes, clean_watermarks=True)
        out_doc = fitz.open(stream=cleaned_bytes, filetype="pdf")
        full_text = "\n".join(p.get_text("text") for p in out_doc)
        uri_links = [
            link for p in out_doc for link in p.get_links()
            if "savemyexams" in (link.get("uri") or "").lower() or "ilate" in (link.get("uri") or "").lower()
        ]
        meta_str = str(out_doc.metadata or {}).lower()
        out_doc.close()

        self.assertIn("Find the derivative of y = x^2", full_text)
        for banned in ("www.ilate.in", "www.exam-mate.com", "savemyexams.com", "Imagine"):
            self.assertNotIn(banned.lower(), full_text.lower())
        self.assertEqual(len(uri_links), 0)
        self.assertNotIn("ilate", meta_str)
        self.assertNotIn("save my exams", meta_str)

    def test_seed_official_papers_command_handles_categories_and_filters(self):
        """seed_official_papers seeds both past-year and topical categories and powers PaperListView filters."""
        import json
        import tempfile
        from pathlib import Path
        from django.core.management import call_command

        catalog = [
            {
                "id": 9001,
                "title": "0580/42 Paper 4 · Oct/Nov 2025",
                "curriculum": "Cambridge IGCSE Mathematics (0580)",
                "subject": "Mathematics",
                "category": "past-year-papers",
                "paperNumber": "Paper 4",
                "year": 2025,
                "season": "Oct/Nov",
                "zone": "Variant 2",
                "totalPages": 18,
                "pdfUrl": "https://storage.googleapis.com/mathib-vault-us/papers/0580/2025/0580_42_qp.pdf",
                "markschemeUrl": "https://storage.googleapis.com/mathib-vault-us/markschemes/0580/2025/0580_42_ms.pdf",
                "thumbnailUrl": "https://storage.googleapis.com/mathib-vault-us/thumbnails/0580/2025/0580_42_thumb.png",
            },
            {
                "id": 9002,
                "title": "IBDP AA HL Vectors & Complex Numbers Topical Worksheet",
                "curriculum": "IBDP Mathematics AA HL",
                "subject": "Exponential Logarithmic Vectors & Complex Analysis Extended Topics Review",
                "category": "topical-past-papers",
                "paperNumber": "Topical Pack",
                "year": 2025,
                "season": "Topical",
                "zone": "Standard",
                "totalPages": 12,
                "pdfUrl": "https://storage.googleapis.com/mathib-vault-us/papers/ibdp-aa-hl/2025/ibdp-aa-hl-rightangled-nonrightangled-trigonometry-vectors-complex-analysis-extended-review-worksheet-c3f9a1_qp.pdf",
                "markschemeUrl": "https://storage.googleapis.com/mathib-vault-us/markschemes/ibdp-aa-hl/2025/ibdp-aa-hl-rightangled-nonrightangled-trigonometry-vectors-complex-analysis-extended-review-worksheet-c3f9a1_ms.pdf",
                "thumbnailUrl": "https://storage.googleapis.com/mathib-vault-us/thumbnails/ibdp-aa-hl/2025/ibdp-aa-hl-rightangled-nonrightangled-trigonometry-vectors-complex-analysis-extended-review-worksheet-c3f9a1_thumb.png",
            },
        ]

        self.assertGreaterEqual(Paper._meta.get_field("pdf_file").max_length, 500)
        self.assertGreaterEqual(Paper._meta.get_field("markscheme_file").max_length, 500)
        self.assertGreaterEqual(Paper._meta.get_field("thumbnail").max_length, 500)

        with tempfile.TemporaryDirectory() as tmpdir:
            json_path = Path(tmpdir) / "test_official_papers.json"
            json_path.write_text(json.dumps(catalog), encoding="utf-8")
            # Run twice to guarantee idempotency
            call_command("seed_official_papers", file=str(json_path))
            call_command("seed_official_papers", file=str(json_path))

        self.assertEqual(Paper.objects.filter(category__slug="past-year-papers").count(), 1)
        self.assertEqual(Paper.objects.filter(category__slug="topical-past-papers").count(), 1)

        client = APIClient()
        url = reverse("papers:paper-list")

        topical_resp = client.get(url, {"category": "topical-past-papers"})
        self.assertEqual(topical_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(topical_resp.data["count"], 1)
        self.assertIn("Topical Worksheet", topical_resp.data["data"][0]["title"])

        solved_resp = client.get(url, {"category": "solved-past-papers"})
        self.assertEqual(solved_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(solved_resp.data["count"], 2)
        titles = {row["title"] for row in solved_resp.data["data"]}
        self.assertIn("0580/42 Paper 4 · Oct/Nov 2025", titles)
