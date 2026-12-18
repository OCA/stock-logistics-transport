Before configuring this module, you must configure your account and your
resources on the TourSolver website. Then you should be able to get your API
key and paste it in the default backend. You can access the backends under the
TourSolver menu of the inventory settings.

The second step is to create the resources. You can add the properties you want
TourSolver to use in its calculation of the best route. To export the tours to
the TourSolver mobile application, the ``mobileLogin`` property of each
resource must be defined.

For advanced planning, you can define your customer delivery windows. They are
considered in the TourSolver calculation.

On the backend, you can also configure:

* the advanced settings of the TourSolver engine, one per line (e.g.
  ``BalancingValue=WORKTIME``). They override the ones defined into the
  TourSolver UI;
* whether an export to the mobile application replaces the tours already
  exported (*Replace Existing Operational Planning*);
* the number of days around today for which the fulfillment of the visits is
  synchronized (*Fulfillment Synchronization Window*).

The *Synchronize toursolver fulfillment* scheduled action is inactive by
default: activate it to follow the progress of the visits made with the mobile
application.

For more details about the properties you can use, please consult the
`TourSolver documentation <https://mygeoconcept.com/doc/6cc656Uv7gARvG6T/ts-cloud-doc/docs/en/toursolver-cloud-book/>`_.
