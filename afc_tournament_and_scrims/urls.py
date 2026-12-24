from django.urls import path, include
from afc_tournament_and_scrims.waiver_views import (
    create_event_waiver,
    list_event_waivers,
    revoke_event_waiver,
)
from .views import *
from .views_checkin import (set_event_checkin, player_checkin, get_event_checkin_status, checkin_relegate_now)
from .views_room_release import release_room_details_to_waitlist
# Per-player WhatsApp delivery state for a match's room details, plus a resend that
# targets ONLY the failures. Consumed by EditMatchModal. See views_room_delivery.py.
from .views_room_delivery import match_room_delivery, resend_room_details
from .views_autoseed import auto_seed_now
from .views_discord_reminders import discord_reminders_view
# Public (display-only) sponsors of an event: logos + links every visitor sees, with no
# registration gate attached (owner 2026-08-05, backlog item 26). Deliberately separate from the
# afc_sponsors engagement system, which exists to gate registration. See views_public_sponsors.py.
from .views_public_sponsors import (
    add_event_public_sponsor,
    delete_event_public_sponsor,
    update_event_public_sponsor,
)
# Teams submit their own per-map results, organizers approve them (owner 2026-08-04,
# backlog item 6). Approval writes through the SAME function manual entry uses
# (result_writes.write_team_result_row), so an approved submission produces exactly the
# rows an organizer typing it by hand would produce. See views_team_submissions.py.
from .views_kill_feed import kill_stats
# Team-only results, the per-map switch (inbox #684, owner 2026-12-23). See views_team_only.py.
from .views_team_only import set_match_team_only
# Team results spreadsheet: sample, group template, preview, commit (inbox #684). See
# views_team_results_sheet.py; the format and rules live in team_results_sheet.py.
from .views_team_results_sheet import (
    team_sheet_commit,
    team_sheet_preview,
    team_sheet_sample,
    team_sheet_template,
)
from .views_team_submissions import (
    approve_team_map_submission,
    my_team_map_results,
    open_team_map_results,
    reject_team_map_submission,
    submit_team_map_result,
    team_map_result_queue,
)
# Paid-event registration payments (feature "paid-events", Phase 1): Stripe Checkout init/verify,
# the webhook backstop, and the admin escrow (list/release/refund). Kept in its own module so the
# money-handling code is isolated from the big views.py.
from .event_payments import (
    init_registration_payment,
    verify_registration_payment,
    stripe_webhook,
    admin_list_event_payments,
    admin_release_payment,
    admin_refund_payment,
)
# Event linking / qualification chains (feature "event-linking" P1, owner-approved 2026-06-12):
# per-stage top-N qualification into other events. Own module, same isolation rationale as
# event_payments. Spec: WEBSITE/tasks/event-linking-design.md.
from .event_links import (
    create_link,
    list_links,
    link_chain,
    public_inbound_links,
    public_structure_links,
    import_competitors,
    cancel_link,
    fire_link_view,
    decide,
)
# Team invitations to an event (owner backlog item 34, 2026-08-06): AFC or the organizer invites a
# named team, the team accepts or declines. Accepting replays the answer through
# views.register_for_event, so an invited team passes the identical gates. Own module, same
# isolation rationale as event_payments / event_links.
from .event_invites import (
    create_team_invitations,
    list_event_invitations,
    invitation_reach,
    cancel_team_invitation,
    list_my_team_invitations,
    accept_team_invitation,
    decline_team_invitation,
    # Campaign-level routes (owner 2026-08-08): bulk invitations are answered here because they
    # write no addressed row until somebody answers, and `close` ends an offer of any kind.
    accept_bulk_campaign,
    decline_bulk_campaign,
    close_invitation_campaign,
)
# Clash-Squad head-to-head brackets (bracket sub-project C): generate / read / report-result
# for knockout, double-elimination and league CS stages. Engine in head_to_head.py; the
# completed-bracket placements feed the existing leaderboard + rankings pipelines via the
# sub-project D bridge (head_to_head.write_placement_stats).
from .head_to_head_views import (
    generate_h2h_bracket,
    get_h2h_bracket,
    report_h2h_match_result,
    get_h2h_match_rosters,
    update_h2h_match,
)
# Clash Squad ROOM SETTINGS (owner 2026-08-12): the in-game custom-room configuration an
# organizer builds on AFC (rounds, map, store, economy, per-round areas, room ID + password)
# and players read before they play. Logic in cs_room.py, option lists in cs_room_catalogue.py.
from .cs_room_views import (
    cs_room_catalogue_view,
    delete_room_preset,
    room_presets,
    room_settings,
)
# Player-side Clash Squad result submission (owner 2026-08-12): the head-to-head counterpart of
# views_team_submissions.py, which only ever covered Battle Royale maps.
from .h2h_submissions import (
    approve_h2h_submission,
    list_h2h_submissions,
    reject_h2h_submission,
    submit_h2h_result,
)
# Roster Discord verification (owner 2026-06-13): per-player connected/in-server
# check consumed by the registration SPONSOR step's Discord join_group panel
# (frontend SponsorEngagementForm). Own module, same isolation rationale as
# event_payments / event_links.
from .roster_discord import roster_discord_status
# Seeding undo/redo + delete-and-reseed (owner 2026-06-15): admins AND organizers reorganise
# competitor placement after the initial seed. Own module, same isolation rationale as
# event_payments / event_links. Spec: WEBSITE/tasks/seeding-undo-redo-delete-reseed-plan.md.
from .seeding_management import (
    undo_seeding,
    reseed_into_groups,
    delete_group_managed,
    delete_stage_managed,
    move_team_between_groups,
    sync_entry_stage_seeding,
    # Manual seed/unseed (owner 2026-07-06): targeted single-competitor add + remove for stages/groups,
    # plus the solo-add siblings of add_teams_to_group/stage and the solo picker feed.
    remove_competitor_from_group,
    remove_competitor_from_stage,
    add_solo_players_to_group,
    add_solo_players_to_stage,
    list_registered_solo_players,
    list_registered_teams,
    seed_next_stage_by_standings,
)
# Branching advancement routing (feature #9, owner plan WEBSITE/tasks/advancement-routing-plan.md):
# run a stage's StageAdvancementRule rows to seed each rule's [from..to] finishers into a later
# stage. Own module (same isolation rationale as seeding_management / event_links). Additive - the
# legacy advance endpoints below are untouched and still serve rule-less stages.
from .advancement_routing import advance_stage_by_rules
from .views_event_graphic import event_stage_graphic
# EVENT OVERLAYS (owner 2026-07-02, studio v2): saved/named overlays (leaderboard-from-design +
# timer scene) with CRUD + the public config feed their STABLE links poll.
# Event MVP (owner 2026-07-02): criteria-arranged MVP compute + config save ("MVPs" tab).
# event_top_killers / event_player_board_graphic (owner 2026-07-05, complaints G+H): player-driven MVP
# + Top-killers boards (ranked players, combine-aware) - preview endpoints + a design-rendered PNG export.
from .views_mvp import (event_mvp, event_tie_breakers,
                        event_top_killers, event_player_board_graphic)
