This module receives the events pushed by TourSolver to its webhooks, one
per process, enabled independently:

* automatic export (``OPTIMIZATION_RESULT_AUTO``) and manual export
  (``OPTIMIZATION_RESULT_MANUAL``): the result of an optimization, or a
  simulation modified then pushed from the TourSolver UI. It is processed
  exactly as a polled result: the tours, visits and shipment advices are
  updated, after the consistency check of the simulation;
* fulfillment (``FULFILLMENT``): the progress of a visit made with the
  TourSolver mobile application. The fulfillment status of the visit is
  updated. An older status than the one already known is ignored.

When the automatic export webhook is enabled on a backend, the optimization
requests ask TourSolver to send their result to the webhook
(``sendResultToWebhook`` option): the result is then expected from the
webhook rather than polled.

The events are stored then processed in a queue job, so that TourSolver gets
an immediate answer and a failed event can be inspected and processed again.
