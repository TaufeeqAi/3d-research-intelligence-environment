# The API answers with errors

**Alerts:** `ApiErrorsFast` (critical), `ApiErrorsSlow` (warning)

## What it means

The API answers too many requests with a server error (status 5xx). `ApiErrorsFast`: more than 7.2% in the last hour, which uses up the month's error allowance in two days. `ApiErrorsSlow`: more than 3% for hours.

## What people notice

Pages say that something could not be loaded, or an action ends with an error message.

## Check

1. Is another alert firing, such as `DependencyDown` or `DatabasePoolExhausted`? Then start there.
2. On the [API dashboard](../observability.md#dashboards), look at "Failing routes": one route or all of them?
3. Follow the alert's traces link. Open a trace, then its logs. The field `exception` names the type of the error and the place in the code.
4. Did it start with a release? Compare the time with the last deployment.

## Fix

- After a release: go back to the previous version. Find the cause later.
- One route only: the rest of the service is fine. Decide whether it can wait for a fix.
- All routes: ask for readiness (`curl -s http://127.0.0.1:8000/api/v1/health/ready`) and follow [A dependency is down](dependency-down.md).

The alert ends within minutes of the last error.

## Escalate

To the developer on call when going back did not help, or after 30 minutes without a cause.
