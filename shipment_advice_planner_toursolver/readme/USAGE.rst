**Planning**

In the shipment advice planner, select the TourSolver planning method: a
TourSolver task per warehouse is created for the pickings to plan. The task is
processed by a scheduled action (or by queue jobs with
``shipment_advice_planner_toursolver_queue_job``). Once the result is
available, a shipment advice is created for each tour.

The simulation, its tours and visits are available under the TourSolver menu.
The *Visits* smart button of a picking shows its visits: planned time,
position in the tour and fulfillment. A picking is usually delivered by one
visit, but it may be planned in several tours (e.g. planned again or delivered
in several times).

**Changing a planned shipment advice**

From a shipment advice planned by TourSolver, you can:

* *Optimize with TourSolver*: optimize the shipment advice again, with its
  current pickings;
* *Send to TourSolver*: send the pickings added to the shipment advice to the
  simulation (``addVisits``). A picking of a partner already visited by the
  tour is added to the existing visit. Otherwise a new order is added to the
  simulation: it must be planned into the TourSolver UI, then the simulation
  pushed to Odoo or synchronized with *Sync from TourSolver*;
* *Sync from TourSolver*: read the simulation again, for instance after it has
  been modified into the TourSolver UI;
* *Export to Mobile App*: export the tours of the task to the TourSolver
  mobile application.

When a picking is removed from the shipment advice and its stop doesn't have
any other picking, a warning asks you to either remove the stop from the tour
into the TourSolver UI and push the simulation to Odoo, or to optimize the
shipment advice again. Don't forget to export the tours again if they have
already been sent to the mobile application.

**Fulfillment**

The fulfillment status of the visits is synchronized by the dedicated
scheduled action or, with ``shipment_advice_planner_toursolver_webhook``,
pushed by TourSolver. A fulfillment is matched to its visit by the order id
(the partner and the operation) and the simulation; for a simulation unknown
by Odoo (e.g. optimized again into the TourSolver UI), by the order id and the
planned time of the visit. The pickings are not modified: implement
``toursolver.visit._on_fulfillment_updated`` to apply the
fulfillment to your process.
