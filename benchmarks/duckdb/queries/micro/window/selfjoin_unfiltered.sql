SELECT rand, count(rand) OVER (PARTITION BY rand) as reps 
FROM ints
