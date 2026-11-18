SELECT list_sort(
    array_agg(
        list_reduce(
            list_transform(Photon, lambda x: x.pt),
        lambda x, y, z: (x + y)^z)
        )
    ) AS List
FROM run2012B_singleMu
WHERE len(Photon) != 0;
