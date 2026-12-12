-- Run: psql -d <db> -f tests/test_star_rating.sql    Prints every case; the last column must be 'ok'.
select mesh, spc, wind, dmg, expected, storm.star_rating(mesh, spc, wind, dmg) as got,
       case when storm.star_rating(mesh, spc, wind, dmg) = expected then 'ok' else 'FAIL' end as result
from (values
 (null::numeric, null::numeric, null::int, false, 0),
 (0.75, null, null, false, 1), (1.0, null, null, false, 2), (1.5, null, null, false, 3), (2.0, null, null, false, 4),
 (2.5, null, null, false, 4),   -- radar-only cap at 4
 (4.91, 2.5, null, false, 5),   -- MESH over-read, but a verified 2.5" report -> 5
 (2.0, 1.0, null, false, 3),    -- MESH 2.0 but report only 1.0 -> effective 1.5
 (null, 1.75, null, false, 3),  -- report only
 (null, null, 60, false, 1), (null, null, 70, false, 2), (null, null, 80, false, 3), (null, null, 95, false, 4),
 (null, null, null, true, 1),   -- wind damage, no speed
 (1.5, null, 65, false, 4),     -- hail 3 + wind 2 -> +1
 (2.5, 2.5, 80, false, 5),      -- capped at 5
 (0.75, null, 60, false, 1)     -- both 1 star: no combo bonus
) t(mesh, spc, wind, dmg, expected);
