from django.core.management.base import BaseCommand

from reviews.classifier import process_pending_reviews
from reviews.models import Review


class Command(BaseCommand):
    help = "Classify pending (and optionally failed) reviews using the configured LLM."

    def add_arguments(self, parser):
        parser.add_argument(
            "--retry-failed",
            action="store_true",
            help="Reset failed reviews back to pending before running classification.",
        )

    def handle(self, *args, **options):
        if options["retry_failed"]:
            count = Review.objects.filter(processing_status=Review.STATUS_FAILED).update(
                processing_status=Review.STATUS_PENDING, error_message=""
            )
            self.stdout.write(f"Reset {count} failed reviews to pending.")

        process_pending_reviews()
        self.stdout.write(self.style.SUCCESS("Review classification run finished."))
