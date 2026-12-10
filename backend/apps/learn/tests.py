"""
Tests for MathIB Learn app: models, catalog service, and API views.
"""

from django.test import TestCase, Client
from django.urls import reverse
from .models import Syllabus, Section, Topic, Question, ExamSession
from .services import build_catalog, get_catalog


class LearnCatalogTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.session = ExamSession.objects.create(
            key='may-2027',
            name='May 2027 Examinations',
            starts='2027-05-01',
            approximate=True
        )
        self.syllabus = Syllabus.objects.create(
            slug='ibdp-math-aa-hl',
            board='ib',
            board_name='International Baccalaureate',
            code='AA HL',
            name='IB DP Mathematics: Analysis and Approaches HL',
            short='IBDP AA HL',
            level='ib-aa-hl',
            status='live',
            blurb='Test syllabus'
        )
        self.section = Section.objects.create(
            syllabus=self.syllabus,
            slug='number-and-algebra',
            name='Number and Algebra',
            blurb='Sequences and series'
        )
        self.topic = Topic.objects.create(
            key='binomial',
            section=self.section,
            slug='binomial-theorem',
            name='Binomial Theorem',
            summary='Expand powers of a binomial',
            generators=['binomial-coefficient'],
            notes={'points': ['Key point 1'], 'formulas': [], 'gdc': [], 'traps': []}
        )
        self.question = Question.objects.create(
            key='bi1',
            topic=self.topic,
            difficulty='easy',
            marks=3,
            calculator=False,
            stem='Find the coefficient of $x^3$.',
            parts=[],
            scheme=[{'mark': 'M1', 'text': 'Binomial formula'}, {'mark': 'A1', 'text': 'Answer'}],
            answer='40'
        )

    def test_build_catalog_structure(self):
        catalog = build_catalog()
        self.assertIn('version', catalog)
        self.assertIn('boards', catalog)
        self.assertIn('syllabuses', catalog)
        self.assertIn('topics', catalog)
        self.assertIn('questions', catalog)

        # Verify topic serialization
        topic_entry = next((t for t in catalog['topics'] if t['id'] == 'binomial'), None)
        self.assertIsNotNone(topic_entry)
        self.assertEqual(topic_entry['syllabus'], 'ibdp-math-aa-hl')
        self.assertEqual(topic_entry['section'], 'number-and-algebra')

        # Verify question serialization
        question_entry = next((q for q in catalog['questions'] if q['id'] == 'bi1'), None)
        self.assertIsNotNone(question_entry)
        self.assertEqual(question_entry['marks'], 3)
        self.assertFalse(question_entry['calc'])

    def test_catalog_api_endpoint(self):
        url = reverse('learn:catalog')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn('syllabuses', data)
        self.assertIn('topics', data)

    def test_sitemap_endpoint(self):
        url = reverse('sitemap')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/xml')
        self.assertIn(b'<?xml version="1.0" encoding="UTF-8"?>', response.content)
        self.assertIn(b'<urlset', response.content)

    def test_robots_endpoint(self):
        url = reverse('robots')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'User-agent: *', response.content)
        self.assertIn(b'Sitemap:', response.content)

    def test_safe_jwt_gracefully_degrades_on_public_endpoint(self):
        url = reverse('learn:catalog')
        # Pass a stale, malformed, or nonexistent user token in Authorization header
        response = self.client.get(url, HTTP_AUTHORIZATION='Bearer stale_or_invalid_jwt_token_12345')
        self.assertEqual(response.status_code, 200)


class AdaptiveEngineTests(TestCase):
    def test_high_yield_adaptive_engine_scoring(self):
        from .adaptive_engine import HighYieldAdaptiveEngine
        engine = HighYieldAdaptiveEngine(curriculum="Cambridge IGCSE 0580")
        
        # Test low mastery student yields higher priority score
        low_mastery = engine.calculate_yield_score("Algebra & Quadratic Equations", student_mastery=0.2)
        high_mastery = engine.calculate_yield_score("Algebra & Quadratic Equations", student_mastery=0.95)
        
        self.assertGreater(low_mastery["yield_score"], high_mastery["yield_score"])
        self.assertGreaterEqual(low_mastery["predicted_probability"], 0.8)

        # Test study plan generation
        plan = engine.generate_high_yield_study_plan({"Algebra & Quadratic Equations": 0.2})
        self.assertGreaterEqual(len(plan), 5)
        self.assertEqual(plan[0]["priority"], "Critical High-Yield")

        # Test ZPD question recommendation
        candidates = [
            {"id": "q1", "difficulty": "Beginner", "marks": 2},
            {"id": "q2", "difficulty": "Intermediate", "marks": 4},
            {"id": "q3", "difficulty": "Advanced", "marks": 6},
        ]
        recs = engine.recommend_next_questions(candidates, student_mastery=0.6, limit=2)
        self.assertEqual(len(recs), 2)

    def test_adaptive_api_endpoints(self):
        # 1. High yield study plan endpoint
        url_hy = reverse('learn:adaptive-high-yield')
        res_hy = self.client.get(url_hy, {'curriculum': 'Cambridge IGCSE 0580'})
        self.assertEqual(res_hy.status_code, 200)
        data_hy = res_hy.json()
        self.assertTrue(data_hy['success'])
        self.assertGreaterEqual(len(data_hy['high_yield_topics']), 5)

        # 2. Adaptive recommendations endpoint
        url_rec = reverse('learn:adaptive-recommendations')
        res_rec = self.client.get(url_rec, {'mastery': '0.7', 'limit': '3'})
        self.assertEqual(res_rec.status_code, 200)
        data_rec = res_rec.json()
        self.assertTrue(data_rec['success'])


class PasswordResetSecurityTests(TestCase):
    def test_password_reset_confirm_validates_uid_and_token(self):
        from django.contrib.auth import get_user_model
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode
        from apps.authentication.services import AuthService

        User = get_user_model()
        user = User.objects.create_user(
            email='resetuser@example.com',
            username='resetuser@example.com',
            password='OldPassword123!',
        )
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        token = AuthService.generate_password_reset_token(user)
        url = reverse('authentication:password-reset-confirm')

        # Reject invalid token
        bad_res = self.client.post(url, {
            'uid': uid,
            'token': 'invalid-token',
            'new_password': 'NewStrongPassword123!',
            'new_password_confirm': 'NewStrongPassword123!',
        }, format='json')
        self.assertEqual(bad_res.status_code, 400)
        user.refresh_from_db()
        self.assertTrue(user.check_password('OldPassword123!'))

        # Accept valid uid + token and update password
        ok_res = self.client.post(url, {
            'uid': uid,
            'token': token,
            'new_password': 'NewStrongPassword123!',
            'new_password_confirm': 'NewStrongPassword123!',
        }, format='json')
        self.assertEqual(ok_res.status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.check_password('NewStrongPassword123!'))



