This module processes the TourSolver tasks of the shipment planner in queue
jobs instead of the scheduled action: the optimization request is sent as soon
as the planning is launched. The job checking its status is planned at the
end of the optimization duration configured on the backend, plus 5 seconds
for the network latency (TourSolver can't have finished before), then the
status is checked every 5 seconds until the result can be read. The user is
notified when the shipment advices are created or when the task fails.

When the optimization results are pushed to a webhook (see
``shipment_advice_planner_toursolver_webhook``), the status is only checked
every minute, as a fallback: the jobs do nothing once the result has been
received by the webhook.

When TourSolver throttles the calls (HTTP 429), is unavailable (HTTP 503) or
doesn't answer in time, the job is retried later instead of putting the task
in error: after the delay given by TourSolver in the ``Retry-After`` header if
any, otherwise according to the retry pattern of the job function (30 seconds,
then 1 minute, then 5 minutes, up to 10 retries).
