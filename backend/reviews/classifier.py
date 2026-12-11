import json
import logging
import os
import random
import threading
import time

import requests
from django.db import close_old_connections, transaction
from google import genai
from google.genai import types
from google.genai.errors import APIError

from .models import Review, ThemeClassification

logger = logging.getLogger(__name__)

BATCH_SIZE = 10
MAX_RETRIES = 5
BATCH_DELAY_SECONDS = 0.5
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
NON_RETRYABLE_STATUS_CODES = {400, 401, 403, 404}
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
VALID_SENTIMENTS = {"positive", "negative", "neutral"}

# Lock ensures only one background classification run processes pending rows at a time.
_worker_lock = threading.Lock()


def get_llm_config():
    """Return active LLM provider, API key, and model name from environment variables."""
    model = (os.environ.get("LLM_MODEL") or "").strip()
    gemini_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    openai_key = (os.environ.get("OPENAI_API_KEY") or "").strip()
    groq_key = (os.environ.get("GROQ_API_KEY") or "").strip()
    anthropic_key = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()

    # If LLM_MODEL explicitly selects a provider and its key is present, honor it first.
    if model.lower().startswith("gemini") and gemini_key:
        return {"provider": "gemini", "api_key": gemini_key, "model": model}
    if model.lower().startswith(("gpt", "o1", "o3", "o4")) and openai_key:
        return {"provider": "openai", "api_key": openai_key, "model": model}
    if model.lower().startswith("claude") and anthropic_key:
        return {"provider": "anthropic", "api_key": anthropic_key, "model": model}

    # Otherwise pick whichever provider key is configured, with a sensible default model.
    if gemini_key:
        chosen_model = (
            model
            if model and not model.lower().startswith(("gpt", "claude"))
            else DEFAULT_GEMINI_MODEL
        )
        return {"provider": "gemini", "api_key": gemini_key, "model": chosen_model}
    if openai_key:
        chosen_model = model if model and not model.lower().startswith(("gemini", "claude")) else "gpt-4o-mini"
        return {"provider": "openai", "api_key": openai_key, "model": chosen_model}
    if groq_key:
        chosen_model = model or "llama-3.3-70b-versatile"
        return {"provider": "groq", "api_key": groq_key, "model": chosen_model}
    if anthropic_key:
        chosen_model = model or "claude-3-5-haiku-latest"
        return {"provider": "anthropic", "api_key": anthropic_key, "model": chosen_model}

    return None


def is_llm_configured():
    """Check dynamically whether any supported LLM API key is set."""
    return get_llm_config() is not None


def _build_prompts(reviews_batch, known_themes):
    """Build system and user prompts for batch review classification."""
    system_prompt = (
        "You are an expert customer review analyst for a food-delivery app.\n"
        "For each review, identify all distinct themes, their sub-themes, and sentiment.\n\n"
        "Rules:\n"
        "1. Sentiment must be strictly one of: positive, negative, neutral.\n"
        "2. A single review can have MULTIPLE themes and MIXED sentiments.\n"
        '   Example 1: "The food was cold and the delivery rider was rude." -> '
        "Food Quality / Temperature (negative), Delivery / Rider Behaviour (negative).\n"
        '   Example 2: "The food was delicious but delivery was very late." -> '
        "Food Quality / Taste (positive), Delivery / Delivery Time (negative).\n"
        "3. Watch carefully for sarcasm (e.g., praising 'lightning speed' for a 70-minute wait "
        "with a 1-star rating is negative).\n"
        "4. If review_text is empty, punctuation only ('.', '...'), emojis only ('👍'), "
        "gibberish ('asdf', 'jhfdjkshf'), or meaningless filler ('ok', 'hmm') with no topic, "
        'return exactly ONE item: {"theme": "NONE", "sub_theme": "NONE", "sentiment": "neutral"} '
        "regardless of star rating.\n"
        "5. Use concise, consistent Title Case names for themes and sub_themes. "
        "If known_themes are listed below and fit the review, reuse those exact theme names; "
        "if a review introduces a new topic not covered by known_themes, create a clear new theme name.\n"
        "6. Return ONLY valid JSON matching:\n"
        '{"results": [{"review_id": "...", "classifications": '
        '[{"theme": "...", "sub_theme": "...", "sentiment": "positive|negative|neutral"}]}]}'
    )

    payload = {
        "known_themes": sorted(known_themes),
        "reviews": [
            {
                "review_id": r.review_id,
                "rating": r.rating,
                "review_text": r.review_text,
            }
            for r in reviews_batch
        ],
    }
    user_prompt = (
        "Classify every review below and include every review_id in results.\n"
        + json.dumps(payload, ensure_ascii=False)
    )
    return system_prompt, user_prompt


