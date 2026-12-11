"""The names of the background jobs, the queue each goes to, and where the queues are.

The API sends a job by its name and never imports the code that carries it out
(docs/TDD.md, section 3), so the names live here, where both can read them.

There are three queues because there are three kinds of work. A connection test is
short and has a person waiting for it. A graph build is long and holds a whole
store in memory. A run is longer still, waits on models, and is the
only work that is given their settings. Each has its own workers, so that
builds never leave a test waiting and a run never holds up a build
(docs/platform/P3.md, docs/platform/P5.md).
"""

from __future__ import annotations

QUEUE_URL_ENV = "GTF_QUEUE_URL"

# Carries one argument: the id of a queued row of `connection_tests`.
TEST_CONNECTION = "gtf.test_connection"
# Carries one argument: the id of a queued row of `graph_builds`.
BUILD_GRAPH = "gtf.build_graph"
# Removes the graph files of every deleted connection recorded in `store_removals`.
# Its argument, the id of the connection just deleted, is only for the log.
REMOVE_STORES = "gtf.remove_stores"

# Carries one argument: the id of a row of `runs` to carry out, or to carry on.
RUN_TASKS = "gtf.run_tasks"

# Carries one argument: the id of a row of `evaluations` to carry out, or to carry on.
EVALUATE = "gtf.evaluate"

# Carries one argument: the id of a queued row of `task_edits` to check.
CHECK_EDIT = "gtf.check_edit"

# Carries one argument: the id of a queued row of `data_checks`: see whether tasks still return their results.
CHECK_DATA = "gtf.check_data"

# Lists again what each provider offers, for an owner who asked. Its argument is ignored: it is about no record.
REFRESH_MODELS = "gtf.refresh_models"

# Carries one argument: the id of a row of `email_links`: decide what to send, and send it.
SEND_EMAIL_LINK = "gtf.send_email_link"

# Celery's own default queue, for short jobs; the builder's; and the runner's.
SHORT_QUEUE, BUILD_QUEUE, RUN_QUEUE = "celery", "builds", "runs"

QUEUES = {
    TEST_CONNECTION: SHORT_QUEUE,
    # Short, and someone is waiting for the mail. Only the short-jobs worker is given the mail server's password.
    SEND_EMAIL_LINK: SHORT_QUEUE,
    BUILD_GRAPH: BUILD_QUEUE,
    REMOVE_STORES: BUILD_QUEUE,
    RUN_TASKS: RUN_QUEUE,
    # An evaluation asks models too, so it is the runner's: no other worker is given their settings.
    EVALUATE: RUN_QUEUE,
    # A check of tasks' data asks no model: it is the builder's, and does not wait behind a run.
    CHECK_DATA: BUILD_QUEUE,
    # An edit's last check asks the solver's model, so it is the runner's too.
    CHECK_EDIT: RUN_QUEUE,
    # The runner alone can ask the providers: only it is given their addresses and the key.
    REFRESH_MODELS: RUN_QUEUE,
}
