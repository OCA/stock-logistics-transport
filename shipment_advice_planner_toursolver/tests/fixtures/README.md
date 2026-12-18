# TourSolver API fixtures

Responses of the TourSolver API used by the tests, which patch the `_api_*` methods of
`toursolver.backend` to return them:

| Fixture                      | Service                                |
| ---------------------------- | -------------------------------------- |
| `optimize_result.json`       | `optimize`                             |
| `optimize_result_error.json` | `optimize` without orders              |
| `status_result.json`         | `status` of a terminated optimization  |
| `tours_result.json`          | `toursResult`                          |
| `operational_order.json`     | an `OperationalOrder` of `fulfillment` |

The tests adapt them to the data of the test: `_fake_tours_result` replaces the visits
of the tour of `tours_result.json` by visits of the orders of the task, and keeps the
other stops (start, reload, end) and the statistics of the tour. Their content can
therefore change without breaking the tests.

## Refresh the fixtures

The fixtures, except `operational_order.json`, are recorded by the tests calling the
real API:

```shell
TOURSOLVER_API_KEY=<key> TOURSOLVER_RECORD_FIXTURES=1 \
    odoo -d <db> --test-enable --stop-after-init \
    --test-tags toursolver_live/shipment_advice_planner_toursolver
```

Without `TOURSOLVER_RECORD_FIXTURES`, these tests only check that the integration works
with the real API. They are never run otherwise.

To avoid being throttled by TourSolver, the calls are spaced by
`TOURSOLVER_CALL_INTERVAL` seconds (default 3) and the status is polled every
`TOURSOLVER_POLL_INTERVAL` seconds (default 10), once the optimization duration has
elapsed. Throttled calls (HTTP 429/503) are retried after the `Retry-After` delay.

`operational_order.json` is built from a fulfillment event received by webhook.