from .views_board import event_board, event_board_export, group_session
# Debugger-log backfill (owner 2026-07-02): post-hoc rich stats (deaths/knockdowns/headshots/
# revives/survival) from the 3D-room client's persisted debugger-*.log. See debugger_ingest.py.
from .debugger_ingest import debugger_backfill
# Game files upload (inbox #386 #396): many debugger + result files, read as games. See views_game_files.py.
from .views_game_files import game_files_read, game_files_games, game_files_result_text, game_files_debugger
# Game file archive (inbox #603 #611): every game file kept per map; see views_game_archive.py.
from .views_game_archive import (archive_check, archive_download, archive_files, archive_tree, archive_zip_download,
                                 archive_zip_status, archive_zips)
# Media audit/flags/opt-outs (owner 2026-07-02): broadcast-media hygiene. See views_media_audit.py.
from .views_media_audit import media_audit, media_flag, media_flag_resolve, media_image_check_clear, media_opt_out, media_upload
from .views_broadcast_kit import broadcast_kit_summary, broadcast_kit_download
from .views_overlays import (
    list_overlays, create_overlay, update_overlay,
    duplicate_overlay, delete_overlay, overlay_config,
    capture_config,
)
# Desktop AFC Capture FULL AUTO-UPDATE (owner 2026-07-05): the installed tray client polls
# capture/version/ on startup and updates itself from the published installer URL; an admin publishes a
# new release via capture/releases/. Own module (isolation rationale as views_capture_pending). This
# REPLACES the legacy file-based capture_version that used to live in views_overlays.py.
from .views_capture_update import capture_version, capture_releases
# Pending capture bucket (owner 2026-07-05, complaint D): when the desktop capture client has an EXTRA
# game and the operator picks "decide later", the raw upload is parked here; an admin/organizer resolves
# it (score as a new/replacement map) or discards it from the website. See views_capture_pending.py.
from .views_capture_pending import (
    list_pending_captures, resolve_pending_capture, discard_pending_capture,
)
from django.conf import settings
from django.conf.urls.static import static


