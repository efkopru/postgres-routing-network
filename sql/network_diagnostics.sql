-- Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
-- SPDX-License-Identifier: BSD-2-Clause
-- Read-only checks. Components describe undirected connectivity and cannot
-- prove directed reachability, legal turns or correct grade separation.
SELECT routing.require_current_network();
SELECT count(*) AS edges,count(*) FILTER (WHERE cost < 0 AND reverse_cost < 0) AS closed_edges,
       count(*) FILTER (WHERE (cost < 0) <> (reverse_cost < 0)) AS one_way_edges,
       sum(length_m) AS total_input_length_m FROM routing.edges;
SELECT component,count(*) AS vertex_count FROM pgr_connectedComponents(
    'SELECT id,source,target,cost,reverse_cost FROM routing.edges ORDER BY id')
GROUP BY component ORDER BY vertex_count DESC,component;
SELECT v.id,ST_AsText(v.geom) AS endpoint,count(e.id) AS incident_edge_count
FROM routing.vertices v LEFT JOIN routing.edges e ON e.source=v.id OR e.target=v.id
GROUP BY v.id,v.geom HAVING count(e.id)=1 ORDER BY v.id;
