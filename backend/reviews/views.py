import csv
import datetime
import io
from collections import defaultdict
from urllib.parse import unquote

from django.db import connection
from django.http import HttpResponse
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .classifier import (
    get_llm_config,
    is_llm_configured,
    is_worker_running,
    resume_failed_reviews,
    start_background_classification,
)
from .models import Review, ThemeClassification

REQUIRED_CSV_COLUMNS = {"review_id", "date", "city", "platform", "rating", "review_text"}
MAX_IMPORT_ROWS = 1000


def _apply_review_filters(queryset, params):
    """Apply shared dashboard filters (city, platform, rating, month) to a Review queryset."""
    city = (params.get("city") or "").strip()
    platform = (params.get("platform") or "").strip()
    rating = (params.get("rating") or "").strip()
    month = (params.get("month") or "").strip()

    if city:
        queryset = queryset.filter(city__iexact=city)
    if platform:
        queryset = queryset.filter(platform__iexact=platform)
    if rating:
        try:
            queryset = queryset.filter(rating=int(rating))
        except ValueError:
            pass
    if month and len(month) == 7 and month[4] == "-":
        try:
            year, mon = int(month[:4]), int(month[5:7])
            queryset = queryset.filter(date__year=year, date__month=mon)
        except ValueError:
            pass
    return queryset


def _get_filter_options():
    """Return distinct filter dropdown values from all stored reviews."""
    cities = list(
        Review.objects.order_by("city").values_list("city", flat=True).distinct()
    )
    platforms = list(
        Review.objects.order_by("platform").values_list("platform", flat=True).distinct()
    )
    ratings = list(
        Review.objects.order_by("-rating").values_list("rating", flat=True).distinct()
    )
    dates = Review.objects.order_by("date").values_list("date", flat=True).distinct()
    months = sorted({d.strftime("%Y-%m") for d in dates})
    return {
        "cities": cities,
        "platforms": platforms,
        "ratings": ratings,
        "months": months,
    }


def _review_primary_sentiment(review, classifications):
    """Compute one overall sentiment per review so summary counts sum to total reviews."""
    non_none = [c.sentiment for c in classifications if c.theme != "NONE"]
    if not non_none:
        return ThemeClassification.SENTIMENT_NEUTRAL

    unique = set(non_none)
    if len(unique) == 1:
        return non_none[0]
    if review.rating >= 4:
        return ThemeClassification.SENTIMENT_POSITIVE
    if review.rating <= 2:
        return ThemeClassification.SENTIMENT_NEGATIVE
    return ThemeClassification.SENTIMENT_NEUTRAL


@api_view(["GET"])
def health(request):
    """Verify Django and PostgreSQL connectivity plus LLM configuration status."""
    connection.ensure_connection()
    config = get_llm_config()
    return Response(
        {
            "status": "ok",
            "llm_configured": config is not None,
            "llm_provider": config["provider"] if config else None,
            "llm_model": config["model"] if config else None,
        }
    )


