# Processing an asset

Start in **Processing steps** to see each registered asset and what is still
needed. A source is ready for Review after preprocessing, segmentation, and ROI
refinement have completed. ML evidence is optional and can be run later on the
refined ROI population.

Choose the project Production target in **Process → Presets**. It pins an exact
revision and asks before adopting a newer saved revision.

Select incomplete assets (or choose assets directly), then use the **Run
basket** to choose a preset revision. The preview explains which existing
products can be reused and which work will be queued. Submitting creates a
durable run; it does not overwrite earlier products.

For an asset with more than one completed generation, a project manager can set
one as its **Production** result. This affects the routine production scope,
not the retained history. Queue priority is separate from this choice.

The Status workspace is for watching work and acting on jobs. A missing or
unknown stage means Pelagia has no complete record for it; it is not assumed to
be complete.

The compact basket count shows its contents on hover or keyboard focus. Its
default revision is the project pin; choosing another revision explicitly does
not change that pin. Target comparison is bounded to the displayed asset page.
See [Production targets and results](production-results.md) for the distinction
between the desired recipe and preferred completed results.

## When work stops

**API connected** only confirms the UI can reach Pelagia. **Working** includes
jobs being started. **Needs attention** includes failed jobs and jobs that have
exhausted their retries, even when finished jobs are hidden. Inspect a job for
its full error and event history.

**Waiting for Oracle Builder** means the worker released the job after a service
outage. Automatic readiness polling resumes waiting work when the service
returns. Ordinary model/input errors use the normal retry budget.

Use **Retry Oracle Builder jobs** to reschedule recoverable Oracle failures across
the current project. Confirm the displayed count. This includes previously
exhausted Oracle failures, but excludes running, paused, cancelled and archived
jobs. If Oracle is still unavailable, work returns to dependency wait. See
[Oracle outage recovery](oracle-recovery.md) for the detailed behavior.
