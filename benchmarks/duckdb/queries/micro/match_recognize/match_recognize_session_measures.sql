SELECT bit_xor(hash(COLUMNS(*))) FROM (
FROM delivery_event_stream match_recognize (
    partition by client_id, item_id
    order by occurred_at
    measures
    view_event.id as view_event_id,
    last(stage_event.id) as last_stage_event_id,
    first(view_event.session_id) as session_id,
    first(view_event.batch_id) as batch_id,
    first(occurred_at) as item_viewed_at,
    first(stage_event.occurred_at) as first_staged_at,
    last(stage_event.occurred_at) as last_staged_at,
    first((view_event.attributes ->> 'is_prefetched')::bigint)::boolean
        as view_is_prefetched,
    replace(first(view_event.action_type), 'opened_from_', '') as view_surface,
    count(case when engage_event.action_type = 'played_bundle' then 1 end) as bundle_demo_plays,
    count(case when engage_event.action_type = 'played_demo' then 1 end) as demo_plays,
    count(case when engage_event.action_type = 'viewed_specs' then 1 end) as spec_views,
    count(case when engage_event.action_type = 'viewed_overview' then 1 end) as overview_views,
    count(case when engage_event.action_type = 'viewed_publisher' then 1 end) as publisher_views,
    count(case when engage_event.action_type = 'viewed_facets' then 1 end) as facet_views,
    count(case when engage_event.action_type = 'viewed_bundle' then 1 end) as bundle_views,
    count(case when engage_event.action_type = 'clicked_link' then 1 end) as link_clicks,
    count(case when engage_event.action_type = 'viewed_availability' then 1 end) as availability_views,
    count(case when engage_event.action_type = 'opened_availability' then 1 end) as availability_opens,
    count(case when engage_event.action_type = 'viewed_demo' then 1 end) as demo_section_views,
    count(engage_event.id) as total_engagement_count,
    list_filter(
        array_agg(
            case
                when
                    engage_event.action_type = 'played_demo'
                    then {
                        'id': engage_event.attributes ->> 'demo_id',
                        'variant': engage_event.attributes ->> 'demo_variant'
                    }
            end
            order by engage_event.occurred_at
        ),
        lambda x: x is not null
    ) as demos_played,
    count(stage_event.id) as stage_count,
    first(stage_event.attributes ->> 'stage_action') as first_stage_action,
    last(stage_event.attributes ->> 'stage_action') as last_stage_action,
    array_agg(stage_event.attributes ->> 'stage_action'
        order by stage_event.occurred_at) as all_stage_actions,
    array_agg(stage_event.id
        order by stage_event.occurred_at) as all_stage_event_ids,
    last(stage_event.attributes ->> 'stage_channel') as stage_channel,
    last((stage_event.attributes ->> 'is_prefetched')::bigint)::boolean as stage_is_prefetched,
    last((stage_event.attributes ->> 'is_cache_hit')::bigint)::boolean as is_cache_hit,
    last((stage_event.attributes ->> 'matched_terms')::double) as matched_terms,
    last((stage_event.attributes ->> 'matched_facets')::double) as matched_facets,
    last((stage_event.attributes ->> 'assets_rendered')::double) as assets_rendered,
    last((stage_event.attributes ->> 'assets_available')::double) as assets_available,
    last((stage_event.attributes ->> 'assets_expanded')::double)
        as assets_expanded,
    last((stage_event.attributes ->> 'pct_assets_rendered')::double) as pct_assets_rendered,
    last((stage_event.attributes ->> 'related_items')::double) as related_items,
    last((stage_event.attributes ->> 'same_edge_region')::bigint)::boolean
        as same_edge_region,
    last((stage_event.attributes ->> 'origin_distance_meters')::double)
        as origin_distance_meters,
    last((stage_event.attributes ->> 'origin_is_failover')::bigint)::boolean as origin_is_failover,
    last((stage_event.attributes ->> 'origin_has_fallback')::bigint)::boolean as origin_has_fallback,
    last((stage_event.attributes ->> 'origin_on_fallback')::bigint)::boolean
        as origin_on_fallback,
    last(stage_event.attributes ->> 'origin_fallback_zone') as origin_fallback_zone,
    last(stage_event.attributes ->> 'origin_fallback_zone_geo') as origin_fallback_zone_geo,
    last((stage_event.attributes ->> 'distance_to_fallback_meters')::double)
        as distance_to_fallback_meters,
    last((stage_event.attributes ->> 'edge_is_failover')::bigint)::boolean as edge_is_failover,
    last((stage_event.attributes ->> 'edge_has_fallback')::bigint)::boolean
        as edge_has_fallback,
    last(stage_event.attributes ->> 'edge_fallback_zone') as edge_fallback_zone,
    last(stage_event.attributes ->> 'edge_fallback_zone_geo')
        as edge_fallback_zone_geo,
    last(stage_event.attributes -> 'source_attributes') as source_attributes,
    last((stage_event.attributes ->> 'times_placeholder_shown')::double)
        as times_placeholder_shown,
    last((stage_event.attributes ->> 'time_on_placeholder_seconds')::double)
        as time_on_placeholder_seconds,
    first(stage_event.ms_since_open) as first_stage_ms_since_open,
    last(stage_event.ms_since_open) as last_stage_ms_since_open,
    last(suppress_event.id) as last_suppress_event_id,
    first(suppress_event.occurred_at) as first_suppressed_at,
    last(suppress_event.occurred_at) as last_suppressed_at,
    count(suppress_event.id) as suppress_count,
    first(suppress_event.ms_since_open) as first_suppress_ms_since_open,
    last(suppress_event.ms_since_open) as last_suppress_ms_since_open,
    last(escalate_event.id) as last_escalate_event_id,
    first(escalate_event.occurred_at) as first_escalated_at,
    last(escalate_event.occurred_at) as last_escalated_at,
    count(escalate_event.id) as escalate_count,
    last(escalate_event.attributes ->> 'source') as escalate_source,
    last(escalate_event.attributes ->> 'reason') as escalate_reason,
    last((escalate_event.attributes ->> 'has_note')::bigint)::boolean as escalate_has_note,
    last(escalate_event.attributes ->> 'artifact_kind') as escalate_artifact_kind,
    first(escalate_event.ms_since_open) as first_escalate_ms_since_open,
    last(escalate_event.ms_since_open) as last_escalate_ms_since_open,
    case
        when count(stage_event.id) > 0 and count(suppress_event.id) = 0 and count(escalate_event.id) = 0 then 'STAGE'
        when count(suppress_event.id) > 0 and count(escalate_event.id) = 0 and count(stage_event.id) = 0 then 'SUPPRESS'
        when count(escalate_event.id) > 0 and count(suppress_event.id) = 0 and count(stage_event.id) = 0 then 'ESCALATE'
        when count(suppress_event.id) > 0 and count(escalate_event.id) > 0 then 'ESCALATE_AND_SUPPRESS'
        when count(stage_event.id) > 0 and count(suppress_event.id) > 0 then 'STAGE_AND_SUPPRESS'
        when count(stage_event.id) > 0 and count(escalate_event.id) > 0 then 'STAGE_AND_ESCALATE'
        else 'NO_ACTION'
    end as session_end_action
    one row per match
    after match skip past last row
    pattern (view_event engage_event* (stage_event | suppress_event | escalate_event)*)
    define
    view_event as action_type in (
        'opened_from_search',
        'opened_from_browse',
        'opened_from_recommendation',
        'opened_from_collection',
        'opened_from_email',
        'opened_from_deeplink'
    ),
    stage_event as action_type = 'staged_item',
    suppress_event as action_type = 'suppressed_item',
    escalate_event as action_type = 'escalated_item',
    engage_event as action_type not in (
        'opened_from_search',
        'opened_from_browse',
        'opened_from_recommendation',
        'opened_from_collection',
        'opened_from_email',
        'opened_from_deeplink',
        'staged_item',
        'suppressed_item',
        'escalated_item'
    )
)
);
