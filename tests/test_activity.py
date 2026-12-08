"""Work under way: what a task says while it runs and once it has ended, and that the pages can ask for all of it."""

import time

from conftest import RecordingReview, SentenceReader, guide_pdf, no_key, read, upload
from fastapi.testclient import TestClient

from readily.demo import FORM_ID, seed
from readily.web import activity
from readily.web.activity import Activity
from readily.web.app import create_app
from readily.web.runs import NO_KEY


def started(tasks: Activity, id: str = "review:form", **more):
    return tasks.start(id, "Checking", "Checked", "form.pdf", "/reviews/form", "rows", **more)


def test_a_task_counts_as_it_goes_and_ends_as_done_with_issues_or_failed():
    tasks = Activity()
    task = started(tasks)
    task.total = 3
    task.step()
    assert tasks.tasks() == [
        {
            "id": "review:form",
            "doing": "Checking",
            "name": "form.pdf",
            "href": "/reviews/form",
            "unit": "rows",
            "state": "running",
            "done": 1,
            "total": 3,
            "note": "",
            "started": int(task.started * 1000),
        }
    ]

    task.step(failed=True)
    task.step()
    task.finish()
    (said,) = tasks.tasks()
    assert (said["state"], said["doing"], said["note"]) == ("issues", "Checked", "1 of 3 rows could not be done")  # it ran to its end, and not all of it worked

    clean = started(tasks)  # the same work started again takes the place of its last run
    clean.finish()
    assert [(said["state"], said["note"]) for said in tasks.tasks()] == [("done", "")]

    started(tasks).stop("the model key has reached its usage limit")
    (said,) = tasks.tasks()
    assert (said["state"], said["doing"], said["note"]) == ("failed", "Checking", "the model key has reached its usage limit")  # it never got to "Checked"


def test_work_that_counts_itself_is_asked_while_it_runs_and_its_last_count_is_kept():
    counted = {"done": 2, "total": 9}
    tasks = Activity()
    task = started(tasks, id="reading:guide", watch=lambda: (counted["done"], counted["total"]))
    assert (tasks.tasks()[0]["done"], tasks.tasks()[0]["total"]) == (2, 9)
    counted["done"] = 9
    task.finish(failed=0)
    counted["done"] = 0  # the reader has gone; what it counted has not
    assert (tasks.tasks()[0]["done"], tasks.tasks()[0]["state"]) == (9, "done")


def test_running_work_is_listed_first_and_ended_work_is_dropped_once_it_is_old(monkeypatch):
    tasks = Activity()
    old = started(tasks, id="review:old")
    old.finish()
    started(tasks, id="review:ended").finish()
    started(tasks, id="review:running")
    assert tasks.tasks()[0]["id"] == "review:running"
    old.ended = time.time() - activity.KEPT - 1
    assert {said["id"] for said in tasks.tasks()} == {"review:running", "review:ended"}


def waited(client: TestClient, state: str) -> dict:
    for _ in range(100):
        tasks = client.get("/activity").json()["tasks"]
        if tasks and tasks[0]["state"] == state:
            return tasks[0]
        time.sleep(0.02)
    raise AssertionError(f"no task reached {state!r}: {tasks}")


def test_a_review_and_a_reading_say_how_they_went_at_one_address(store, library, tmp_path):
    seed(store, library)
    client = TestClient(create_app(store, data=tmp_path, review=lambda document_id: RecordingReview(), reader=SentenceReader), follow_redirects=False)
    assert client.get("/activity").json() == {"tasks": []}
    page = client.get("/").text
    assert '<aside id="activity"' in page and "fetch('/activity')" in client.get("/static/tray.js").text  # every page carries the tray, and the tray asks here

    client.post(f"/reviews/{FORM_ID}/run")
    checked = waited(client, "done")
    assert (checked["id"], checked["doing"], checked["name"], checked["href"]) == (f"review:{FORM_ID}", "Checked", "Demo hospice form (APL 99-001)", f"/reviews/{FORM_ID}")
    assert (checked["done"], checked["total"], checked["unit"]) == (1, 1, "rows")  # the one row that had no finding

    where = upload(client, "ecm.pdf", guide_pdf())
    read(client, where)
    reading = next(task for task in client.get("/activity").json()["tasks"] if task["id"].startswith("reading:"))
    assert (reading["state"], reading["doing"], reading["href"], reading["unit"]) == ("done", "Read", where, "passages")


def test_work_that_cannot_start_is_listed_as_failed_with_the_reason(store, library, tmp_path):
    seed(store, library)
    client = TestClient(create_app(store, data=tmp_path, review=no_key), follow_redirects=False)
    client.post(f"/reviews/{FORM_ID}/run")
    failed = waited(client, "failed")
    assert failed["note"] == NO_KEY and failed["doing"] == "Checking"
