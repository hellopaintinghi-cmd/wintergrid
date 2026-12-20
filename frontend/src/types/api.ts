/** Named types over the generated contract, plus shapes of the open (dictionary) responses the UI reads. */
import type { components } from './openapi'

/** The contract allows extra keys; this keeps only the documented ones, so typos are compile errors. */
type Known<T> = { [K in keyof T as string extends K ? never : K]: T[K] }
type S = { [K in keyof components['schemas']]: Known<components['schemas'][K]> }
export type Role = 'coordinator' | 'centre_operator' | 'shelter_manager' | 'volunteer'
export type Resource = 'blankets' | 'food_packages' | 'warm_clothing' | 'shelter_beds'
export type Goods = Exclude<Resource, 'shelter_beds'>
export type Horizon = 24 | 48 | 72
export type Risk = 'low' | 'moderate' | 'high' | 'critical'
export interface Page<T> { items: T[]; count: number; next_cursor?: string | null }
export interface User { sub: string; role: Role; org_id: string; display_name: string; centre_id?: string | null; shelter_id?: string | null; volunteer_id?: string | null }
export type Centre = S['CentreOut']
export type Ledger = S['InventoryOut'] & { conserved?: boolean }
export type Shelter = S['ShelterOut'] & { opening_time?: string; closing_time?: string; is_24x7?: boolean; has_heating?: boolean }
export type ReliefRequest = S['RequestOut']
export type Assignment = S['AssignmentOut'] & { shipment_id: string; day: number; planned_vehicle?: string; direct_road_km?: number | null; picked_up_at?: string; claimed_at?: string; departed_at?: string; delivered_at?: string; planned_volunteer_id?: string; cancel_reason?: string; root_id: string }
export type AssignmentStatus = Assignment['status']
export type Notification = S['NotificationOut']
export type AuditEntry = S['AuditOut']
export type Reservation = S['ReservationOut']
export type Volunteer = S['VolunteerOut'] & { available_hours_per_week?: number }
export type ScenarioIn = S['ScenarioIn']
export type OptimizationIn = S['OptimizationIn']
export type Job = S['JobOut'] & { seconds?: number; params: Partial<OptimizationIn> & { reason?: string; root_id?: string }; stages: { stage: string; at: string }[]; started_at?: string; finished_at?: string; result?: { plan_id?: string | null; explanation?: string } | null; error?: { code: string; message: string } | null }

export interface PlanSummary {
  total_need: number; total_delivered: number; total_unmet: number; coverage: number; min_zone_coverage: number; mean_zone_coverage: number; coverage_disparity: number
  critical_zone_resource_pairs: number; road_km: number; duty_hours: number; volunteers_used: number; assignments: number; routes: number; beds_needed: number; beds_placed: number
  runtime_seconds: number; unmet_by_resource: Record<Goods, number>; allocated_by_resource: Record<Goods, number>; verified_feasible?: boolean
}
export type Plan = Omit<S['PlanOut'], 'summary'> & {
  summary: PlanSummary; label?: string; scenario?: Partial<ScenarioIn>; demand_mode?: string; demand_source?: string; solver_status?: string; warnings?: string[]; approved_at?: string; batches?: number
  created_by?: string; job_id?: string; reason?: string; counts?: ChangeCounts; parent_plan_id?: string; failure?: string; rejection_reason?: string; superseded_by?: string
}
export interface PlanLoad {
  assignment_id: string; shipment_id: string; volunteer_id: string; vehicle: string; day: number; centre_id: string; destination_id: string; zone_id: string; items: Partial<Record<Goods, number>>; load_units: number
  pickup_time: string; delivery_time: string; direct_road_km: number; priority: string; live_status?: AssignmentStatus | null; explanation?: { summary: string; centre_reason: string; volunteer_reason: string; destination_reason: string }
}
export interface Unmet { zone_id: string; destination_id?: string; resource: Goods; unmet: number; reason?: string; explanation?: string; [k: string]: unknown }
export type PlanDetail = Plan & { assignments: PlanLoad[]; unmet: Unmet[]; stale_reasons: string[] }
export interface Comparison { baselines: Partial<Record<'fcfs' | 'nearest_centre' | 'proportional' | 'greedy_vulnerability', PlanSummary>>; selected: PlanSummary; parent?: PlanSummary }
export interface ChangeCounts { new: number; cancelled: number; modified: number; unchanged: number; completed_preserved: number; in_transit_preserved: number }
export interface ChangeLoad { shipment_id: string; centre_id: string; destination_id: string; items: Partial<Record<Goods, number>>; volunteer_id?: string | null; pickup_min?: number; was?: { volunteer_id: string; pickup_min: number; status: string } }
export type Proposal = Plan & {
  stale_reasons: string[]
  changes: { parent: PlanSummary; selected: PlanSummary; counts: ChangeCounts; new: ChangeLoad[]; cancelled: ChangeLoad[]; modified: ChangeLoad[]; coverage_change: number; road_km_change: number; remaining_unmet: Record<Goods, number>; requires_confirmation: { shipment_id: string; reason: string }[]; explanation: string; note: string; event: { type: string }; clock: string }
}

