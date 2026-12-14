## Teams

A team manages either cargo or passenger vehicles. Open the team from the dashboard.
Its trip kanban shows only the stages of that operation: cargo includes Loaded, and
passenger includes Boarded.

## Vehicles

1. Go to TMS application.
2. Go to Master Data > Vehicles in the menu.
3. Create a new vehicle with the desired model (required).
4. In the TMS page select the operation type (Cargo/Passenger).
5. Type the capacity of the vehicle.

## Drivers

1. Go to TMS application.
2. Go to Master Data > Drivers in the menu.
3. Create a new driver.

## Locations

1. Go to TMS application.
2. Go to Master Data > Locations in the menu.
3. Create a new location.

## Orders

1. Go to TMS application.
2. Create a new trip from the dashboard.
3. Select a driver, a vehicle, an origin location and a destination location.
4. In the planning page select the start date, the duration and the scheduled end.
5. Once confirmed, click 'START' button to start the trip.
6. Once the trip is completed, click 'END' button to end the trip.

## Cargo and capacity

1. Open a cargo trip and assign a vehicle that manages cargo.
2. On the Cargo page, add the lines. Weight and volume totals sit next to the
   configured units. Available capacity is the vehicle limit minus what is allocated.
   A trailer coupled on the Convoy page is included in that limit.
3. Load the cargo, then start the trip. A trip whose cargo is all on hold can start
   before the Loaded stage. A passenger trip starts without cargo.

## Convoy

1. Open the trip and go to the Convoy page.
2. Add the coupled vehicles and set each role.
3. Drop a trailer at a location when it leaves the convoy.

## Odometer

1. On Trip Tracking, set the start and end odometer.
2. The same readings appear on the vehicle odometer log and under Operations > Odometers.

## Planning

A vehicle and a driver cannot be planned on two trips whose times overlap. A driver who
is already out on a trip cannot start another one. When the trip ends, the driver
returns to base if no other trip is still running.

## Chatter

A change of the trip stage is logged on the trip chatter.
A change of the cargo state is logged on the cargo chatter.
