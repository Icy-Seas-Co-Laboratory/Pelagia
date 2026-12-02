# Retained payload verification and project archives

Project managers can run **Verify stored payloads** on a completed generation
in Review. `POST /v2/generations/{id}/verify-payloads` reads each distinct hot
object referenced by the generation's frozen inputs and published observations.
The report identifies absent objects and discrepancies between recorded and
observed byte lengths. SHA-256 values are observations of the fetched bytes.
Store addresses can use a deployment-specific digest algorithm.

The check accepts up to 1,000 inputs and 1,000 outputs, 4,000 distinct references,
and 128 MiB of declared object bytes. It is scoped to the authenticated project.
The reference inventory covers the retained refinement generation, with other
project data handled by future archive work.

The next archive checkpoint is a non-destructive writer with a complete,
versioned project manifest. It must account for source data, legacy and
versioned products, annotation history, telemetry, and all shared payload
references. Validate checksums and restore into a fresh isolated project before
considering an archive eligible for detachment. Project archive writing,
restoration, detachment, and shared-object reclamation remain pending.
