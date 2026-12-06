# Production targets and results

## Desired processing

In **Process → Presets**, choose a project's **Production target**. It pins one
immutable preset revision. Process readiness and the Status asset table compare
recorded processing with that recipe. Saving a newer revision asks whether to
update the target or keep the existing pin.

The Run basket defaults to the pin. Preview and confirm the selected population
to queue work. Choosing another revision explicitly can run an alternative recipe
without changing the project target. Queued runs keep their captured revision.

## Preferred completed results

An asset's preferred **Production result** is a completed generation selected by
a project manager. Review's Production filter shows these results; Retained
shows the completed history, including alternatives. Selecting a desired target
does not automatically promote a completed result or replace earlier outputs.

Queue priority controls when work runs. It is separate from both the desired
recipe and the preferred completed generation.
