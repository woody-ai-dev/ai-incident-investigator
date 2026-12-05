# Investigate a payment timeout

## When to use

Use this runbook when incident-era order-service logs contain the explicit
simulated payment-timeout marker, or when the investigation contains
incident-era HTTP 504 counter observations.

Scope: the local demo environment.

## What to inspect

1. Confirm the service, environment, and requested incident window.
2. Inspect timeout log records inside that window.
3. Record any available order or request identifiers.
4. Distinguish explicitly simulated timeouts from unexplained failures.
5. Inspect available request-duration observations and timeout configuration.
6. Check whether deployment or lifecycle records overlap the incident window.
7. List observations missing from this export and recorded collection limitations.
   Distinguish them from explicit reports that a source was unavailable.
   Preserve the source and time scope of any reported unavailability.

## Evidence boundaries

A cumulative HTTP 504 counter is not the number of failures inside
the requested window.

Successful Prometheus evaluation values do not prove successful orders
or uninterrupted availability.

A current Actuator health snapshot does not establish historical health.

A timeout alone does not identify the failing dependency or prove
that a payment was not processed.

The local demo implementation includes a payment-gateway simulator.
A log marked simulated identifies the recorded event, not the incident-era
gateway implementation or active failure-mode settings.
Those settings remain unverified unless separate, timestamped configuration
observations are supplied for the incident.
A simulated timeout does not establish external-provider contact or failure.

## Suggested next checks

For the local demo, inspect the configured failure mode and correlate
the timeout with the matching order log records.

## Operational limits

Do not automatically retry a payment, change a timeout, restart a service,
or claim that a suggested check has already been executed.

## Expected investigation output

Describe the supplied observations, cite their telemetry evidence, and state
which additional observations are needed to distinguish possible causes.
