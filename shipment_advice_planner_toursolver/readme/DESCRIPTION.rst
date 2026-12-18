This module extends the shipment advice planner with a planning method based
on GEOCONCEPT TourSolver: the shipment advices are planned according to the
location of the customers, by computing the best routes for the available
resources.

The integration follows the TourSolver concepts:

* a **task** (``toursolver.task``) is an optimization job sent to the
  ``optimize`` service;
* its result is a **simulation** (``toursolver.simulation``) made of **tours**
  (``toursolver.tour``), one per resource and day, visiting **stops**
  (``toursolver.visit``). A visit groups the pickings of a partner for an
  operation (delivery or pickup);
* a shipment advice is created for each tour. Its pickings are sorted
  according to the visits order.

Odoo decides what is in a shipment advice, TourSolver decides in which order it
is delivered. Each time a simulation is received, it is checked against the
shipment advices: a simulation that doesn't match them is rejected and the
reason is displayed on the task and the shipment advice.