urlpatterns = [
    # -- REQUIREMENT WAIVERS (owner 2026-08-26) --------------------------------------------------
    # An admin excuses ONE competitor from named requirements, with a reason and their name on it.
    # Same permission gate as add-teams-to-event and the invitation endpoints, because inviting a
    # team, force-adding one and excusing one are the same authority. Consumed by lib/waivers.ts.
    path("waivers/", create_event_waiver, name="create_event_waiver"),
    path("waivers/<int:waiver_id>/", revoke_event_waiver, name="revoke_event_waiver"),
    path("<int:event_id>/waivers/", list_event_waivers, name="list_event_waivers"),
    # path("admin/", admin.site.urls),
    # path('admin-login/', admin_login, name='admin_login'),
    # Render an event STAGE's standings onto a leaderboard design -> PNG (owner 2026-06-14).
    # Mounted under events/ -> GET events/<event_id>/stages/<stage_id>/graphic/.
    path('<int:event_id>/stages/<int:stage_id>/graphic/', event_stage_graphic,
         name='event_stage_graphic'),
    # ── Live OBS overlay + capture-client auth (owner 2026-07-01, live-leaderboard spec §2 + §4) ──
    # overlay/token: Bearer, event-admin/organizer - ensure/rotate the public READ key (?regenerate=1).
    # overlay/feed:  PUBLIC (?token=) - the design+standings feed the OBS Browser Source polls. Placed
    #                before nothing int-shaped, so its literal "overlay/feed/" can't collide with the
    #                "<int:event_id>/overlay/token/" pattern above/below. Views auto-imported via
    #                `from .views import *`.
    # upload/token:  Bearer, event-admin/organizer - create/rotate the revocable WRITE key the desktop
    #                capture client authenticates result uploads with (upload_team_match_result token path).
    # live/push:     upload-token only (?token= / X-Upload-Token) - the capture client's Tier-2 in-round
    #                LIVE push; stashes a provisional standings snapshot in Redis under
    #                overlay:live:<event>:<stage>:<group> (15s TTL) that overlay/feed serves when ?live=1.
    path('<int:event_id>/overlay/token/', ensure_overlay_token, name='ensure_overlay_token'),
    path('overlay/feed/', overlay_feed, name='overlay_feed'),
    path('<int:event_id>/upload/token/', ensure_upload_token, name='ensure_upload_token'),
    path('live/push/', live_push, name='live_push'),
    # capture/resolve: upload-token only - "paste key -> auto-fill" for the desktop app: returns the
    #                  token's event + stages/groups + the active one so the client fills them itself.
    path('capture/resolve/', capture_resolve, name='capture_resolve'),
    # capture/context: upload-token only - EXPECTED roster for the set stage/group (complaint F): the
    #                  teams due to play + each player's Free Fire UID/IGN + the group's maps, so the
    #                  desktop client can WARN when the data it captures doesn't match the set event/
    #                  stage. Read-only; ?stage=&group= optional. SHARED with complaint D (attribution).
    path('capture/context/', capture_context, name='capture_context'),
    # Pending capture bucket (complaint D): list/resolve/discard the "decide later" uploads for an event.
    # Gated like the other result endpoints (AFC event admin OR org can_upload_results). resolve re-runs
    # the SAME scoring path as a live upload. Consumed by the admin leaderboard editor PendingCapturesPanel.
    path('<int:event_id>/pending-captures/', list_pending_captures, name='list_pending_captures'),
    path('<int:event_id>/pending-captures/<int:pending_id>/resolve/', resolve_pending_capture,
         name='resolve_pending_capture'),
    path('<int:event_id>/pending-captures/<int:pending_id>/discard/', discard_pending_capture,
         name='discard_pending_capture'),
    # Desktop AFC Capture auto-update + config. Both PUBLIC (no secrets; the capture WRITE key stays
    # per-event). capture/version/ = latest release descriptor the installed client polls on startup
    # (views_capture_update.capture_version, DB-model backed). capture/config/ = tunable cadences.
    path('capture/version/', capture_version, name='capture_version'),
    path('capture/config/', capture_config, name='capture_config'),
    # Publish a new capture release (owner pastes the hosted installer URL). Bearer + super/head admin only.
    path('capture/releases/', capture_releases, name='capture_releases'),
    # broadcast control: which standings the "follow broadcast" overlay shows (group/stage/event/custom
    #                    cumulative). Set from the FE BroadcastControl; read by overlay_feed each poll.
    path('<int:event_id>/broadcast/', get_broadcast, name='get_broadcast'),
    path('<int:event_id>/broadcast/set/', set_broadcast, name='set_broadcast'),
    # EVENT OVERLAYS (owner 2026-07-02, studio v2): saved/named overlays. CRUD is gated like the
    # broadcast control; overlay/config is the PUBLIC poll (?token=&overlay=) behind every overlay's
    # STABLE /overlay/view/<token>/<id> link. See views_overlays.py.
    path('<int:event_id>/overlays/', list_overlays, name='list_overlays'),
    path('<int:event_id>/overlays/create/', create_overlay, name='create_overlay'),
    path('<int:event_id>/overlays/<int:overlay_id>/update/', update_overlay, name='update_overlay'),
    path('<int:event_id>/overlays/<int:overlay_id>/duplicate/', duplicate_overlay, name='duplicate_overlay'),
    path('<int:event_id>/overlays/<int:overlay_id>/delete/', delete_overlay, name='delete_overlay'),
    path('overlay/config/', overlay_config, name='overlay_config'),
    # Event MVP (owner 2026-07-02): GET computes with the saved config; POST saves {criteria, scope}
    # then returns the recomputed ranking. Consumed by the leaderboard "MVPs" tab. See views_mvp.py.
    path('<int:event_id>/mvp/', event_mvp, name='event_mvp'),
    # TOP-KILLERS (owner 2026-07-05, complaint H): players ranked by summed kills, same combine scope as
    # MVP. Preview source for the Top-killers design tab. See views_mvp.py.
    path('<int:event_id>/top-killers/', event_top_killers, name='event_top_killers'),
    # The leaderboard section's Stats view: every team and player number over a group, one map or any
    # chosen maps, the map in progress, and the CSV of the same (owner 2026-11-11, inbox #538 #539 #540).
    # Consumed by components/leaderboards/BoardStatsPanel.tsx. See views_board.py.
    path('<int:event_id>/board/', event_board, name='event_board'),
    path('<int:event_id>/board/export/', event_board_export, name='event_board_export'),
    # "That was the last map for now" (inbox #501): set on the Stats screen, read by AFC Capture and AFC LIVE
    # through capture/context `session`. See views_board.group_session.
    path('<int:event_id>/groups/<int:group_id>/session/', group_session, name='group_session'),
    # PLAYER-BOARD PNG export (owner 2026-07-05, complaints G+H #7): download the MVP or Top-killers board
    # rendered THROUGH a design (?kind=mvp|top_killers&design_id=&size=&group_ids=&stage_ids=). Like the
    # leaderboard export, but for player rows (esports_image renders as an image). See views_mvp.py.
    path('<int:event_id>/player-board-graphic/', event_player_board_graphic,
         name='event_player_board_graphic'),
    # Leaderboard tie-breakers (owner 2026-07-02): arranged criteria, apply-to-all|stage|group.
    path('<int:event_id>/tie-breakers/', event_tie_breakers, name='event_tie_breakers'),
    # Debugger-log backfill: dry-run parse + apply (round->match mapping). See debugger_ingest.py.
    path('<int:event_id>/debugger-backfill/', debugger_backfill, name='debugger_backfill'),
    path('<int:event_id>/game-files/read/', game_files_read, name='game_files_read'),
    path('<int:event_id>/game-files/games/', game_files_games, name='game_files_games'),
    path('<int:event_id>/game-files/result-text/', game_files_result_text, name='game_files_result_text'),
    path('<int:event_id>/game-files/debugger/', game_files_debugger, name='game_files_debugger'),
    path('<int:event_id>/archive/', archive_tree, name='archive_tree'),
    path('<int:event_id>/archive/files/', archive_files, name='archive_files'),
    path('<int:event_id>/archive/files/check/', archive_check, name='archive_check'),
    path('<int:event_id>/archive/files/<str:file_token>/download/', archive_download, name='archive_download'),
    path('<int:event_id>/archive/zips/', archive_zips, name='archive_zips'),
    path('<int:event_id>/archive/zips/<str:zip_id>/', archive_zip_status, name='archive_zip_status'),
    path('<int:event_id>/archive/zips/<str:zip_id>/download/', archive_zip_download, name='archive_zip_download'),
    # Media hygiene (owner 2026-07-02): audit + flag-and-notify + per-event logo/image opt-outs.
    path('<int:event_id>/media-audit/', media_audit, name='media_audit'),
    # Admin media upload (owner 2026-07-02): set a team's logo / a player's esport image in place.
    path('<int:event_id>/media-upload/', media_upload, name='media_upload'),
    # Broadcast Kit (owner 2026-07-03): download the FF PC client-side broadcast files, customized.
    path('<int:event_id>/broadcast-kit/', broadcast_kit_summary, name='broadcast_kit_summary'),
    path('<int:event_id>/broadcast-kit/download/', broadcast_kit_download, name='broadcast_kit_download'),
    path('<int:event_id>/media-image-check/clear/', media_image_check_clear, name='media_image_check_clear'),  # "this picture is fine" (2026-09-13)
    path('<int:event_id>/media-flags/', media_flag, name='media_flag'),
    path('<int:event_id>/media-flags/<int:flag_id>/resolve/', media_flag_resolve, name='media_flag_resolve'),
    path('<int:event_id>/media-opt-outs/', media_opt_out, name='media_opt_out'),
    path('create-event/', create_event, name='create_event'),
    path('edit-event/', edit_event, name='edit_event'),
    # Event duplication (feature "event-duplicate", 2026-06-10): clone an event's config +
    # stage/group structure into a fresh draft (NO results/registrations/teams/matches).
    # event_id in the path = the SOURCE event. Auth = AFC event admin OR org can_create_events
    # on the event's org. Consumed by the organizer + admin events lists' "Duplicate" action
    # (lib events.duplicateEvent). Full URL: events/<event_id>/duplicate-event/.
    path('<int:event_id>/duplicate-event/', duplicate_event, name='duplicate_event'),
    # Manual tournament-tier override / reset (head/super admin only); owner 2026-06-30.
    # Full URL: events/<event_id>/set-tier/. Consumed by the admin event detail page tier control.
    path('<int:event_id>/set-tier/', set_event_tier, name='set_event_tier'),

    # ── Event linking / qualification chains ── (events/<id>/links/... + events/links/<id>/...)
    path('<int:event_id>/links/create/', create_link, name='create_event_link'),      # POST
    path('<int:event_id>/links/', list_links, name='list_event_links'),               # GET
    path('<int:event_id>/links/chain/', link_chain, name='event_link_chain'),         # GET (P3 chain map)
    path('<int:event_id>/links/public/', public_inbound_links, name='public_inbound_links'),  # GET (public provenance)
    # Public, no-auth structure read (owner 2026-06-15): BOTH directions of an event's
    # qualification links (inbound feeders + outbound destinations, with slugs) for the public
    # tournament page's "Qualification Links" chips. See event_links.public_structure_links.
    path('<int:event_id>/links/structure/', public_structure_links, name='public_structure_links'),  # GET (public structure)
    # Event MERGE (owner 2026-06-12): bulk-enter every confirmed competitor of N same-type
    # source events into this one (e.g. the Dynasty Cup country events into one finals).
    path('<int:event_id>/import-competitors/', import_competitors, name='import_event_competitors'),  # POST
    path('links/<int:link_id>/fire/', fire_link_view, name='fire_event_link'),        # POST
    path('links/<int:link_id>/decide/', decide, name='decide_event_link'),            # POST
    path('links/<int:link_id>/', cancel_link, name='cancel_event_link'),              # DELETE

    # ── Clash-Squad head-to-head brackets (sub-project C) ──
    # Generate (admin/organizer, seed-ordered team_ids), public bracket read, and per-match
    # result entry. Full URLs: events/stages/<id>/bracket/... + events/h2h-matches/<id>/result/.
    path('stages/<int:stage_id>/bracket/generate/', generate_h2h_bracket, name='generate_h2h_bracket'),  # POST
    path('stages/<int:stage_id>/bracket/', get_h2h_bracket, name='get_h2h_bracket'),                     # GET (public)
    path('h2h-matches/<int:match_id>/result/', report_h2h_match_result, name='report_h2h_match_result'), # POST
    # Both teams' rosters for the per-player stat lines in the result dialog (owner 2026-08-12).
    path('h2h-matches/<int:match_id>/rosters/', get_h2h_match_rosters, name='get_h2h_match_rosters'),  # GET
    # Kick-off time + the live marker for one match (owner 2026-08-12).
    path('h2h-matches/<int:match_id>/', update_h2h_match, name='update_h2h_match'),  # PATCH

    # ── Player-side Clash Squad result submission (owner 2026-08-12) ──
    # A team sends its own set result; an organizer approves (which writes it) or rejects it.
    path('h2h-matches/<int:match_id>/submit-result/', submit_h2h_result, name='submit_h2h_result'),      # POST
    path('h2h-matches/<int:match_id>/submissions/', list_h2h_submissions, name='list_h2h_submissions'),  # GET
    path('h2h-submissions/<int:submission_id>/approve/', approve_h2h_submission, name='approve_h2h_submission'),  # POST
    path('h2h-submissions/<int:submission_id>/reject/', reject_h2h_submission, name='reject_h2h_submission'),     # POST

    # ── Clash Squad room settings (owner 2026-08-12) ──
    # The catalogue is static reference data and PUBLIC; a scope's settings are a public READ
    # (room ID/password hidden until published) with writes gated on can_edit_events.
    path('cs-room-catalogue/', cs_room_catalogue_view, name='cs_room_catalogue'),                # GET (public)
    path('cs-room-settings/<str:scope>/<int:object_id>/', room_settings, name='cs_room_settings'),  # GET/PUT/DELETE
    path('cs-room-presets/', room_presets, name='cs_room_presets'),                              # GET/POST
    path('cs-room-presets/<int:preset_id>/', delete_room_preset, name='delete_cs_room_preset'),  # DELETE

    # ── Paid-event registration payments (Stripe) ──
    path('init-registration-payment/', init_registration_payment, name='init_registration_payment'),
    path('verify-registration-payment/', verify_registration_payment, name='verify_registration_payment'),
    path('stripe-webhook/', stripe_webhook, name='stripe_event_webhook'),
    path('admin/event-payments/', admin_list_event_payments, name='admin_list_event_payments'),
    path('admin/event-payments/release/', admin_release_payment, name='admin_release_payment'),
    path('admin/event-payments/refund/', admin_refund_payment, name='admin_refund_payment'),
    # DEPRECATED / HIDDEN: like create-leaderboard-manually, this manual create path is
    # no longer used - leaderboards are created AUTOMATICALLY for every group at event
    # setup (create_event + edit_event sync). Its only FE caller, UpdatedConfigurePointSystem,
    # is dead code (imported by nothing). Route commented out so it can't be reached; the
    # view function is kept (marked deprecated) but unused.
    # path('create-leaderboard/', create_leaderboard, name='create_leaderboard'),
    path('get-all-events/', get_all_events, name='get_all_events'),
    path('get-event-details/', get_event_details, name='get_event_details'),
    # Discord reminders the organizer sets (owner 2026-09-14, inbox #22): GET = settings + plan +
    # history, POST = save the cadence and note. See views_discord_reminders.py.
    path('<int:event_id>/discord-reminders/', discord_reminders_view, name='event_discord_reminders'),
    path('resolve/', resolve_event, name='resolve_event'),  # slug <-> id for the admin/organizer pages (R22)
    path('get-all-events-paginated/', get_all_events_paginated, name='get_all_events_paginated'),
    path('get-all-tournaments-and-scrims/', get_all_tournaments_and_scrims, name='get_all_tournaments_and_scrims'),
    path('get-all-tournaments-and-scrims-paginated/', get_all_tournaments_and_scrims_paginated, name='get_all_tournaments_and_scrims_paginated'),
    path('get-all-tournaments-and-scrims-separated/', get_all_tournaments_and_scrims_separated, name='get_all_tournaments_and_scrims_separated'),
    path('get-all-tournaments-and-scrims-separated-paginated/', get_all_tournaments_and_scrims_separated_paginated, name='get_all_tournaments_and_scrims_separated_paginated'),
    path('get-total-events-count/', get_total_events_count, name='get_total_events_count'),
    path('get-total-tournaments-count/', get_total_tournaments_count, name='get_total_tournaments_count'),
    path('get-total-scrims-count/', get_total_scrims_count, name='get_total_scrims_count'),
    path('get-upcoming-events-count/', get_upcoming_events_count, name='get_upcoming_events_count'),
    path('get-total-prize-pool/', get_total_prize_pool, name='get_total_prize_pool'),
    path('get-ongoing-events-count/', get_ongoing_events_count, name='get_ongoing_events_count'),
    path('get-completed-events-count/', get_completed_events_count, name='get_completed_events_count'),
    path('get-average-participants-per-event/', get_average_participants_per_event, name='get_average_participants_per_event'),
    path('get-most-popular-event-format/', get_most_popular_event_format, name='get_most_popular_event_format'),
    path('register-for-event/', register_for_event, name='register_for_event'),
    path('get-event-details-for-admin/', get_event_details_for_admin, name='get_event_details_for_admin'),
    path('seed-solo-players-to-stage/', seed_solo_players_to_stage, name='seed_solo_players_to_stage'),
    path('seed-stage-competitors-to-groups/', seed_stage_competitors_to_groups, name='seed_stage_competitors_to_groups'),
    path('disqualify-registered-competitor/', disqualify_registered_competitor, name='disqualify_registered_competitor'),
    path('reactivate-registered-competitor/', reactivate_registered_competitor, name='reactivate_registered_competitor'),
    path('delete-event/', delete_event, name='delete_event'),
    path('remove-all-stage-competitors-from-groups-with-their-discord-roles/', remove_all_stage_competitors_from_groups_and_their_discord_roles, name='remove_all_stage_competitors_from_groups'),
    path('send-match-room-details-notification-to-competitor/', send_match_room_details_notification_to_competitor, name='send_match_room_details_notification_to_competitor'),
    path('delete-stage/', delete_stage, name='delete_stage'),
    path('delete-group/', delete_group, name='delete_group'),
    path('discord-role-progress/', discord_role_progress, name='discord_role_progress'),
    path('retry-failed-discord-roles/', retry_failed_discord_roles, name='retry_failed_discord_roles'),
    path('get-stage-role-assignment-progress/', get_stage_role_assignment_progress, name='get_stage_role_assignment_progress'),
    path('get-all-role-progress/', get_all_role_progress, name='get_all_role_progress'),
    path('get-all-user-id-in-stage/', get_all_user_id_in_stage, name='get_all_user_id_in_stage'),
    path('get-all-user-id-in-group/', get_all_user_id_in_group, name='get_all_user_id_in_group'),
    path('delete-notifications-from-users-in-a-group/', delete_notifications_from_users_in_a_group, name='delete_notification_from_users_in_a_group'),
    path('check-if-user-registered-in-event/', check_if_user_registered_in_event, name='check_if_user_registered_in_event'),
    path('upload-solo-match-result/', upload_solo_match_result, name='upload_solo_match_result'),
    path('get-all-leaderboards/', get_all_leaderboards, name='get_all_leaderboards'),
    path('sync-group-discord-roles/', sync_group_discord_roles, name='sync_group_discord_roles'),
    path('reconcile-group-roles/', reconcile_group_roles, name='reconcile_group_roles'),
    path('get-all-leaderboard-details-for-event/', get_all_leaderboard_details_for_event, name='get_all_leaderboard_details_for_event'),
    # Event group-roster view: stage -> group -> teams -> per-event roster (or solo players).
    # Read-only seeding check used during a LIVE event. Consumed by the organizer Groups page
    # (app/(organizer)/organizer/events/[slug]/groups/page.tsx, POSTs {slug}) and the admin
    # "Group Rosters" tab (app/(a)/a/events/[slug]/page.tsx, POSTs {event_id}). Full URL:
    # events/get-event-group-rosters/. Auth = AFC event admin OR org can_manage_registrations.
    path('get-event-group-rosters/', get_event_group_rosters, name='get_event_group_rosters'),
    # BR Round-Robin (sub-project B): per-day + cumulative standings for a round-robin stage.
    path('get-round-robin-standings/', get_round_robin_standings, name='get_round_robin_standings'),
    # PUBLIC combined standings (owner 2026-07-05, complaint C): the user-facing "Combined" tab on the
    # event page POSTs group_ids/stage_ids here to sum a chosen set into one cumulative table. Consumed by
    # frontend CombinedStandings.tsx. Reuses _expand_overlay_combine + round_robin._aggregate_team_standings.
    path('get-event-combined-standings/', get_event_combined_standings, name='get_event_combined_standings'),
    path('advance-group-competitors-to-next-stage/', advance_group_competitors_to_next_stage, name='advance_group_competitors_to_next_stage'),
    # BR Round-Robin (sub-project B): advance top-N from the CUMULATIVE table (or top-K per base group).
    path('advance-round-robin/', advance_round_robin, name='advance_round_robin'),
    # Branching advancement (feature #9): run a stage's StageAdvancementRule rows (split a stage's
    # finishers into different later stages). {event_id, stage_id, dry_run?}. Admins + organizers
    # (advancement_routing._advance_gate). dry_run = the "who routes where" preview. Fires only when
    # the stage has rules; rule-less stages keep using the two legacy advance endpoints above.
    path('advance-stage-by-rules/', advance_stage_by_rules, name='advance_stage_by_rules'),
    path('edit-solo-match-result/', edit_solo_match_result, name='edit_solo_match_result'),
    path('edit-leaderboard/', edit_leaderboard, name='edit_leaderboard'),
    path('remove-non-nigeria-registered-competitors/', remove_non_nigeria_registered_competitors, name='remove_non_nigeria_registered_competitors'),
    path('delete-match/', delete_match, name='delete_match'),
    # Redo map (owner 2026-06-15): wipe one map's results without deleting the Match.
    # FE: app/(a)/a/leaderboards/[id]/edit/page.tsx "Redo this map" button.
    path('clear-match-result/', clear_match_result, name='clear_match_result'),
    # Seeding management (owner 2026-06-15): undo/redo group seeding + delete group/stage with a
    # disposition choice (auto-redistribute / manual / delete-all). Admin + organizer (org-aware).
    # FE: ActionsTab "Seeding management" section + organizer event groups page.
    path('seeding/undo/', undo_seeding, name='seeding_undo'),
    path('seeding/reseed/', reseed_into_groups, name='seeding_reseed'),
    path('seeding/delete-group/', delete_group_managed, name='seeding_delete_group'),
    path('seeding/delete-stage/', delete_stage_managed, name='seeding_delete_stage'),
    # F2 (owner 2026-06-19): move a team/player between groups in a stage (drag-and-drop).
    path('seeding/move-team/', move_team_between_groups, name='seeding_move_team'),
    # Stats-page safety-net (owner 2026-06-21): idempotently auto-seed every registration into the
    # entry stage's groups. Fired by the admin + organizer leaderboard pages on open. Gated admin+org.
    path('seeding/sync-entry-stage/', sync_entry_stage_seeding, name='seeding_sync_entry_stage'),
    # Manual seed/unseed (owner 2026-07-06): pull ONE team/player out of a group or a whole stage
    # (leaves the event registration intact; refuses if the competitor already has match results), and
    # the SOLO siblings of add-teams-to-group/stage (add_teams_* are team-only). Admin + organizer
    # (org-aware via _seeding_gate). FE: GroupTeamMover (team remove) + organizer Groups page (solo).
    path('seeding/remove-from-group/', remove_competitor_from_group, name='seeding_remove_from_group'),
    path('seeding/remove-from-stage/', remove_competitor_from_stage, name='seeding_remove_from_stage'),
    path('seeding/add-solo-to-group/', add_solo_players_to_group, name='seeding_add_solo_to_group'),
    path('seeding/add-solo-to-stage/', add_solo_players_to_stage, name='seeding_add_solo_to_stage'),
    path('seeding/registered-solo-players/', list_registered_solo_players, name='seeding_registered_solo_players'),
    path('seeding/registered-teams/', list_registered_teams, name='seeding_registered_teams'),
    path('seeding/seed-next-stage-by-standings/', seed_next_stage_by_standings, name='seed_next_stage_by_standings'),
    # Reorder stages / groups (manual drag-to-arrange, owner 2026-06-15). Default order=0 means
    # "auto-arrange by date/time"; these endpoints write 1-based orders that override the date sort
    # (and return a `warning` when the manual order diverges from the schedule). Views
    # reorder_stages / reorder_groups live in views.py (auto-imported via `from .views import *`).
    # FE: app/(a)/a/events/[slug]/edit/_components/StagesGroupsTab.tsx drag handles.
    path('reorder-stages/', reorder_stages, name='reorder_stages'),
    path('reorder-groups/', reorder_groups, name='reorder_groups'),
    path('edit-match-details/', edit_match_details, name='edit_match_details'),
    # DEPRECATED / HIDDEN: manual leaderboard creation is no longer used. Leaderboards
    # are created AUTOMATICALLY for every group when an event's stages/groups/maps are
    # set up (create_event + edit_event sync). The route is commented out so the dead
    # endpoint can't be reached; the view function is kept (marked deprecated) but
    # unused. The FE "Create Leaderboard" entry points are hidden to match.
    # path('create-leaderboard-manually/', create_leaderboard_manually, name='create_leaderboard_manually'),
    path('enter-solo-match-result-manual/', enter_solo_match_result_manual, name='enter_solo_match_result_manual'),
    path('enter-team-match-result-manual/', enter_team_match_result_manual, name='enter_team_match_result_manual'),
    path('edit-match-result/', edit_match_result, name='edit_match_result'),
    path('disqualify-player/', disqualify_player, name='disqualify_player'),
    path('disqualify-team/', disqualify_team, name='disqualify_team'),
    # Team management (owner 2026-06-22): remove a team from an event ENTIRELY (frees the slot;
    # distinct from disqualify) + reactivate a disqualified team. Gated admin/organizer.
    path('remove-team-from-event/', remove_team_from_event, name='remove_team_from_event'),
    path('reactivate-team/', reactivate_team, name='reactivate_team'),
    path('sync-event-registrations-with-discord-roles/', sync_event_registrations_with_discord_roles, name='sync_event_registrations_with_discord_roles'),
    path('get-event-details-not-logged-in/', get_event_details_not_logged_in, name='get_event_details_not_logged_in'),
    path('validate-team-roster-discord/', validate_team_roster_discord, name='validate_team_roster_discord'),
    path('get-drafted-events/', get_drafted_events, name='get_drafted_events'),
    path('get-my-drafted-events/', get_my_drafted_events, name='get_my_drafted_events'),
    path("get-total-kills/", get_total_kills, name="get_total_kills"),
    path("generate-single-use-invite-link-for-private-event/", generate_single_use_invite_link_for_private_event, name="generate_single_use_invite_link_for_private_event"),
    path("generate-multiple-single-use-invite-links-for-private-event/", generate_multiple_single_use_invite_links_for_private_event, name="generate_multiple_single_use_invite_links_for_private_event"),
    path("get-all-invite-links-for-private-event/", get_all_invite_links_for_private_event, name="get_all_invite_links_for_private_event"),
    path("check-invite-token-status/", check_invite_token_status, name="check_invite_token_status"),
    path("leave-event/", leave_event, name="leave_event"),
    path("seed-event-competitors-to-stage/", seed_event_competitors_to_stage, name="seed_event_competitors_to_stage"),
    path("seed-stage-competitors-to-groups-team/", seed_stage_competitors_to_groups_team, name="seed_stage_competitors_to_groups_team"),
    path("upload-team-match-result/", upload_team_match_result, name="upload_team_match_result"),
    path("add-teams-to-event/", add_teams_to_event, name="add_teams_to_event"),
    path("add-teams-to-stage/", add_teams_to_stage, name="add_teams_to_stage"),
    path("add-teams-to-group/", add_teams_to_group, name="add_teams_to_group"),
    path("get-all-tournament-player-match-stats/", get_all_tournament_player_match_stats, name="get_all_tournament_player_match_stats"),
    path("confirm-player/", confirm_player, name="confirm_player"),
    path("reject-player/", reject_player, name="reject_player"),
    path("get-all-competitors-and-their-sponsor-id/", get_all_competitors_and_their_sponsor_id, name="get_all_competitors_and_their_sponsor_id"),
    path("create-sponsor-account/", create_sponsor_account, name="create_sponsor_account"),
    path("assign-sponsor-to-event/", assign_sponsor_to_event, name="assign_sponsor_to_event"),
    path("get-all-sponsors/", get_all_sponsors, name="get_all_sponsors"),
    path("get-list-of-players-in-sponsor-event/", get_list_of_players_in_sponsor_event, name="get_list_of_players_in_sponsor_event"),
    path("edit-match-scoring-config/", edit_match_scoring_config, name="edit_match_scoring_config"),
    path("get-sponsor-details/", get_sponsor_details, name="get_sponsor_details"),
    path("edit-sponsor-details/", edit_sponsor_details, name="edit_sponsor_details"),
    path("edit-roster/", edit_roster, name="edit_roster"),
    # Roster-edit window toggle (owner 2026-06-15): organizer/admin opens/closes a time-boxed window
    # that lets team captains edit their event roster past registration close (auto-closes, capped at
    # event end). View: set_roster_edit_window. Consumed by the admin + organizer event-manage toggle.
    path("roster-edit-window/", set_roster_edit_window, name="set_roster_edit_window"),
    # PER-TEAM roster-edit allowance (owner 2026-06-24): same as the event-wide window but for ONE team.
    # View: set_team_roster_edit_window. Consumed by the admin + organizer per-team roster control.
    path("team-roster-edit-window/", set_team_roster_edit_window, name="set_team_roster_edit_window"),
    # ── Letter avatars (A-Z) per-event team assignment (feature #7, owner 2026-06-29) ──
    # assign-team-letter: set/clear the UNIQUE-per-event letter for one registered team (admin/org),
    #   notifying its members (+ optional email broadcast). event-team-letters: paginated list of every
    #   registered team's live available_letters + assigned_letter + member_count for the assign UI.
    #   Both gated _is_event_admin OR org can_manage_registrations. Consumed by RegisteredTeamsTab.
    path("assign-team-letter/", assign_team_letter, name="assign_team_letter"),
    # Letters per room (inbox #602): the suggester's "Apply all", many teams in one transaction.
    path("assign-team-letters/", assign_team_letters_bulk, name="assign_team_letters_bulk"),
    path("event-team-letters/", get_event_team_letters, name="get_event_team_letters"),
    # Admin / organizer single-player roster add (roster-rules, 2026-06-15). Additive sibling of
    # edit-roster/: appends ONE TournamentTeamMember. View: add_player_to_event_roster.
    path("add-player-to-event-roster/", add_player_to_event_roster, name="add_player_to_event_roster"),
    path("get-roster-details/", get_roster_details, name="get_roster_details"),
    path("total-members-this-month/", total_members_this_month, name="total_members_this_month"),
    path("total-team-this-month/", total_teams_this_month, name="total_teams_this_month"),
    path("total-active-tournaments/", total_active_tournaments, name="total_active_tournaments"),
    path("total-published-news/", total_published_news, name="total_published_news"),
    path("upload-match-result-image/", upload_match_result_image, name="upload_match_result_image"),
    path("get-match-result-images/", get_match_result_images, name="get_match_result_images"),
    path("delete-match-result-image/", delete_match_result_image, name="delete_match_result_image"),
    # Stored .log evidence (owner 2026-07-07): list + download + delete the raw match files uploaded.
    path("match-result-logs/", get_match_result_logs, name="get_match_result_logs"),
    path("match-result-logs/delete/", delete_match_result_log, name="delete_match_result_log"),
    path("cancel-event/", cancel_event, name="cancel_event"),
    path("complete-event/", complete_event, name="complete_event"),
    # Reopen a completed event (owner 2026-06-25): admins OR organizers (can_edit_events) flip a
    # completed event back to active to fix/add results. Consumed by the shared ActionsTab "Reopen".
    path("reopen-event/", reopen_event, name="reopen_event"),
    # Per-event results visibility (owner 2026-06-29): admins OR organizers (can_edit_events) publish
    # or hide an event's PUBLIC standings (social-reveal timing). Consumed by the shared ActionsTab
    # "Results visibility" toggle; the public detail endpoints withhold standings when hidden.
    path("set-results-visibility/", set_results_visibility, name="set_results_visibility"),
    # Flagged-kill controls (owner 2026-06-16): list ringers + the event default, flip the event
    # default, override one flagged player. Each mutation recomputes the event's team totals.
    # Consumed by the FlaggedKillsPanel on the event leaderboard editor (admin + organizer).
    path("flagged-kills/", get_event_flagged_kills, name="get_event_flagged_kills"),
    path("flagged-kills/set/", set_event_flagged_kills, name="set_event_flagged_kills"),
    # Check-in (owner 2026-07-04): admin/org settings + user tap + status + force-relegate.
    path("checkin/settings/", set_event_checkin, name="set_event_checkin"),
    path("checkin/", player_checkin, name="player_checkin"),
    path("checkin/status/", get_event_checkin_status, name="get_event_checkin_status"),
    path("checkin/relegate/", checkin_relegate_now, name="checkin_relegate_now"),
    # No-show room release (owner 2026-07-04): send ID+PASS to the waitlist (per mode) or a chosen team.
    path("room/release-to-waitlist/", release_room_details_to_waitlist, name="release_room_details_to_waitlist"),
    # Fully-automatic events (owner 2026-07-04): force the auto-seed (the sweep also runs it at start).
    path("auto-seed/now/", auto_seed_now, name="auto_seed_now"),
    path("flagged-kills/flag/", set_match_kill_flag, name="set_match_kill_flag"),
    # Attribute one unmatched in-game team block to a registered team (or clear it). owner 2026-06-30.
    path("flagged-kills/unmatched-team/", attribute_unmatched_team, name="attribute_unmatched_team"),
    # Bulk accept/reject many flagged players + team blocks in ONE call + ONE recompute (owner
    # 2026-07-13: one-by-one was slow because each PATCH re-scored the whole event). See FlaggedKillsPanel.
    path("flagged-kills/bulk/", set_flagged_kills_bulk, name="set_flagged_kills_bulk"),
    path("broadcast-announcement/", broadcast_announcement, name="broadcast_announcement"),
    # per-group broadcast composer (AFC official + organizer). See broadcast_to_group.
    path("broadcast-to-group/", broadcast_to_group, name="broadcast_to_group"),
    # per-stage broadcast (all groups in a stage) + per-event broadcast history + event typeahead. owner 2026-06-17.
    path("broadcast-to-stage/", broadcast_to_stage, name="broadcast_to_stage"),
    # per-MAP (single match) room-details broadcast. owner 2026-06-18. See broadcast_match_room_details.
    path("broadcast-match-room-details/", broadcast_match_room_details, name="broadcast_match_room_details"),
    path("match-room-delivery/", match_room_delivery, name="match_room_delivery"),
    path("resend-room-details/", resend_room_details, name="resend_room_details"),
    path("broadcast-history/", get_broadcast_history, name="get_broadcast_history"),
    # Live organizer-broadcast rate-limit snapshot for the composer counter (owner 2026-06-27).
    path("broadcast-rate-status/", broadcast_rate_status, name="broadcast_rate_status"),
    path("search/", search_events, name="search_events"),
    # Waitlist no-show + promotion (owner 2026-06-17). See mark_no_show / promote_from_waitlist / promote_next_waitlist.
    path("mark-no-show/", mark_no_show, name="mark_no_show"),
    # F1 no-show reputation (owner 2026-06-19): bulk warning badges + suggest-only detection.
    path("no-show-warnings/", get_no_show_warnings, name="get_no_show_warnings"),
    path("detect-no-shows/", detect_no_shows, name="detect_no_shows"),
    path("promote-from-waitlist/", promote_from_waitlist, name="promote_from_waitlist"),
    path("promote-next-waitlist/", promote_next_waitlist, name="promote_next_waitlist"),
    # Pause / resume a started stage (Actions tab Start -> Pause/Resume). See set_stage_status.
    path("set-stage-status/", set_stage_status, name="set_stage_status"),
    path("export-participants/", export_participants, name="export_participants"),
    # ZIP of team logos + player esport images (sets of teams/players, or everything registered
    # for an event). Admins + organizers. Consumed by the "Download media" buttons.
    path("download-esport-media/", download_esport_media, name="download_esport_media"),
    path("download-single-media/", download_single_media, name="download_single_media"),
    # organizers: toggle Event.rankings_verified (platform org admins only).
    path("verify-event/", verify_event, name="verify_event"),
    # Per-player Discord readiness for the sponsor join_group(discord) engagement:
    # POST {user_ids:[...]} -> [{user_id, discord_connected, in_server, ...}].
    # Any authenticated user. Full URL: events/roster-discord-status/.
    path("roster-discord-status/", roster_discord_status, name="roster_discord_status"),

    # ── Team result submissions (owner 2026-08-04, backlog item 6) ────────────────────────
    # Full URLs are events/team-map-results/... The first two are the TEAM's side (a player on
    # a registered team proposes and reviews their own team's row); the last three are the
    # ORGANIZER's side, gated by the same permission manual result entry uses.
    # Kill feed (inbox #350 / #376): ?event=<slug>[&stage=][&export=csv]. See views_kill_feed.py.
    path("kill-stats/", kill_stats, name="kill_stats"),
    # Team-only results (inbox #684): a map's own "team results only" switch. Consumed by
    # MapTeamOnlySwitch.tsx on every results grid.
    path("set-match-team-only/", set_match_team_only, name="set_match_team_only"),
    # Team results spreadsheet (inbox #684), consumed by TeamSheetUploadDialog.tsx.
    path("team-sheet-sample/", team_sheet_sample, name="team_sheet_sample"),
    path("team-sheet-template/", team_sheet_template, name="team_sheet_template"),
    path("team-sheet-preview/", team_sheet_preview, name="team_sheet_preview"),
    path("team-sheet-commit/", team_sheet_commit, name="team_sheet_commit"),
    path("team-map-results/submit/", submit_team_map_result, name="submit_team_map_result"),
    path("team-map-results/mine/", my_team_map_results, name="my_team_map_results"),
    # The maps a team may claim right now: only its own groups, only while they play (#379).
    path("team-map-results/open/", open_team_map_results, name="open_team_map_results"),
    path("team-map-results/queue/", team_map_result_queue, name="team_map_result_queue"),
    path("team-map-results/<int:submission_id>/approve/", approve_team_map_submission,
         name="approve_team_map_submission"),
    path("team-map-results/<int:submission_id>/reject/", reject_team_map_submission,
         name="reject_team_map_submission"),

    # ── Team invitations to an event (owner backlog item 34, 2026-08-06) ──────────────────
    # Full URLs are events/team-invitations/... The first three are the ORGANIZER/ADMIN side,
    # gated by the same permission add-teams-to-event uses (_can_invite); the last three are the
    # TEAM's side, gated by "may this person register this team" (views._user_can_register_team),
    # because accepting an invitation IS registering. "mine/" is declared BEFORE the <int:...>
    # routes are relevant only for readability - the paths do not overlap.
    path("team-invitations/create/", create_team_invitations, name="create_team_invitations"),
    path("team-invitations/", list_event_invitations, name="list_event_invitations"),
    # Declared BEFORE the <int:invitation_id> routes would ever be considered; it does not collide
    # with them, but it reads next to the list it belongs to. Answers "who would this send reach,
    # per channel" so the composer can print the WhatsApp figure before the admin commits.
    path("team-invitations/reach/", invitation_reach, name="invitation_reach"),
    path("team-invitations/mine/", list_my_team_invitations, name="list_my_team_invitations"),
    path("team-invitations/<int:invitation_id>/cancel/", cancel_team_invitation,
         name="cancel_team_invitation"),
    path("team-invitations/<int:invitation_id>/accept/", accept_team_invitation,
         name="accept_team_invitation"),
    path("team-invitations/<int:invitation_id>/decline/", decline_team_invitation,
         name="decline_team_invitation"),

    # ── Invitation CAMPAIGNS: the three kinds + where they are delivered (owner 2026-08-08) ──
    # A campaign is the invitation as the organizer authored it (kind, note, channels, fcfs slots).
    # per_team and fcfs still answer through the team-invitations/<id>/ routes above, because they
    # write one addressed row per team. BULK writes no addressed row, so it needs its own accept /
    # decline: the row is created BY the answer. `close` is the campaign-level equivalent of
    # cancelling one invitation, and is gated by the same _can_invite as creating.
    path("invitation-campaigns/<int:campaign_id>/accept/", accept_bulk_campaign,
         name="accept_bulk_campaign"),
    path("invitation-campaigns/<int:campaign_id>/decline/", decline_bulk_campaign,
         name="decline_bulk_campaign"),
    path("invitation-campaigns/<int:campaign_id>/close/", close_invitation_campaign,
         name="close_invitation_campaign"),

    # ── Public sponsors (owner 2026-08-05, backlog item 26) ───────────────────────────────
    # Full URLs are events/public-sponsors/... All three are organizer/admin writes gated by the
    # same permission as edit_event. There is no READ route: the sponsors ride in the two
    # get-event-details payloads the pages already load, and every write returns the full list.
    path("public-sponsors/add/", add_event_public_sponsor, name="add_event_public_sponsor"),
    path("public-sponsors/<int:sponsor_id>/update/", update_event_public_sponsor,
         name="update_event_public_sponsor"),
    path("public-sponsors/<int:sponsor_id>/delete/", delete_event_public_sponsor,
         name="delete_event_public_sponsor"),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)