from django.urls import path

from . import views

urlpatterns = [
    path("health", views.health),
    path("import", views.import_reviews),
    path("export/labels.csv", views.export_labels),
    path("processing-status", views.processing_status),
    path("retry-processing", views.retry_processing),
    path("themes", views.themes_overview),
    path("themes/<str:theme_id>/reviews", views.theme_reviews),
    path("reviews", views.reviews_list),
    path("trends", views.trends_view),
]
