"""Management command to train the local NLP role classifier from db.sqlite3."""

from __future__ import annotations

from django.core.management.base import BaseCommand

from career_app.local_nlp_trainer import train_and_save_role_classifier


class Command(BaseCommand):
    help = "Train and save the local scikit-learn NLP role classifier from db.sqlite3."

    def handle(self, *args, **options):
        summary = train_and_save_role_classifier()
        self.stdout.write(
            self.style.SUCCESS(
                f"Trained local role classifier ({summary['total_samples']} samples) -> {summary['path']}"
            )
        )
        self.stdout.write(f"Sources: {summary['sources']}")
        self.stdout.write(f"Class counts: {summary['class_counts']}")
        self.stdout.write(
            f"CV accuracy: {summary['cv_accuracy']} | CV macro-F1: {summary['cv_macro_f1']}"
        )
