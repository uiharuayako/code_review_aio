from celery import shared_task

from apps.reviews.services.pipeline import ReviewPipeline


@shared_task(bind=True, autoretry_for=(Exception,), retry_backoff=True, retry_kwargs={"max_retries": 2})
def enqueue_review_task(self, task_id: str) -> None:
    ReviewPipeline().run(task_id)
