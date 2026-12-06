# Recover Oracle Builder work

**Waiting for Oracle Builder** means the service could not accept a request. The
worker has released the job. Committed checkpoints remain available, and the
outage does not consume the ordinary retry budget.

Pelagia polls readiness while waiting work exists. Once Oracle Builder is ready,
those jobs become eligible again. Paused, cancelled and archived work stays under
your control. Invalid inputs, rejected model requests and model fingerprint
mismatches remain ordinary processing failures.

**Retry Oracle Builder jobs** reschedules eligible Oracle failures across the
current project, including failures hidden by the current filter or result page.
The confirmation shows the count. It does not restart running jobs or unrelated
failures. Previously exhausted Oracle failures require this manual action.

Make sure Oracle Builder is running before retrying. If it is still unavailable,
workers return the jobs to dependency wait. Projects must be open for processing;
use **Revert to Processing** before starting more work in a finalized project.

Worker counts cover the server. Job counts and recovery actions cover the current
project. **API connected** confirms the UI can reach Pelagia, and does not claim
that Oracle Builder is ready.

Optional model evidence has its own ML job. **ROIs complete** means imagery
processing is finished and the ROIs can be reviewed, even when ML is still
waiting. Open the parent job's **Open ML job** action to see its progress.
Oracle-based ROI refinement still needs the service before ROIs can finish.
