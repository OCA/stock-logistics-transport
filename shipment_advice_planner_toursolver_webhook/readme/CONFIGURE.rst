On the TourSolver backend, enable in the *Webhook* tab the processes whose
events must be pushed by TourSolver. Each one has its own URL, to register into
the matching field of TourSolver (Settings / Webhooks):

* *Automatic Export Webhook*: "Webhook for automatic export". The results of
  the optimizations requested by Odoo are pushed (``sendResultToWebhook``
  option, *Tours* format) instead of being polled;
* *Manual Export Webhook*: "Webhook for manual export". The simulations
  modified then exported from the TourSolver UI;
* *Fulfillment Webhook*: "Webhook for visit fulfillment". The progress of the
  visits made with the TourSolver mobile application.

A call to the URL of a disabled process is rejected, and an event whose type
doesn't match the URL it has been sent to is ignored.

TourSolver doesn't sign its webhook calls: the secret part of the URLs is their
only authentication. Keep it secret and use *Generate new URLs* if it has been
disclosed (the new URLs must then be registered into TourSolver). Restricting
the ``/toursolver/webhook`` route to the IP ranges of TourSolver is up to the
reverse proxy.

The processed events are deleted after the retention defined on the backend
(30 days by default, 0 to keep them). Failed and pending events are never
deleted.

The events are processed in the ``root.toursolver_webhook`` queue job channel.
Give it a capacity of 1 in the queue job runner configuration to process the
events of a simulation one after the other.

The webhook routes don't depend on a session: on a server hosting several
databases, configure ``dbfilter`` so that the routes resolve to the right one.
Parameters can be added to the URLs registered into TourSolver if the routing
needs them: they are ignored by Odoo.