def _extract_json_object(raw_text):
    """Parse JSON from an LLM response, stripping optional markdown code fences."""
    text = (raw_text or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return json.loads(text)


def _call_llm_api(system_prompt, user_prompt, config):
    """Call the configured LLM provider REST API and return raw JSON text."""
    provider = config["provider"]
    api_key = config["api_key"]
    model = config["model"]

    if provider == "gemini":
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=model,
            contents=user_prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                response_mime_type="application/json",
            ),
        )
        if not response.text:
            raise ValueError("Gemini API returned an empty response.")
        return response.text

    if provider in ("openai", "groq"):
        url = (
            "https://api.openai.com/v1/chat/completions"
            if provider == "openai"
            else "https://api.groq.com/openai/v1/chat/completions"
        )
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        body = {
            "model": model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        resp = requests.post(url, headers=headers, json=body, timeout=60)
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"]

    if provider == "anthropic":
        url = "https://api.anthropic.com/v1/messages"
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        body = {
            "model": model,
            "max_tokens": 2048,
            "temperature": 0.1,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        resp = requests.post(url, headers=headers, json=body, timeout=60)
        resp.raise_for_status()
        data = resp.json()
        return data["content"][0]["text"]

    raise ValueError(f"Unsupported LLM provider: {provider}")


def validate_classifications(items):
    """Validate and normalize a list of theme classification dicts for one review."""
    if not isinstance(items, list) or not items:
        raise ValueError("classifications must be a non-empty list")

    cleaned = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("each classification entry must be an object")

        theme = str(item.get("theme") or "").strip()
        sub_theme = str(item.get("sub_theme") or "").strip()
        sentiment = str(item.get("sentiment") or "").strip().lower()

        if not theme or not sub_theme:
            raise ValueError("theme and sub_theme must be non-empty strings")
        if sentiment not in VALID_SENTIMENTS:
            raise ValueError(f"invalid sentiment: {sentiment}")

        if theme.upper() == "NONE":
            theme = "NONE"
            sub_theme = "NONE"
            sentiment = "neutral"

        key = (theme, sub_theme, sentiment)
        if key not in seen:
            seen.add(key)
            cleaned.append(
                {
                    "theme": theme[:120],
                    "sub_theme": sub_theme[:120],
                    "sentiment": sentiment,
                }
            )

    # If a review has real themes, drop stray NONE entries; otherwise keep single NONE.
    non_none = [c for c in cleaned if c["theme"] != "NONE"]
    if non_none:
        return non_none
    return [{"theme": "NONE", "sub_theme": "NONE", "sentiment": "neutral"}]


def is_worker_running():
    """Return True if the background classification worker currently holds the lock."""
    return _worker_lock.locked()


class DailyQuotaExhaustedError(RuntimeError):
    """Raised when the LLM provider reports daily or free-tier quota exhaustion."""


def _is_daily_quota_exhausted(exc):
    """Distinguish daily/free-tier quota exhaustion from temporary per-minute 429 rate limits."""
    is_429 = (isinstance(exc, APIError) and exc.code == 429) or (
        isinstance(exc, requests.HTTPError)
        and exc.response is not None
        and exc.response.status_code == 429
    )
    if not is_429:
        return False

    msg = str(exc).lower()
    if "perminute" in msg or "per_minute" in msg:
        return False

    daily_markers = (
        "generate_content_free_tier_requests",
        "free_tier",
        "perday",
        "per_day",
        "daily",
        "limit: 20",
        "quota metric",
    )
    return any(marker in msg for marker in daily_markers)


def _is_retryable_error(exc):
    """Return True for transient API/network/parse errors and False for auth/bad-request/quota errors."""
    if _is_daily_quota_exhausted(exc):
        return False
    if isinstance(exc, APIError):
        if exc.code in NON_RETRYABLE_STATUS_CODES:
            return False
        if exc.code in RETRYABLE_STATUS_CODES:
            return True
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        code = exc.response.status_code
        if code in NON_RETRYABLE_STATUS_CODES:
            return False
        if code in RETRYABLE_STATUS_CODES:
            return True
    return True


def _backoff_delay(attempt):
    """Compute exponential backoff with a small random jitter."""
    return min(20.0, (2 ** attempt) * 1.5 + random.uniform(0.2, 1.0))


def classify_reviews_batch(reviews_batch, known_themes, config=None):
    """
    Call the LLM to classify a batch of Review instances.
    Returns a dict mapping review_id -> validated list of classification dicts.
    """
    if config is None:
        config = get_llm_config()
    if config is None:
        raise RuntimeError(
            "No LLM API key configured. Set GEMINI_API_KEY or OPENAI_API_KEY in .env."
        )

    system_prompt, user_prompt = _build_prompts(reviews_batch, known_themes)

    last_error = None
    for attempt in range(MAX_RETRIES):
        try:
            raw_text = _call_llm_api(system_prompt, user_prompt, config)
            parsed = _extract_json_object(raw_text)
            if not isinstance(parsed, dict):
                raise ValueError("LLM JSON response must be a JSON object")
            results = parsed.get("results")
            if not isinstance(results, list):
                raise ValueError("LLM JSON response missing 'results' list")

            mapped = {}
            for entry in results:
                if not isinstance(entry, dict):
                    raise ValueError("Each item in 'results' must be an object")
                rid = str(entry.get("review_id") or "").strip()
                if rid:
                    mapped[rid] = validate_classifications(entry.get("classifications"))
            return mapped
        except Exception as exc:
            last_error = exc
            logger.warning("LLM batch attempt %d/%d failed: %s", attempt + 1, MAX_RETRIES, exc)
            if _is_daily_quota_exhausted(exc):
                raise DailyQuotaExhaustedError(
                    "Gemini daily quota exhausted (429 RESOURCE_EXHAUSTED). "
                    "Remaining reviews are paused as pending—click Retry Processing after quota resets or with another key."
                ) from exc
            if not _is_retryable_error(exc):
                break
            if attempt < MAX_RETRIES - 1:
                time.sleep(_backoff_delay(attempt))

    raise RuntimeError(f"LLM classification failed: {last_error}")


def _save_review_classifications(review, items):
    """Atomically replace classifications for one review and mark it completed."""
    with transaction.atomic():
        ThemeClassification.objects.filter(review=review).delete()
        ThemeClassification.objects.bulk_create(
            [
                ThemeClassification(
                    review=review,
                    theme=item["theme"],
                    sub_theme=item["sub_theme"],
                    sentiment=item["sentiment"],
                )
                for item in items
            ]
        )
        review.processing_status = Review.STATUS_COMPLETED
        review.error_message = ""
        review.save(update_fields=["processing_status", "error_message"])


def process_pending_reviews(include_failed=False):
    """Process pending (and optionally failed) reviews sequentially, preserving completed rows."""
    if not _worker_lock.acquire(blocking=False):
        return

    try:
        close_old_connections()
        statuses = [Review.STATUS_PENDING, Review.STATUS_RUNNING]
        if include_failed:
            statuses.append(Review.STATUS_FAILED)

        pending_reviews = list(
            Review.objects.filter(processing_status__in=statuses).order_by("review_id")
        )
        if not pending_reviews:
            return

        config = get_llm_config()
        if config is None:
            msg = "No LLM API key configured. Set GEMINI_API_KEY or OPENAI_API_KEY in .env."
            Review.objects.filter(
                id__in=[r.id for r in pending_reviews]
            ).update(processing_status=Review.STATUS_FAILED, error_message=msg)
            return

        # Seed known_themes from any already-completed reviews so naming stays consistent.
        known_themes = set(
            ThemeClassification.objects.exclude(theme="NONE")
            .values_list("theme", flat=True)
            .distinct()
        )

        for i in range(0, len(pending_reviews), BATCH_SIZE):
            batch = [
                r
                for r in pending_reviews[i : i + BATCH_SIZE]
                if r.processing_status != Review.STATUS_COMPLETED
            ]
            if not batch:
                continue

            batch_ids = [r.id for r in batch]
            Review.objects.filter(id__in=batch_ids).update(
                processing_status=Review.STATUS_RUNNING, error_message=""
            )

            try:
                mapped = classify_reviews_batch(batch, known_themes, config=config)

                # Retry any review_id omitted by the batch call one-by-one.
                missing = [r for r in batch if r.review_id not in mapped]
                for single in missing:
                    single_mapped = classify_reviews_batch(
                        [single], known_themes, config=config
                    )
                    if single.review_id in single_mapped:
                        mapped[single.review_id] = single_mapped[single.review_id]

                for review in batch:
                    items = mapped.get(review.review_id)
                    if items:
                        _save_review_classifications(review, items)
                        for item in items:
                            if item["theme"] != "NONE":
                                known_themes.add(item["theme"])
                    else:
                        review.processing_status = Review.STATUS_FAILED
                        review.error_message = "LLM omitted this review in its response."
                        review.save(update_fields=["processing_status", "error_message"])

                if i + BATCH_SIZE < len(pending_reviews):
                    time.sleep(BATCH_DELAY_SECONDS)
            except DailyQuotaExhaustedError as exc:
                logger.warning("Pausing classification due to daily quota exhaustion: %s", exc)
                remaining_ids = [
                    r.id
                    for r in pending_reviews[i:]
                    if r.processing_status != Review.STATUS_COMPLETED
                ]
                Review.objects.filter(id__in=remaining_ids).update(
                    processing_status=Review.STATUS_PENDING,
                    error_message=str(exc)[:500],
                )
                break
            except Exception as exc:
                logger.exception("Error processing review batch; stopping run so user can resume")
                remaining_ids = [
                    r.id
                    for r in pending_reviews[i:]
                    if r.processing_status != Review.STATUS_COMPLETED
                ]
                Review.objects.filter(id__in=remaining_ids).update(
                    processing_status=Review.STATUS_FAILED,
                    error_message=str(exc)[:500],
                )
                break
    finally:
        close_old_connections()
        _worker_lock.release()


def resume_failed_reviews():
    """Reset failed reviews to pending, clear paused errors, and start background worker."""
    reset_count = Review.objects.filter(processing_status=Review.STATUS_FAILED).update(
        processing_status=Review.STATUS_PENDING, error_message=""
    )
    Review.objects.filter(processing_status=Review.STATUS_PENDING).exclude(
        error_message=""
    ).update(error_message="")
    pending_count = Review.objects.filter(
        processing_status__in=[Review.STATUS_PENDING, Review.STATUS_RUNNING]
    ).count()
    if pending_count > 0:
        start_background_classification()
    return reset_count, pending_count


def start_background_classification():
    """Spawn a daemon thread to classify pending reviews without blocking the HTTP request."""
    thread = threading.Thread(target=process_pending_reviews, daemon=True)
    thread.start()
    return thread
