import csv
import io
import json
import os
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from google.genai.errors import APIError

from .classifier import classify_reviews_batch, process_pending_reviews
from .models import Review, ThemeClassification


class ReviewInsightsTests(TestCase):
    def _make_csv_file(self, content, name="reviews.csv"):
        return SimpleUploadedFile(name, content.encode("utf-8"), content_type="text/csv")

    def test_health_endpoint(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["status"], "ok")
        self.assertIn("llm_configured", data)

    @patch("reviews.views.start_background_classification")
    def test_csv_import_and_duplicate_skipping(self, mock_bg):
        csv_content = (
            "review_id,date,city,platform,rating,review_text\n"
            'TST-00001,2026-07-01,Delhi,android,2,"Food was delicious but delivery was late"\n'
            'TST-00002,2026-07-02,Mumbai,ios,3,"ok"\n'
            'TST-00001,2026-07-01,Delhi,android,2,"Duplicate row"\n'
        )
        res = self.client.post("/api/import", {"file": self._make_csv_file(csv_content)})
        self.assertIn(res.status_code, (200, 201, 202))
        data = res.json()
        self.assertEqual(data["imported_count"], 2)
        self.assertEqual(data["skipped_duplicates"], 1)
        self.assertEqual(Review.objects.count(), 2)
        mock_bg.assert_called_once()

    def test_csv_import_rejects_invalid_headers(self):
        bad_csv = "id,text\n1,hello\n"
        res = self.client.post("/api/import", {"file": self._make_csv_file(bad_csv)})
        self.assertEqual(res.status_code, 400)

    def test_export_returns_non_200_while_incomplete(self):
        Review.objects.create(
            review_id="TST-00001",
            date="2026-07-01",
            city="Delhi",
            platform="android",
            rating=1,
            review_text="Late delivery",
            processing_status=Review.STATUS_PENDING,
        )
        res = self.client.get("/api/export/labels.csv")
        self.assertEqual(res.status_code, 202)

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-fake-key", "LLM_MODEL": "gemini-2.5-flash"}, clear=False)
    @patch("reviews.classifier._call_llm_api")
    def test_multiple_themes_none_and_export_csv(self, mock_llm):
        Review.objects.create(
            review_id="TST-00001",
            date="2026-07-10",
            city="Pune",
            platform="android",
            rating=3,
            review_text="The food was delicious but delivery was very late.",
            processing_status=Review.STATUS_PENDING,
        )
        Review.objects.create(
            review_id="TST-00002",
            date="2026-08-05",
            city="Delhi",
            platform="ios",
            rating=3,
            review_text="ok",
            processing_status=Review.STATUS_PENDING,
        )

        mock_llm.return_value = json.dumps(
            {
                "results": [
                    {
                        "review_id": "TST-00001",
                        "classifications": [
                            {
                                "theme": "Food Quality",
                                "sub_theme": "Taste",
                                "sentiment": "positive",
                            },
                            {
                                "theme": "Delivery",
                                "sub_theme": "Delivery Time",
                                "sentiment": "negative",
                            },
                        ],
                    },
                    {
                        "review_id": "TST-00002",
                        "classifications": [
                            {
                                "theme": "NONE",
                                "sub_theme": "NONE",
                                "sentiment": "neutral",
                            }
                        ],
                    },
                ]
            }
        )

        process_pending_reviews()

        self.assertEqual(
            Review.objects.filter(processing_status=Review.STATUS_COMPLETED).count(),
            2,
        )
        self.assertEqual(ThemeClassification.objects.count(), 3)

        # Verify CSV export
        export_res = self.client.get("/api/export/labels.csv")
        self.assertEqual(export_res.status_code, 200)
        rows = list(csv.DictReader(io.StringIO(export_res.content.decode("utf-8"))))
        self.assertEqual(
            rows,
            [
                {
                    "review_id": "TST-00001",
                    "theme": "Food Quality",
                    "sub_theme": "Taste",
                    "sentiment": "positive",
                },
                {
                    "review_id": "TST-00001",
                    "theme": "Delivery",
                    "sub_theme": "Delivery Time",
                    "sentiment": "negative",
                },
                {
                    "review_id": "TST-00002",
                    "theme": "NONE",
                    "sub_theme": "NONE",
                    "sentiment": "neutral",
                },
            ],
        )

        # Verify theme overview, drill-down, and monthly trends
        themes_res = self.client.get("/api/themes")
        self.assertEqual(themes_res.status_code, 200)
        self.assertEqual(themes_res.json()["summary"]["total_reviews"], 2)
        self.assertEqual(themes_res.json()["summary"]["total_themes"], 2)

        drill_res = self.client.get("/api/themes/Food%20Quality/reviews")
        self.assertEqual(drill_res.status_code, 200)
        self.assertEqual(len(drill_res.json()["reviews"]), 1)
        self.assertEqual(drill_res.json()["reviews"][0]["review_id"], "TST-00001")

        trends_res = self.client.get("/api/trends")
        self.assertEqual(trends_res.status_code, 200)
        self.assertEqual(len(trends_res.json()["trends"]), 2)

    @patch.dict(
        os.environ,
        {
            "GEMINI_API_KEY": "",
            "OPENAI_API_KEY": "",
            "GROQ_API_KEY": "",
            "ANTHROPIC_API_KEY": "",
        },
        clear=False,
    )
    def test_missing_llm_key_marks_failed_gracefully(self):
        Review.objects.create(
            review_id="TST-00003",
            date="2026-07-01",
            city="Mumbai",
            platform="ios",
            rating=1,
            review_text="App crashed at checkout",
            processing_status=Review.STATUS_PENDING,
        )
        process_pending_reviews()
        rev = Review.objects.get(review_id="TST-00003")
        self.assertEqual(rev.processing_status, Review.STATUS_FAILED)
        self.assertIn("No LLM API key configured", rev.error_message)

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-fake-key", "LLM_MODEL": "gemini-3.8-flash"}, clear=False)
    @patch("reviews.classifier.time.sleep")
    @patch("reviews.classifier._call_llm_api")
    def test_retry_handles_transient_503_and_stops_on_401(self, mock_llm, mock_sleep):
        review = Review(review_id="TST-503", rating=1, review_text="Delivery took forever")

        err_503 = APIError(503, {"error": {"code": 503, "message": "high demand"}}, None)
        success_payload = json.dumps(
            {
                "results": [
                    {
                        "review_id": "TST-503",
                        "classifications": [
                            {"theme": "Delivery", "sub_theme": "Delivery Time", "sentiment": "negative"}
                        ],
                    }
                ]
            }
        )
        mock_llm.side_effect = [err_503, err_503, success_payload]

        result = classify_reviews_batch([review], set())
        self.assertIn("TST-503", result)
        self.assertEqual(mock_llm.call_count, 3)
        self.assertEqual(mock_sleep.call_count, 2)

        # Non-retryable 401 should fail immediately without retrying.
        mock_llm.reset_mock()
        mock_sleep.reset_mock()
        err_401 = APIError(401, {"error": {"code": 401, "message": "invalid key"}}, None)
        mock_llm.side_effect = err_401
        with self.assertRaises(RuntimeError):
            classify_reviews_batch([review], set())
        self.assertEqual(mock_llm.call_count, 1)
        mock_sleep.assert_not_called()

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-fake-key", "LLM_MODEL": "gemini-3.8-flash"}, clear=False)
    @patch("reviews.classifier.start_background_classification")
    @patch("reviews.classifier._call_llm_api")
    def test_resume_preserves_completed_reviews_and_processes_only_failed(
        self, mock_llm, mock_bg
    ):
        done_review = Review.objects.create(
            review_id="TST-DONE",
            date="2026-07-01",
            city="Delhi",
            platform="android",
            rating=5,
            review_text="Fast delivery",
            processing_status=Review.STATUS_COMPLETED,
        )
        ThemeClassification.objects.create(
            review=done_review,
            theme="Delivery",
            sub_theme="Delivery Time",
            sentiment="positive",
        )
        Review.objects.create(
            review_id="TST-FAIL",
            date="2026-07-02",
            city="Pune",
            platform="ios",
            rating=1,
            review_text="Cold pizza",
            processing_status=Review.STATUS_FAILED,
            error_message="503 UNAVAILABLE",
        )

        mock_llm.return_value = json.dumps(
            {
                "results": [
                    {
                        "review_id": "TST-FAIL",
                        "classifications": [
                            {"theme": "Food Quality", "sub_theme": "Temperature", "sentiment": "negative"}
                        ],
                    }
                ]
            }
        )
        # Trigger resume endpoint (mocking background thread start to run synchronously in test).
        mock_bg.side_effect = lambda: process_pending_reviews()
        res = self.client.post("/api/retry-processing")
        self.assertEqual(res.status_code, 202)
        self.assertEqual(res.json()["resumed_count"], 1)

        # Verify only TST-FAIL was sent to LLM, never TST-DONE.
        self.assertEqual(mock_llm.call_count, 1)
        sent_user_prompt = mock_llm.call_args[0][1]
        self.assertIn("TST-FAIL", sent_user_prompt)
        self.assertNotIn("TST-DONE", sent_user_prompt)

        done_review.refresh_from_db()
        fail_review = Review.objects.get(review_id="TST-FAIL")
        self.assertEqual(done_review.processing_status, Review.STATUS_COMPLETED)
        self.assertEqual(fail_review.processing_status, Review.STATUS_COMPLETED)
        self.assertEqual(done_review.classifications.count(), 1)
        self.assertEqual(fail_review.classifications.count(), 1)
        self.assertEqual(ThemeClassification.objects.count(), 2)

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-fake-key", "LLM_MODEL": "gemini-3.5-flash-lite"}, clear=False)
    @patch("reviews.classifier.time.sleep")
    @patch("reviews.classifier._call_llm_api")
    def test_daily_quota_exhaustion_pauses_gracefully_without_retrying(
        self, mock_llm, mock_sleep
    ):
        done_review = Review.objects.create(
            review_id="TST-QDONE",
            date="2026-07-01",
            city="Delhi",
            platform="android",
            rating=5,
            review_text="Great taste",
            processing_status=Review.STATUS_COMPLETED,
        )
        ThemeClassification.objects.create(
            review=done_review,
            theme="Food Quality",
            sub_theme="Taste",
            sentiment="positive",
        )
        Review.objects.create(
            review_id="TST-QPEND",
            date="2026-07-02",
            city="Mumbai",
            platform="ios",
            rating=1,
            review_text="Late delivery",
            processing_status=Review.STATUS_PENDING,
        )

        quota_err = APIError(
            429,
            {
                "error": {
                    "code": 429,
                    "status": "RESOURCE_EXHAUSTED",
                    "message": "Quota exceeded for quota metric: generate_content_free_tier_requests, Limit: 20",
                }
            },
            None,
        )
        mock_llm.side_effect = quota_err

        process_pending_reviews()

        # Must NOT repeatedly retry on daily quota exhaustion.
        self.assertEqual(mock_llm.call_count, 1)
        mock_sleep.assert_not_called()

        done_review.refresh_from_db()
        pend_review = Review.objects.get(review_id="TST-QPEND")
        self.assertEqual(done_review.processing_status, Review.STATUS_COMPLETED)
        self.assertEqual(done_review.classifications.count(), 1)
        self.assertEqual(pend_review.processing_status, Review.STATUS_PENDING)

        status_res = self.client.get("/api/processing-status")
        self.assertEqual(status_res.status_code, 200)
        self.assertEqual(status_res.json()["status"], "paused")
        self.assertTrue(status_res.json()["quota_exhausted"])

