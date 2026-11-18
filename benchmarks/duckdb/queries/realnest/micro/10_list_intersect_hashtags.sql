WITH A AS (
    SELECT rowid, data.text AS text, list_transform(data.entities.hashtags, x -> x.tag) AS hashtag_list from twitter)
SELECT left_.text, right_.text, len(list_intersect(left_.hashtag_list, right_.hashtag_list)) AS common_hashtags
FROM A left_, A right_
    WHERE common_hashtags > 0 AND left_.rowid < right_.rowid
    ORDER BY common_hashtags DESC;
