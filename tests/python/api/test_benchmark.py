from __future__ import annotations

from rag_repo.api.lifecycle import MAX_RETAINED_RESULTS, JobManager, LifecycleError


def test_synthetic_answer_capacity_and_completion_benchmark():
    jobs = JobManager()
    for count in (1, 4):
        admitted = []
        for number in range(count):
            job_id, repeated = jobs.admit(
                operation="answer",
                session_id=f"benchmark-{count}-{number}",
                client_token="benchmark-token",
                idempotency_key=f"benchmark-{count}-{number}",
                request={"question": f"synthetic question {number}"},
            )
            assert not repeated
            admitted.append(job_id)
        if count == 4:
            try:
                jobs.admit(
                    operation="answer",
                    session_id="benchmark-over-capacity",
                    client_token="benchmark-token",
                    idempotency_key="benchmark-over-capacity",
                    request={"question": "over capacity"},
                )
            except LifecycleError as exc:
                assert exc.status == 429
                assert exc.code == "busy"
            else:
                raise AssertionError("Four-answer capacity should reject a fifth admission")
        for job_id in admitted:
            jobs.complete(job_id, state="success", result={"answer": "synthetic"})


def test_synthetic_retained_result_capacity_is_bounded():
    jobs = JobManager()
    for number in range(MAX_RETAINED_RESULTS + 1):
        try:
            job_id, repeated = jobs.admit(
                operation="model-load",
                session_id=f"retention-{number}",
                client_token="benchmark-token",
                idempotency_key=f"retention-{number}",
                request={"model": f"synthetic-{number}"},
            )
        except LifecycleError as exc:
            assert exc.status == 429
            assert exc.code == "capacity_limit"
            return
        assert not repeated
        jobs.complete(job_id, state="success", result={"model": f"synthetic-{number}"})
    raise AssertionError("Retained result capacity should be bounded")
