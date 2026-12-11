from django.db import models


class Review(models.Model):
    """Stores a single imported customer review and its AI processing state."""

    STATUS_PENDING = "pending"
    STATUS_RUNNING = "running"
    STATUS_COMPLETED = "completed"
    STATUS_FAILED = "failed"

    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_RUNNING, "Running"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_FAILED, "Failed"),
    ]

    review_id = models.CharField(max_length=64, unique=True, db_index=True)
    date = models.DateField(db_index=True)
    city = models.CharField(max_length=100, db_index=True)
    platform = models.CharField(max_length=50, db_index=True)
    rating = models.IntegerField(db_index=True)
    review_text = models.TextField(blank=True, default="")
    processing_status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
        db_index=True,
    )
    error_message = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["review_id"]

    def __str__(self):
        return f"{self.review_id} ({self.processing_status})"


class ThemeClassification(models.Model):
    """Stores one (theme, sub_theme, sentiment) classification for a review."""

    SENTIMENT_POSITIVE = "positive"
    SENTIMENT_NEGATIVE = "negative"
    SENTIMENT_NEUTRAL = "neutral"

    SENTIMENT_CHOICES = [
        (SENTIMENT_POSITIVE, "Positive"),
        (SENTIMENT_NEGATIVE, "Negative"),
        (SENTIMENT_NEUTRAL, "Neutral"),
    ]

    review = models.ForeignKey(
        Review,
        on_delete=models.CASCADE,
        related_name="classifications",
    )
    theme = models.CharField(max_length=120, db_index=True)
    sub_theme = models.CharField(max_length=120, db_index=True)
    sentiment = models.CharField(
        max_length=20,
        choices=SENTIMENT_CHOICES,
        db_index=True,
    )

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.review.review_id}: {self.theme} -> {self.sub_theme} ({self.sentiment})"