export interface ZoneResource { demand_central: number; demand_upper: number; accessible_supply: number; unmet_demand: number; coverage_pct: number; shortage_category: string }
export interface OverviewZone { zone_id: string; zone_name: string; vulnerability_score: number; risk_category: Risk; resources: Record<Resource, ZoneResource> }
export type Buckets = Record<'available' | 'reserved' | 'in_transit' | 'delivered' | 'incoming', number>
export interface OverviewCentre { centre_id: string; centre_name: string; zone_id: string; latitude: number; longitude: number; inventory: Record<Goods, Buckets> }
export interface OverviewShelter { shelter_id: string; shelter_name: string; zone_id: string; latitude: number; longitude: number; capacity_beds: number; current_occupancy: number; free_beds: number; operating_status: string; outstanding: Record<Goods, number> }
export interface ShortageTotal { demand_central: number; supply: number; unmet: number; unmet_conservative: number; zones_critical: number; zones_any_shortage: number }
export interface Overview {
  zones: OverviewZone[]; shortage_summary: Record<string, ShortageTotal>; centres: OverviewCentre[]; shelters: OverviewShelter[]; horizon_hours: Horizon; note: string
  active_plans: { root_id: string; plan_id: string; status: string; total_assignments: number; assignments_by_status: Partial<Record<AssignmentStatus, number>> }[]
}
export interface ForecastRow { zone_id: string; zone_name: string; resource: Resource; unit: string; target_date: string; horizon_hours: number; point: number; lower: number; upper: number; last_observed: number | null; weather_mode: string; ood_flag: boolean; warnings: string[]; model_used: string }
export interface ForecastMeta { issuance_date?: string; weather_mode?: string; disclaimer: string; interval?: string; weather?: { source: string; retrieved_utc: string; note: string; days: { date: string; temp_min_c: number; temp_max_c: number }[] } }
export interface Forecasts { meta: ForecastMeta; forecasts: ForecastRow[]; count?: number; explanation?: { explanation: string; group_contributions: Record<string, number>; top_features: { feature: string; group: string; value: number; contribution: number }[]; weather_signals: Record<string, number> } }
export interface History { resource: Resource; zone_id: string | null; issuance_date: string; days: { date: string; demand: number; temp_min_c: number | null }[] }
export type Dimension = 'environmental_exposure' | 'social_susceptibility' | 'infrastructure_accessibility' | 'resource_scarcity'
export interface ZoneDetail {
  zone_id: string; zone_name: string; demographics: { population: number; elderly_population: number; homeless_population: number; low_income_households: number; outdoor_workers: number; area_km2: number; data_type: string }
  vulnerability: { vulnerability_score: number; risk_category: Risk; dimensions: Record<Dimension, number>; meta: { dimension_weights: Record<Dimension, number> }; top_risk_factor_details: { label: string; dimension: Dimension; provenance: string; contribution: number }[]; reliability_warnings: string[]; explanation: string; priority_rank: number; n_zones: number }
  forecasts: ForecastRow[]; shelters: string[]; centres: string[]; note: string
}
export interface ScenarioResult {
  forecast: {
    summary: { label: string; explanation: string; city_demand: Record<string, { baseline: number; scenario: number; change_pct: number }>; shortage_category_changes_72h: number; unmet_central_72h_baseline: number; unmet_central_72h_scenario: number; largest_zone_increases_72h: { zone_id: string; zone_name: string; resource: Resource; point_baseline: number; point_scenario: number; change: number }[] }
    comparison: { zone_id: string; resource: Resource; horizon_hours: number; point_baseline: number; point_scenario: number; upper_scenario: number; upper_baseline: number }[]
    shortages_scenario: { zone_id: string; resource: Resource; demand_central: number; unmet_demand: number; coverage_pct: number; shortage_category: string }[]
  }
  vulnerability: { summary: { mean_baseline: number; mean_scenario: number; zones_changed_category: number; category_counts: Partial<Record<Risk, number>> }; zones: { zone_id: string; zone_name: string; baseline_score: number; scenario_score: number; score_change: number; baseline_category: Risk; scenario_category: Risk; category_changed: boolean }[] }
  hypothetical: boolean; note: string
}
export interface GeoOut { layer: string; geojson?: GeoJSON.FeatureCollection | null; url?: string | null }
export interface RouteProps { volunteer_id: string; vehicle: string; day: number; start: string; end: string; road_km: number; stops: string[] | string; shipments: string[] | string }
export interface CommunityPoint { destination_id: string; zone_id: string; latitude: number; longitude: number }
export type CopilotAnswer = Omit<S['ChatOut'], 'cards' | 'actions' | 'links' | 'tools' | 'suggestions'> & { cards: CopilotCard[]; actions: CopilotAction[]; links: S['Link'][]; tools: S['ToolRun'][]; suggestions: string[] }
export type CopilotSource = S['Source']
export type CopilotCard = Omit<S['Card'], 'items' | 'rows' | 'columns'> & { items: Record<string, unknown>[]; rows: Record<string, unknown>[]; columns: Record<string, unknown>[] }
export type CopilotAction = S['Action']
export type CopilotContext = Partial<Omit<S['PageContext'], 'scenario'>> & { scenario?: Partial<S['ScenarioIn']> }
export type Capabilities = S['CapabilitiesOut']
export type Briefing = Omit<S['BriefingOut'], 'sections'> & { sections: { title: string; text: string; cards: CopilotCard[] }[] }