@api_view(["POST"])
def import_reviews(request):
    """Validate and import up to 1,000 reviews from a multipart CSV upload."""
    uploaded_file = request.FILES.get("file")
    if not uploaded_file:
        return Response(
            {"error": "Missing CSV file in multipart field 'file'."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        raw_bytes = uploaded_file.read()
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        return Response(
            {"error": "CSV file must be valid UTF-8 text."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if not text.strip():
        return Response(
            {"error": "Uploaded CSV file is empty."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return Response(
            {"error": "CSV file is missing a header row."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    normalized_fields = {f.strip() for f in reader.fieldnames if f}
    missing_cols = REQUIRED_CSV_COLUMNS - normalized_fields
    if missing_cols:
        return Response(
            {"error": f"CSV missing required columns: {', '.join(sorted(missing_cols))}."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    rows = list(reader)
    if not rows:
        return Response(
            {"error": "CSV contains no review rows."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if len(rows) > MAX_IMPORT_ROWS:
        return Response(
            {"error": f"Maximum {MAX_IMPORT_ROWS} reviews allowed per upload."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    existing_ids = set(Review.objects.values_list("review_id", flat=True))
    seen_in_csv = set()
    to_create = []
    skipped_duplicates = 0

    for idx, raw_row in enumerate(rows, start=2):
        row = {(k or "").strip(): (v or "").strip() for k, v in raw_row.items()}
        review_id = row.get("review_id", "")
        if not review_id:
            return Response(
                {"error": f"Row {idx}: review_id cannot be empty."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if review_id in existing_ids or review_id in seen_in_csv:
            skipped_duplicates += 1
            continue
        seen_in_csv.add(review_id)

        try:
            review_date = datetime.date.fromisoformat(row.get("date", ""))
        except ValueError:
            return Response(
                {"error": f"Row {idx} ({review_id}): invalid date '{row.get('date')}', expected YYYY-MM-DD."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            rating = int(row.get("rating", ""))
            if rating < 1 or rating > 5:
                raise ValueError
        except ValueError:
            return Response(
                {"error": f"Row {idx} ({review_id}): rating must be an integer between 1 and 5."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        city = row.get("city", "")
        platform = row.get("platform", "")
        if not city or not platform:
            return Response(
                {"error": f"Row {idx} ({review_id}): city and platform are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        to_create.append(
            Review(
                review_id=review_id,
                date=review_date,
                city=city,
                platform=platform,
                rating=rating,
                review_text=row.get("review_text", ""),
                processing_status=Review.STATUS_PENDING,
            )
        )

    if to_create:
        Review.objects.bulk_create(to_create)
        start_background_classification()

    return Response(
        {
            "message": "CSV accepted for processing." if to_create else "All rows were duplicates.",
            "imported_count": len(to_create),
            "skipped_duplicates": skipped_duplicates,
            "llm_configured": is_llm_configured(),
        },
        status=status.HTTP_202_ACCEPTED,
    )


@api_view(["GET"])
def export_labels(request):
    """Export review classifications as CSV once background processing is complete."""
    total = Review.objects.count()
    if total == 0:
        return Response(
            {"status": "empty", "detail": "No reviews have been imported yet."},
            status=status.HTTP_202_ACCEPTED,
        )

    incomplete = Review.objects.filter(
        processing_status__in=[Review.STATUS_PENDING, Review.STATUS_RUNNING]
    ).exists()
    if incomplete:
        return Response(
            {"status": "processing", "detail": "Classification is still in progress."},
            status=status.HTTP_202_ACCEPTED,
        )

    failed = Review.objects.filter(processing_status=Review.STATUS_FAILED).exists()
    if failed:
        return Response(
            {"status": "failed", "detail": "Classification failed for one or more reviews."},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="labels.csv"'

    writer = csv.writer(response)
    writer.writerow(["review_id", "theme", "sub_theme", "sentiment"])

    classifications = ThemeClassification.objects.select_related("review").order_by(
        "review__review_id", "id"
    )
    for item in classifications:
        writer.writerow([item.review.review_id, item.theme, item.sub_theme, item.sentiment])

    return response


@api_view(["GET"])
def processing_status(request):
    """Return live counts and status of background AI review classification."""
    total = Review.objects.count()
    pending = Review.objects.filter(processing_status=Review.STATUS_PENDING).count()
    running = Review.objects.filter(processing_status=Review.STATUS_RUNNING).count()
    completed = Review.objects.filter(processing_status=Review.STATUS_COMPLETED).count()
    failed = Review.objects.filter(processing_status=Review.STATUS_FAILED).count()

    first_error = (
        Review.objects.filter(
            processing_status__in=[Review.STATUS_FAILED, Review.STATUS_PENDING]
        )
        .exclude(error_message="")
        .values_list("error_message", flat=True)
        .first()
        or ""
    )
    quota_exhausted = "daily quota exhausted" in first_error.lower()

    if total == 0:
        overall = "idle"
    elif running > 0 or is_worker_running():
        overall = "running"
    elif pending > 0 and quota_exhausted:
        overall = "paused"
    elif pending > 0:
        overall = "pending"
    elif failed > 0:
        overall = "failed"
    else:
        overall = "completed"

    config = get_llm_config()

    return Response(
        {
            "status": overall,
            "total_reviews": total,
            "pending_count": pending,
            "running_count": running,
            "completed_count": completed,
            "failed_count": failed,
            "progress_percent": round((completed / total) * 100) if total else 0,
            "llm_configured": config is not None,
            "llm_provider": config["provider"] if config else None,
            "llm_model": config["model"] if config else None,
            "quota_exhausted": quota_exhausted,
            "error_message": first_error,
            "export_ready": total > 0 and pending == 0 and running == 0 and failed == 0,
        }
    )


@api_view(["POST"])
def retry_processing(request):
    """Resume classification for failed or pending reviews without touching completed ones."""
    reset_count, pending_count = resume_failed_reviews()
    if pending_count == 0:
        return Response(
            {
                "message": "No pending or failed reviews to process.",
                "resumed_count": 0,
            },
            status=status.HTTP_200_OK,
        )

    return Response(
        {
            "message": f"Resumed classification for {pending_count} remaining reviews.",
            "resumed_count": pending_count,
            "reset_failed_count": reset_count,
        },
        status=status.HTTP_202_ACCEPTED,
    )


@api_view(["GET"])
def themes_overview(request):
    """Return dashboard summary cards, discovered themes with sub-themes, and filter options."""
    reviews_qs = _apply_review_filters(Review.objects.all(), request.GET).prefetch_related(
        "classifications"
    )
    reviews = list(reviews_qs)

    pos_reviews = 0
    neg_reviews = 0
    neu_reviews = 0

    theme_stats = {}
    sub_theme_set = set()

    for review in reviews:
        classifications = list(review.classifications.all())
        primary = _review_primary_sentiment(review, classifications)
        if primary == ThemeClassification.SENTIMENT_POSITIVE:
            pos_reviews += 1
        elif primary == ThemeClassification.SENTIMENT_NEGATIVE:
            neg_reviews += 1
        else:
            neu_reviews += 1

        # Track per-theme counts (deduplicating multiple sub-themes of the same theme in one review
        # for total_reviews while counting sub-themes accurately).
        seen_themes_in_review = set()
        for c in classifications:
            if c.theme not in theme_stats:
                theme_stats[c.theme] = {
                    "id": c.theme,
                    "name": c.theme,
                    "is_none": c.theme == "NONE",
                    "review_ids": set(),
                    "positive_count": 0,
                    "negative_count": 0,
                    "neutral_count": 0,
                    "sub_themes": {},
                }
            entry = theme_stats[c.theme]
            entry["review_ids"].add(review.review_id)

            if c.theme not in seen_themes_in_review:
                seen_themes_in_review.add(c.theme)
                if c.sentiment == ThemeClassification.SENTIMENT_POSITIVE:
                    entry["positive_count"] += 1
                elif c.sentiment == ThemeClassification.SENTIMENT_NEGATIVE:
                    entry["negative_count"] += 1
                else:
                    entry["neutral_count"] += 1

            if c.theme != "NONE":
                sub_theme_set.add((c.theme, c.sub_theme))

            sub_map = entry["sub_themes"]
            if c.sub_theme not in sub_map:
                sub_map[c.sub_theme] = {
                    "name": c.sub_theme,
                    "total_reviews": 0,
                    "positive_count": 0,
                    "negative_count": 0,
                    "neutral_count": 0,
                }
            sub = sub_map[c.sub_theme]
            sub["total_reviews"] += 1
            if c.sentiment == ThemeClassification.SENTIMENT_POSITIVE:
                sub["positive_count"] += 1
            elif c.sentiment == ThemeClassification.SENTIMENT_NEGATIVE:
                sub["negative_count"] += 1
            else:
                sub["neutral_count"] += 1

    themes_list = []
    for entry in theme_stats.values():
        subs = sorted(
            entry["sub_themes"].values(),
            key=lambda s: (-s["total_reviews"], s["name"]),
        )
        themes_list.append(
            {
                "id": entry["id"],
                "name": entry["name"],
                "is_none": entry["is_none"],
                "total_reviews": len(entry["review_ids"]),
                "positive_count": entry["positive_count"],
                "negative_count": entry["negative_count"],
                "neutral_count": entry["neutral_count"],
                "sub_themes": subs,
            }
        )

    # Sort real themes by volume descending, keeping NONE at the end.
    themes_list.sort(key=lambda t: (t["is_none"], -t["total_reviews"], t["name"]))

    real_theme_count = sum(1 for t in themes_list if not t["is_none"])

    return Response(
        {
            "summary": {
                "total_reviews": len(reviews),
                "total_themes": real_theme_count,
                "total_sub_themes": len(sub_theme_set),
                "positive_reviews": pos_reviews,
                "negative_reviews": neg_reviews,
                "neutral_reviews": neu_reviews,
            },
            "themes": themes_list,
            "filters": _get_filter_options(),
        }
    )


@api_view(["GET"])
def theme_reviews(request, theme_id):
    """Return all reviews and sub-theme details for a selected theme."""
    decoded_theme = unquote(theme_id).strip()
    sub_theme_filter = (request.GET.get("sub_theme") or "").strip()
    sentiment_filter = (request.GET.get("sentiment") or "").strip().lower()

    reviews_qs = _apply_review_filters(
        Review.objects.filter(classifications__theme__iexact=decoded_theme).distinct(),
        request.GET,
    ).prefetch_related("classifications")

    matched_name = decoded_theme
    items = []
    sub_theme_counts = defaultdict(int)
    pos_count = 0
    neg_count = 0
    neu_count = 0

    for review in reviews_qs.order_by("-date", "review_id"):
        matching = [
            c
            for c in review.classifications.all()
            if c.theme.lower() == decoded_theme.lower()
        ]
        for c in matching:
            matched_name = c.theme
            sub_theme_counts[c.sub_theme] += 1
            if c.sentiment == ThemeClassification.SENTIMENT_POSITIVE:
                pos_count += 1
            elif c.sentiment == ThemeClassification.SENTIMENT_NEGATIVE:
                neg_count += 1
            else:
                neu_count += 1

            if sub_theme_filter and c.sub_theme.lower() != sub_theme_filter.lower():
                continue
            if sentiment_filter and c.sentiment != sentiment_filter:
                continue

            items.append(
                {
                    "review_id": review.review_id,
                    "review_text": review.review_text,
                    "theme": c.theme,
                    "sub_theme": c.sub_theme,
                    "sentiment": c.sentiment,
                    "rating": review.rating,
                    "city": review.city,
                    "platform": review.platform,
                    "date": review.date.isoformat(),
                }
            )

    sub_themes = [
        {"name": name, "count": count}
        for name, count in sorted(sub_theme_counts.items(), key=lambda x: (-x[1], x[0]))
    ]

    return Response(
        {
            "theme": matched_name,
            "total_reviews": len({item["review_id"] for item in items}),
            "positive_count": pos_count,
            "negative_count": neg_count,
            "neutral_count": neu_count,
            "sub_themes": sub_themes,
            "reviews": items,
        }
    )


@api_view(["GET"])
def reviews_list(request):
    """Return paginated reviews with optional filters and classifications."""
    qs = _apply_review_filters(Review.objects.all(), request.GET)

    theme = (request.GET.get("theme") or "").strip()
    sentiment = (request.GET.get("sentiment") or "").strip().lower()
    search = (request.GET.get("search") or "").strip()

    if theme:
        qs = qs.filter(classifications__theme__iexact=theme).distinct()
    if sentiment in {
        ThemeClassification.SENTIMENT_POSITIVE,
        ThemeClassification.SENTIMENT_NEGATIVE,
        ThemeClassification.SENTIMENT_NEUTRAL,
    }:
        qs = qs.filter(classifications__sentiment=sentiment).distinct()
    if search:
        qs = qs.filter(review_text__icontains=search)

    try:
        page = max(1, int(request.GET.get("page", 1)))
    except ValueError:
        page = 1
    try:
        page_size = min(100, max(1, int(request.GET.get("page_size", 20))))
    except ValueError:
        page_size = 20

    total = qs.count()
    total_pages = max(1, (total + page_size - 1) // page_size)
    offset = (page - 1) * page_size

    page_reviews = qs.order_by("-date", "review_id").prefetch_related("classifications")[
        offset : offset + page_size
    ]

    results = []
    for r in page_reviews:
        results.append(
            {
                "review_id": r.review_id,
                "date": r.date.isoformat(),
                "city": r.city,
                "platform": r.platform,
                "rating": r.rating,
                "review_text": r.review_text,
                "processing_status": r.processing_status,
                "classifications": [
                    {
                        "theme": c.theme,
                        "sub_theme": c.sub_theme,
                        "sentiment": c.sentiment,
                    }
                    for c in r.classifications.all()
                ],
            }
        )

    return Response(
        {
            "results": results,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "filters": _get_filter_options(),
        }
    )


@api_view(["GET"])
def trends_view(request):
    """Return monthly review volume and sentiment breakdown for Monthly Review Trends."""
    reviews_qs = _apply_review_filters(Review.objects.all(), request.GET).prefetch_related(
        "classifications"
    )
    monthly = defaultdict(
        lambda: {"total_reviews": 0, "positive": 0, "negative": 0, "neutral": 0}
    )

    for review in reviews_qs:
        month_key = review.date.strftime("%Y-%m")
        bucket = monthly[month_key]
        bucket["total_reviews"] += 1
        primary = _review_primary_sentiment(review, list(review.classifications.all()))
        bucket[primary] += 1

    trends = []
    for month_key in sorted(monthly.keys()):
        dt = datetime.date.fromisoformat(f"{month_key}-01")
        data = monthly[month_key]
        trends.append(
            {
                "month": month_key,
                "label": dt.strftime("%b %Y"),
                "total_reviews": data["total_reviews"],
                "positive": data["positive"],
                "negative": data["negative"],
                "neutral": data["neutral"],
            }
        )

    return Response({"trends": trends})
