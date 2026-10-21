"""Small resident capability offered to optional entry workflows."""

from dataclasses import dataclass

from app.learning.catalog import published_questions
from app.learning.exposure import expose_questions
from app.learning.history import question_history
from app.learning.practice import start_attempt


@dataclass(frozen=True)
class LearningAPI:
    read_questions = staticmethod(published_questions)
    read_evidence = staticmethod(question_history)
    start_practice = staticmethod(start_attempt)
    expose_questions = staticmethod(expose_questions)
