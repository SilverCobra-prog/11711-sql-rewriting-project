SELECT
	Semaphore.id AS semaphore,
	Route.id AS route,
	SwitchPosition.id AS swP,
	Switch.id AS sw,
	SwitchPosition.position AS position,
	Switch.currentPosition AS currentPosition
FROM Route
INNER JOIN SwitchPosition
ON Route.id = SwitchPosition.route
INNER JOIN Switch
ON SwitchPosition.target = Switch.id
INNER JOIN Semaphore
ON Route.entry = Semaphore.id
WHERE Route.active = 1
	AND Switch.currentPosition != SwitchPosition.position
	AND Semaphore.signal = 2;
